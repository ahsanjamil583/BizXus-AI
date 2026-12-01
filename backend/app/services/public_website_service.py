import logging
from datetime import datetime, timedelta, timezone
from typing import Literal
import re

from fastapi import HTTPException, status

from app.core.module_guard import ensure_tenant_module_enabled, is_tenant_module_enabled
from app.core.item_views import customer_item_view
from app.core.public_views import public_business_view, customer_order_view
from app.core.object_ids import parse_object_id
from app.db.mongodb import get_database
from app.services.category_config_service import validate_tenant_fulfillment
from app.services.business_notification_service import create_business_notification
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


async def _guard_anonymous_order_volume(db, tenant: dict, payload) -> None:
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
    since = datetime.now(timezone.utc) - timedelta(hours=ANONYMOUS_ORDER_WINDOW_HOURS)
    open_orders = await db.transactions.count_documents(
        {
            "tenantId": tenant["_id"],
            "source": "website",
            "customerUserId": None,
            "customerSnapshot.phone": phone,
            "status": {"$in": ["pending", "awaiting_confirmation", "submitted", "new"]},
            "createdAt": {"$gte": since},
        }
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
    db = get_database()
    tenant = await _get_published_tenant(slug)
    requested_payment = getattr(payload, "paymentMethod", None)
    if not payload.items and (_require_items or requested_payment):
        raise HTTPException(422, "Select at least one item before placing an order or choosing payment.")
    if payload.items:
        await ensure_tenant_module_enabled(tenant["_id"], "items")
    now = datetime.now(timezone.utc)
    normalized_fulfillment = normalize_fulfillment(payload.fulfillment)
    validate_tenant_fulfillment(tenant, normalized_fulfillment)
    normalized_notes = normalize_notes(payload.notes)
    normalized_custom_fields = await validate_custom_values_for_tenant_oid(tenant["_id"], "transactions", "transaction", payload.customFields or {}, form_only=True)
    if not normalized_custom_fields["valid"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=normalized_custom_fields["errors"])
    resolved_items, transaction_items, subtotal = (
        await resolve_requested_order_items(tenant, payload.items, db) if payload.items else ([], [], 0)
    )
    if _expected_subtotal is not None and subtotal != _expected_subtotal:
        raise HTTPException(409, "Prices changed. Review the updated cart before confirming.")
    requested_transaction_type = normalize_transaction_type(getattr(payload, "transactionType", None))
    transaction_type = infer_transaction_type(requested_transaction_type, resolved_items)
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
    chat_token = str(getattr(payload, "conversationId", None) or "").strip()
    chat_query = {"publicSessionToken": chat_token, "tenantId": tenant["_id"], "channel": "website", "customerUserId": None}
    chat_snapshot = None
    if chat_token:
        chat_snapshot = await db.conversations.find_one(chat_query)
        if not chat_snapshot:
            raise HTTPException(404, "Guest chat session not found. Refresh chat before ordering.")
    await _guard_anonymous_order_volume(db, tenant, payload)
    # No cart exists here to claim, so the submission itself is claimed. Without this a
    # double POST created two orders and reserved the stock twice.
    await claim_order_submission(
        db,
        tenant["_id"],
        [
            str(getattr(payload, "customerPhone", "") or ""),
            str(getattr(payload, "customerEmail", "") or ""),
            str(subtotal),
            *(f"{line.get('itemId')}x{line.get('quantity')}" for line in transaction_items),
        ],
    )

    transaction = {
        "tenantId": tenant["_id"],
        "branchId": None,
        "customerId": None,
        "customerUserId": None,
        "customerProfileId": None,
        "transactionType": transaction_type,
        "transactionNumber": await generate_transaction_number(tenant["_id"], transaction_type),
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
    if payment_preference.get("method") == "stripe_test" and transaction_type == "order":
        from app.core.config import settings as app_settings
        transaction["reservationExpiresAt"] = now + timedelta(minutes=app_settings.stripe_unpaid_reservation_minutes)
        transaction["reservationPolicy"] = "stripe_unpaid_timeout"
    if _transaction_id is not None:
        transaction["_id"] = _transaction_id
    if _whatsapp_conversation_id is not None:
        transaction["whatsappConversationId"] = _whatsapp_conversation_id
        transaction["channel"] = "whatsapp"
    transaction["_id"] = (await db.transactions.insert_one(transaction)).inserted_id
    try:
        transaction = await reserve_transaction_stock(transaction, None)
    except Exception:
        await db.transactions.delete_one({"_id": transaction["_id"]})
        raise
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
    # Cleanup is independent of notifications and compare-and-set protects any
    # new basket edits made while the transaction was being created.
    if chat_snapshot:
        try:
            from app.core.cart_lines import cart_line_key
            def identities(lines):
                return sorted(str(cart_line_key(line)) for line in lines)
            basket = (chat_snapshot.get("basketDraft") or {}).get("items") or []
            draft = (chat_snapshot.get("pendingOrderDraft") or {}).get("items") or []
            clear = {"pendingOrderDraft": {}, "summary": f"Draft confirmed as {transaction['transactionNumber']}.", "updatedAt": now, "lastMessageAt": now}
            if basket and identities(basket) == identities(transaction_items) and (not draft or identities(draft) == identities(transaction_items)):
                clear.update({"basketDraft": {"items": [], "updatedAt": now}, "checkoutDraft": {}, "pendingBasketConfirmation": {}})
            snapshot_query = {**chat_query, "_id": chat_snapshot["_id"]}
            for key in ("basketDraft", "pendingOrderDraft", "pendingBasketConfirmation", "checkoutDraft"):
                snapshot_query[key] = chat_snapshot[key] if key in chat_snapshot else {"$exists": False}
            await db.conversations.update_one(snapshot_query, {"$set": clear})
        except Exception:
            logger.exception("Guest chat checkout cleanup failed for %s.", transaction.get("transactionNumber"))
    result = customer_order_view(transaction)
    from app.services.stripe_checkout_service import public_payment_token
    if transaction_items and transaction_type != "inquiry":
        result["paymentAccessToken"] = public_payment_token(transaction)
    return result


async def create_public_order(slug: str, payload) -> dict:
    return await create_public_transaction(slug, payload, _require_items=True)
