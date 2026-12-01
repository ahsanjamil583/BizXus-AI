import hashlib
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Literal

from bson import ObjectId
from fastapi import HTTPException, status

from app.core.cart_lines import saved_cart_selection_matches
from app.core.item_views import customer_item_view
from app.core.module_guard import ensure_tenant_module_enabled, is_tenant_module_enabled
from app.core.object_ids import parse_object_id
from app.core.public_views import customer_order_view, public_business_view
from app.db.atomic_checkout import atomic_checkout
from app.db.mongodb import get_database
from app.services.business_notification_service import create_business_notification
from app.services.category_config_service import validate_tenant_fulfillment
from app.services.custom_field_service import (
    list_customer_transaction_fields,
    list_public_item_fields,
    validate_custom_values_for_tenant_oid,
)
from app.services.customer_service import sync_customer_stats_for_transaction
from app.services.inventory_service import reserve_transaction_stock
from app.services.localization_service import normalize_optional_email, normalize_optional_pk_phone
from app.services.order_message_service import notify_order_placed
from app.services.order_validation_service import normalize_fulfillment, normalize_notes
from app.services.payment_service import get_customer_payment_options_for_tenant, normalize_customer_payment_preference
from app.services.public_chat_checkout import guest_line_terms
from app.services.shopping_context_service import shopping_conversation_lock
from app.services.smart_order_service import claim_order_submission, resolve_requested_order_items
from app.services.transaction_number_service import generate_transaction_number
from app.services.transaction_workflow_service import (
    get_initial_payment_status,
    get_initial_transaction_status,
    infer_transaction_type,
    normalize_transaction_type,
)
from app.services.whatsapp_service import get_customer_facing_whatsapp_agent

logger = logging.getLogger(__name__)
SERVICE_ITEM_TYPES = ("service", "bookable")
StorefrontGroup = Literal["services", "merchandise"]


def _storefront_catalog_query(tenant_id) -> dict:
    return {
        "tenantId": tenant_id,
        "status": "active",
        "$or": [{"isSellable": True}, {"isBookable": True}],
    }


async def get_storefront_catalog_counts(tenant_id) -> dict:
    counts = {"total": 0, "services": 0, "bundles": 0, "products": 0, "bookable": 0}
    if not await is_tenant_module_enabled(tenant_id, "items"):
        return counts
    rows = get_database().items.aggregate([
        {"$match": _storefront_catalog_query(tenant_id)},
        {"$group": {
            "_id": "$itemType",
            "total": {"$sum": 1},
            "bookable": {"$sum": {"$cond": [{"$eq": ["$isBookable", True]}, 1, 0]}},
        }},
    ])
    async for row in rows:
        item_type = row["_id"]
        kind = "services" if item_type in SERVICE_ITEM_TYPES else "bundles" if item_type == "package" else "products"
        counts[kind] += row["total"]
        counts["total"] += row["total"]
        counts["bookable"] += row["total"] if kind == "services" else row["bookable"]
    return counts


async def _get_published_tenant(slug: str) -> dict:
    db = get_database()
    tenant = await db.tenants.find_one(
        {
            "slug": slug,
            "status": "active",
            "websiteStatus": "published",
            "settings.publicVisibility": True,
        }
    )
    if not tenant or not await is_tenant_module_enabled(tenant["_id"], "website_builder"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Published business not found.")
    return tenant


async def get_public_business(slug: str) -> dict:
    tenant = await _get_published_tenant(slug)
    serialized = public_business_view(tenant)
    serialized["catalogCounts"] = await get_storefront_catalog_counts(tenant["_id"])
    serialized["paymentOptions"] = await get_customer_payment_options_for_tenant(tenant["_id"], allow_otp=False)
    serialized["transactionCustomFields"] = await list_customer_transaction_fields(tenant["_id"])
    serialized["whatsappAgent"] = await get_customer_facing_whatsapp_agent(tenant)
    return serialized


async def list_public_items(
    slug: str, search: str = "", item_type: str | None = None, page: int = 1, limit: int = 20,
    *, group: StorefrontGroup | None = None,
) -> dict:
    tenant = await _get_published_tenant(slug)
    return await list_storefront_items(tenant, search, item_type, page, limit, group=group)


async def list_storefront_items(
    tenant: dict, search: str = "", item_type: str | None = None, page: int = 1, limit: int = 20,
    *, group: StorefrontGroup | None = None,
) -> dict:
    """Customer-safe catalog shared by the public site and authorized preview."""
    db = get_database()
    page = max(page, 1)
    limit = min(max(limit, 1), 100)
    if not await is_tenant_module_enabled(tenant["_id"], "items"):
        return {"items": [], "pagination": {"page": page, "limit": limit, "total": 0, "totalPages": 0}}
    query = _storefront_catalog_query(tenant["_id"])
    if item_type:
        query["itemType"] = item_type
    elif group:
        query["itemType"] = {"$in" if group == "services" else "$nin": SERVICE_ITEM_TYPES}
    if search:
        search = re.escape(search[:200])
        query["$and"] = [
            {"$or": query.pop("$or")},
            {
                "$or": [
                    {"name": {"$regex": search, "$options": "i"}},
                    {"description": {"$regex": search, "$options": "i"}},
                    {"tags": {"$regex": search, "$options": "i"}},
                ]
            },
        ]

    total = await db.items.count_documents(query)
    fields = await list_public_item_fields(tenant["_id"])
    cursor = db.items.find(query).sort("createdAt", -1).skip((page - 1) * limit).limit(limit)
    return {
        "items": [customer_item_view(item, fields) async for item in cursor],
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "totalPages": (total + limit - 1) // limit,
        },
    }


async def get_public_item(slug: str, item_id: str) -> dict:
    tenant = await _get_published_tenant(slug)
    return await get_storefront_item(tenant, item_id)


async def get_storefront_item(tenant: dict, item_id: str) -> dict:
    await ensure_tenant_module_enabled(tenant["_id"], "items")
    db = get_database()
    item_oid = parse_object_id(item_id, "itemId")
    item = await db.items.find_one({**_storefront_catalog_query(tenant["_id"]), "_id": item_oid})
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Public item not found.")
    return customer_item_view(item, await list_public_item_fields(tenant["_id"]))


# How many unconfirmed website orders one anonymous phone number may hold against a
# single business at a time. This endpoint needs no account, and every order it creates
# reserves real stock, so without a ceiling one script can tie up a shop's entire
# inventory in orders nobody intends to collect. Genuine customers place one order and
# wait; they do not stack five pending ones.
MAX_OPEN_ANONYMOUS_ORDERS_PER_PHONE = 3
ANONYMOUS_ORDER_WINDOW_HOURS = 24


async def _guard_anonymous_order_volume(db, tenant: dict, payload, **db_options) -> None:
    """Refuse a further anonymous order once this phone already has several open.

    The generic rate limiter caps requests per minute, which does not stop a slow
    trickle of orders from accumulating reservations over hours.
    """
    # Same normaliser the snapshot is written with, or the lookup never matches.
    try:
        phone = normalize_optional_pk_phone(getattr(payload, "customerPhone", "") or "")
    except HTTPException:
        return
    if not phone:
        return
    since = datetime.now(UTC) - timedelta(hours=ANONYMOUS_ORDER_WINDOW_HOURS)
    open_orders = await db.transactions.count_documents(
        {
            "tenantId": tenant["_id"],
            "source": "website",
            "customerUserId": None,
            "customerSnapshot.phone": phone,
            "status": {"$in": ["pending", "awaiting_confirmation", "submitted", "new"]},
            "createdAt": {"$gte": since},
        },
        **db_options,
    )
    if open_orders >= MAX_OPEN_ANONYMOUS_ORDERS_PER_PHONE:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "There are already several open orders against this phone number. "
                "Please wait for the business to confirm them before placing another."
            ),
        )


async def create_public_transaction(
    slug: str, payload, *, _transaction_id=None, _whatsapp_conversation_id=None,
    _expected_subtotal=None, _require_items=False,
) -> dict:
    tenant = await _get_published_tenant(slug)
    token = str(getattr(payload, "conversationId", None) or "").strip()
    review_id = getattr(payload, "reviewId", None)
    if not token:
        if review_id:
            raise HTTPException(422, "A guest chat review requires its chat session.")
        attempt_id = getattr(payload, "attemptId", "")
        if attempt_id:
            return await _submit_storefront_attempt(tenant, payload, attempt_id, require_items=_require_items)
        return await _create_public_transaction(
            tenant, payload, _transaction_id=_transaction_id, _whatsapp_conversation_id=_whatsapp_conversation_id,
            _expected_subtotal=_expected_subtotal, _require_items=_require_items,
        )

    db = get_database()
    guest = await db.conversations.find_one({
        "publicSessionToken": token, "tenantId": tenant["_id"], "channel": "website", "customerUserId": None,
    })
    if not guest:
        raise HTTPException(404, "Guest chat session not found. Refresh chat before ordering.")
    if not ObjectId.is_valid(review_id):
        raise HTTPException(409, "Ask to check out in chat and review your cart before confirming.")
    async with shopping_conversation_lock(guest) as locked:
        order_id = ObjectId(review_id)
        previous = await db.transactions.find_one({
            "_id": order_id, "tenantId": tenant["_id"], "guestChatConversationId": locked["_id"],
        })
        if previous:
            if not previous.get("inventoryStatus") or previous.get("inventoryOperation"):
                raise HTTPException(409, "This order is still being checked. Contact the business if this continues.")
            await _clear_guest_review(db, locked, previous)
            return _public_transaction_result(previous)
        return await _create_public_transaction(tenant, payload, _transaction_id=order_id, _require_items=True,
                                                chat_snapshot=locked)


async def _submit_storefront_attempt(tenant, payload, attempt_id, *, require_items):
    db = get_database()
    order_id = ObjectId(hashlib.sha256(f"storefront:{tenant['_id']}:{attempt_id}".encode()).hexdigest()[:24])
    digest = hashlib.sha256(
        json.dumps(payload.model_dump(mode="json", exclude={"attemptId"}), sort_keys=True).encode()
    ).hexdigest()

    async def place(session):
        previous = await db.transactions.find_one(
            {"_id": order_id, "tenantId": tenant["_id"], "source": "website"}, session=session,
        )
        if previous:
            if previous.get("storefrontRequestDigest") != digest:
                raise HTTPException(409, "This submission belongs to a different request. Review the storefront form.")
            return previous, False
        created = await _create_public_transaction(
            tenant, payload, _transaction_id=order_id, _require_items=require_items,
            _session=session, _request_digest=digest,
        )
        return created, True

    transaction, created = await atomic_checkout(db, place)
    if created:
        await after_public_transaction(tenant, payload, transaction)
    return _public_transaction_result(transaction)


async def _create_public_transaction(
    tenant, payload, *, _transaction_id=None, _whatsapp_conversation_id=None, _expected_subtotal=None,
    _require_items=False, chat_snapshot=None, _session=None, _request_digest="",
) -> dict:
    db = get_database()
    db_options = {"session": _session} if _session is not None else {}
    requested_payment = getattr(payload, "paymentMethod", None)
    if not payload.items and (_require_items or requested_payment):
        raise HTTPException(422, "Select at least one item before placing an order or choosing payment.")
    requested_items = payload.items
    if chat_snapshot:
        review = chat_snapshot.get("pendingOrderDraft") or {}
        saved = (chat_snapshot.get("basketDraft") or {}).get("items") or []
        submitted = [line if isinstance(line, dict) else line.model_dump() for line in payload.items]
        if (review.get("reviewId") != payload.reviewId or not saved
                or guest_line_terms(saved) != guest_line_terms(submitted)
                or guest_line_terms(saved) != guest_line_terms(review["items"])):
            raise HTTPException(409, "Your cart changed. Ask to check out again and review the updated order.")
        requested_items = saved
    if payload.items:
        await ensure_tenant_module_enabled(tenant["_id"], "items")
    now = datetime.now(UTC)
    normalized_fulfillment = normalize_fulfillment(payload.fulfillment)
    validate_tenant_fulfillment(tenant, normalized_fulfillment)
    normalized_notes = normalize_notes(payload.notes)
    normalized_custom_fields = await validate_custom_values_for_tenant_oid(tenant["_id"], "transactions", "transaction", payload.customFields or {}, form_only=True)
    if not normalized_custom_fields["valid"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=normalized_custom_fields["errors"])
    try:
        resolved_items, transaction_items, subtotal = (
            await resolve_requested_order_items(tenant, requested_items, db, **db_options) if requested_items else ([], [], 0)
        )
    except HTTPException as exc:
        if not chat_snapshot or exc.status_code not in {404, 422}:
            raise
        raise HTTPException(409, "Some items are no longer available. Update your cart and check out again.") from exc
    if not chat_snapshot and any(
        not saved_cart_selection_matches(requested if isinstance(requested, dict) else requested.model_dump(), resolved)
        for requested, resolved in zip(requested_items, transaction_items, strict=True)
    ):
        raise HTTPException(409, "An item option changed. Refresh the catalog and choose the option again.")
    if _expected_subtotal is not None and subtotal != _expected_subtotal:
        raise HTTPException(409, "Prices changed. Review the updated cart before confirming.")
    requested_transaction_type = normalize_transaction_type(getattr(payload, "transactionType", None))
    transaction_type = infer_transaction_type(requested_transaction_type, resolved_items)
    if chat_snapshot:
        if (guest_line_terms(review["items"], priced=True) != guest_line_terms(transaction_items, priced=True)
                or review.get("transactionType") != transaction_type):
            raise HTTPException(409, "Your cart or its prices changed. Ask to check out again and review the updated order.")
    payment_options = {}
    payment_preference = {}
    if transaction_type == "inquiry" and requested_payment:
        raise HTTPException(422, "Inquiries do not accept payment.")
    if transaction_type != "inquiry" and (requested_payment or transaction_type in {"order", "booking_request"}):
        payment_options = await get_customer_payment_options_for_tenant(tenant["_id"], allow_otp=False)
        payment_preference = normalize_customer_payment_preference(requested_payment, payment_options)
        available_methods = [m.get("code") for m in (payment_options.get("methods") or [])]
        from app.services.stripe_checkout_service import validate_chat_payment
        validate_chat_payment(payment_preference["method"], transaction_type, transaction_items, subtotal, available_methods=available_methods)
    await _guard_anonymous_order_volume(db, tenant, payload, **db_options)
    # No cart exists here to claim, so the submission itself is claimed. Without this a
    # double POST created two orders and reserved the stock twice.
    if _transaction_id is None:
        await claim_order_submission(
            db,
            tenant["_id"],
            [
                str(getattr(payload, "customerPhone", "") or ""),
                str(getattr(payload, "customerEmail", "") or ""),
                str(subtotal),
                json.dumps(guest_line_terms(transaction_items), sort_keys=True, default=str),
                json.dumps([transaction_type, normalized_fulfillment, payment_preference.get("method"),
                            normalized_custom_fields["values"], normalized_notes], sort_keys=True, default=str),
            ],
        )

    transaction = {
        "tenantId": tenant["_id"],
        "branchId": None,
        "customerId": None,
        "customerUserId": None,
        "customerProfileId": None,
        "transactionType": transaction_type,
        "transactionNumber": await generate_transaction_number(tenant["_id"], transaction_type, **db_options),
        "source": "website",
        "status": get_initial_transaction_status(transaction_type),
        "items": transaction_items,
        "pricing": {
            "subtotal": subtotal,
            "discount": 0,
            "tax": 0,
            "deliveryFee": 0,
            "total": subtotal,
        },
        "paymentStatus": get_initial_payment_status(transaction_type),
        "paymentSummary": {
            "total": subtotal,
            "paid": 0,
            "cod": 0,
            "pending": 0,
            "rejected": 0,
            "refunded": 0,
            "balance": subtotal,
        },
        "paymentPreference": payment_preference,
        "paymentInstructions": payment_options,
        "fulfillment": normalized_fulfillment,
        "customerSnapshot": {
            "name": payload.customerName,
            "phone": normalize_optional_pk_phone(payload.customerPhone),
            "email": normalize_optional_email(payload.customerEmail),
        },
        "notes": normalized_notes,
        "internalNotes": "",
        "customFields": normalized_custom_fields["values"],
        "statusHistory": [
            {
                "field": "status",
                "from": None,
                "to": get_initial_transaction_status(transaction_type),
                "note": "Created from public website.",
                "changedAt": now,
                "changedByUserId": None,
            }
        ],
        "createdBy": None,
        "createdAt": now,
        "updatedAt": now,
    }
    if chat_snapshot:
        transaction["chatCheckout"] = True
        transaction["guestChatConversationId"] = chat_snapshot["_id"]
    if payment_preference.get("method") == "stripe_test" and transaction_type == "order":
        from app.core.config import settings as app_settings
        transaction["reservationExpiresAt"] = now + timedelta(minutes=app_settings.stripe_unpaid_reservation_minutes)
        transaction["reservationPolicy"] = "stripe_unpaid_timeout"
    if _transaction_id is not None:
        transaction["_id"] = _transaction_id
    if _request_digest:
        transaction["storefrontRequestDigest"] = _request_digest
    if _whatsapp_conversation_id is not None:
        transaction["whatsappConversationId"] = _whatsapp_conversation_id
        transaction["channel"] = "whatsapp"
    transaction["_id"] = (await db.transactions.insert_one(transaction, **db_options)).inserted_id
    try:
        transaction = await reserve_transaction_stock(transaction, None, **db_options)
    except Exception:
        if _session is None:
            await db.transactions.delete_one({"_id": transaction["_id"]})
        raise
    if _session is not None:
        return transaction
    if chat_snapshot:
        await _clear_guest_review(db, chat_snapshot, transaction)
    await after_public_transaction(tenant, payload, transaction)
    return _public_transaction_result(transaction)


async def after_public_transaction(tenant, payload, transaction):
    transaction_type = transaction["transactionType"]
    # Everything past this point is a side effect. The order exists and its stock is
    # reserved, so a failure here must not surface as an error to a caller whose order
    # was actually placed - they retry, and the stock is reserved twice.
    try:
        transaction["customerId"] = await sync_customer_stats_for_transaction(tenant, transaction)
    except Exception:
        logger.exception("Customer stats sync failed for %s.", transaction.get("transactionNumber"))
    try:
        await create_business_notification(
            tenant["_id"],
            "order_alert",
            f"New {transaction_type.replace('_', ' ')} {transaction['transactionNumber']}",
            f"{payload.customerName or 'A website visitor'} submitted a new {transaction_type.replace('_', ' ')} from the public website.",
            priority="high" if transaction_type == "order" else "medium",
            metadata={
                "transactionId": str(transaction["_id"]),
                "transactionNumber": transaction["transactionNumber"],
                "transactionType": transaction_type,
                "source": "website_ai_chat" if getattr(payload, "conversationId", None) else "website",
                "customerName": payload.customerName,
                "tenantSlug": tenant.get("slug", ""),
            },
        )
        # A guest order has only the snapshot name/phone/email, which is exactly what the
        # confirmation resolves against.
        await notify_order_placed(transaction, tenant)

    except Exception:
        logger.exception("Post-order steps failed for %s.", transaction.get("transactionNumber"))


async def _clear_guest_review(db, conversation, order):
    now = datetime.now(UTC)
    try:
        await db.conversations.update_one(
            {"_id": conversation["_id"], "shoppingLease.token": conversation["shoppingLease"]["token"],
             "pendingOrderDraft.reviewId": str(order["_id"])},
            {"$set": {"pendingOrderDraft": {}, "basketDraft": {"items": [], "updatedAt": now},
                      "checkoutDraft": {}, "pendingBasketConfirmation": {},
                      "summary": f"Order {order['transactionNumber']} was placed.", "updatedAt": now, "lastMessageAt": now}},
        )
    except Exception:
        logger.exception("Guest chat checkout cleanup failed for %s.", order.get("transactionNumber"))


def _public_transaction_result(transaction):
    result = customer_order_view(transaction)
    from app.services.stripe_checkout_service import public_payment_token
    if transaction.get("items") and transaction.get("transactionType") != "inquiry":
        result["paymentAccessToken"] = public_payment_token(transaction)
    return result


async def create_public_order(slug: str, payload) -> dict:
    return await create_public_transaction(slug, payload, _require_items=True)
