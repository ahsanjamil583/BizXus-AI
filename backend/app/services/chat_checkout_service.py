"""Explicit customer-portal checkout. The model cannot call these write operations.

A review is stored under the existing conversation lease and binds the precise cart,
line prices, variants, fulfillment and payment choice to a one-time transaction ID.
The normal transaction builder still owns stock reservations and payment state.
"""
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from bson import ObjectId
from fastapi import HTTPException

from app.core.cart_lines import build_cart_line, cart_line_key
from app.core.object_ids import parse_object_id, serialize_document
from app.core.public_views import customer_order_view
from app.db.atomic_checkout import atomic_checkout
from app.db.mongodb import get_database
from app.schemas.customer_portal_schema import CartItemCreateRequest
from app.services import customer_portal_service as portal
from app.services.ai_chat_service import get_customer_chat_state, save_message
from app.services.category_config_service import validate_tenant_fulfillment
from app.services.custom_field_service import validate_custom_values_for_tenant_oid
from app.services.customer_cart_store import active_cart_scope, cart_version, consume_cart, proposal_matches_cart
from app.services.customer_portal_common_service import get_marketplace_item_or_404
from app.services.order_validation_service import normalize_fulfillment, normalize_notes
from app.services.payment_service import get_customer_payment_options_for_tenant, normalize_customer_payment_preference
from app.services.shopping_context_service import (
    check_shopping_revision,
    get_owned_shopping_conversation,
    get_shopping_business,
    load_shopping_context,
    save_shopping_context,
    shopping_conversation_lock,
    unlocked_shopping_conversation,
)
from app.services.smart_order_service import MAX_LINE_QUANTITY, active_variants, build_transaction_line, resolve_requested_order_items
from app.services.stripe_checkout_service import validate_chat_payment
from app.services.transaction_workflow_service import infer_transaction_type

logger = logging.getLogger(__name__)


def conflict():
    return HTTPException(409, "The cart, checkout details or catalog changed. Review the current order again.")


def commercial_lines(lines):
    """Only commercial terms, not volatile stock snapshots or private fields."""
    keys = ("itemId", "name", "quantity", "unitPrice", "currency", "subtotal",
            "selectedVariantIndex", "selectedVariantName", "selectedOptions", "variantSku")
    return [{key: line[key] for key in keys if key in line} for line in lines]


@asynccontextmanager
async def locked_context(slug, payload, user):
    profile, _ = await portal._get_customer_profile_and_user(user)
    tenant = await get_shopping_business(slug)
    conversation = await get_owned_shopping_conversation(payload.conversationId, user["_id"])
    async with shopping_conversation_lock(conversation) as locked:
        context = await load_shopping_context(locked, tenant)
        context.require("basket")
        check_shopping_revision(locked, payload.contextRevision)
        if (locked.get("shoppingContext") or {}).get("mode") == "product" and not context.focused_item:
            raise conflict()
        yield tenant, locked, profile, context


async def active_cart(db, tenant, user):
    return await db.carts.find_one(active_cart_scope(user["_id"], tenant["_id"]))


async def add_focused_cart_item(slug, payload, user):
    db = get_database()
    async with locked_context(slug, payload, user) as (tenant, conv, _, context):
        if not context.focused_item or str(context.focused_item["_id"]) != payload.itemId:
            raise conflict()
        item = await get_marketplace_item_or_404(tenant["_id"], payload.itemId)
        if not item.get("isSellable"):
            raise HTTPException(422, "This offering is not available for cart purchase.")
        if not active_variants(item) and payload.selectedVariantIndex is not None:
            raise conflict()
        if active_variants(item) and payload.selectedVariantIndex is None:
            raise HTTPException(422, "Select an available variant first.")
        request = CartItemCreateRequest(tenantId=str(tenant["_id"]), itemId=payload.itemId,
            quantity=payload.quantity, selectedVariantIndex=payload.selectedVariantIndex,
            selectedVariantName=payload.selectedVariantName, selectedOptions=payload.selectedOptions, variantSku=payload.variantSku)
        line = build_cart_line(item, request)
        # Index alone can point to a different variant after a catalog edit.
        if any(line.get(k) != getattr(payload, k) for k in ("selectedVariantName", "selectedOptions", "variantSku")):
            raise conflict()
        cart = await active_cart(db, tenant, user)
        existing = next((r for r in (cart or {}).get("items", []) if cart_line_key(r) == cart_line_key(line)), None)
        total_quantity = payload.quantity + int((existing or {}).get("quantity", 0))
        if total_quantity > MAX_LINE_QUANTITY:
            raise HTTPException(422, "The combined quantity exceeds the cart line limit.")
        resolved, _ = build_transaction_line(item, {**line, "quantity": total_quantity})
        if resolved["unitPrice"] != payload.expectedUnitPrice:
            raise conflict()
        # Consume the revision first: a replay of a successful click cannot add twice.
        await save_shopping_context(conv, conv.get("shoppingContext") or {"mode": "product"})
        await portal.add_cart_item(request, user, chat_quote={"expectedUnitPrice": payload.expectedUnitPrice, "selectedVariantName": payload.selectedVariantName, "selectedOptions": payload.selectedOptions, "variantSku": payload.variantSku})
        try:
            await save_message(conv, tenant["_id"], "system", f"Added {payload.quantity} × {item.get('name', 'item')} to your cart.", intent="chat_cart_add", confidence=1.0)
        except Exception:
            logger.exception("Cart addition succeeded; chat notification failed.")
    return await get_customer_chat_state(slug, user)


async def validate_details(tenant, fulfillment, payment, notes, custom_fields):
    fulfillment = normalize_fulfillment(fulfillment)
    validate_tenant_fulfillment(tenant, fulfillment)
    options = await get_customer_payment_options_for_tenant(tenant["_id"])
    preference = normalize_customer_payment_preference(payment, options)
    custom = await validate_custom_values_for_tenant_oid(tenant["_id"], "transactions", "transaction", custom_fields, form_only=True)
    if not custom["valid"]:
        raise HTTPException(422, custom["errors"])
    return {"fulfillment": fulfillment, "paymentMethod": preference["method"],
            "paymentLabel": preference["methodLabel"], "notes": normalize_notes(notes), "customFields": custom["values"],
            "availableMethods": [m.get("code") for m in (options.get("methods") or [])]}


async def review_cart_order(slug, payload, user):
    db = get_database()
    async with locked_context(slug, payload, user) as (tenant, conv, profile, context):
        cart = await active_cart(db, tenant, user)
        if proposal_matches_cart(conv.get("pendingBasketConfirmation"), cart):
            raise HTTPException(409, "Finish or decline the pending cart action before reviewing checkout.")
        if not cart or not cart.get("items"):
            raise HTTPException(422, "Cart is empty.")
        details = await validate_details(tenant, payload.fulfillment, payload.paymentMethod, payload.notes, payload.customFields)
        resolved, lines, subtotal = await resolve_requested_order_items(tenant, cart["items"], db)
        for stored, line in zip(cart["items"], lines, strict=False):
            if cart_line_key(stored) != cart_line_key(line) or any((stored.get(key) or {}) != (line.get(key) or {}) for key in ("selectedOptions", "selectedVariantName")):
                raise conflict()
        if len({line["currency"] for line in lines}) != 1:
            raise HTTPException(422, "Items in one order must use the same currency.")
        transaction_type = infer_transaction_type(None, resolved)
        available_methods = details.pop("availableMethods", None)
        validate_chat_payment(details["paymentMethod"], transaction_type, lines, subtotal, available_methods=available_methods)
        now = datetime.now(UTC)
        review = {"id": str(ObjectId()), "revision": context.revision, "cartId": cart["_id"],
                  "cartVersion": cart_version(cart), "lines": commercial_lines(lines), "subtotal": subtotal,
                  "transactionType": transaction_type, "details": details,
                  "expiresAt": now + timedelta(minutes=10)}
        result = await db.conversations.update_one({"_id": conv["_id"], "shoppingLease.token": conv["shoppingLease"]["token"]},
            {"$set": {"chatCheckoutReview": review}})
        if not result.matched_count:
            raise conflict()
        return serialize_document({"reviewId": review["id"], "cartVersion": review["cartVersion"], "expiresAt": review["expiresAt"],
            "businessName": tenant.get("name", "Business"), "transactionType": review["transactionType"],
            "lines": review["lines"], "pricing": {"subtotal": subtotal, "deliveryFee": 0, "tax": 0, "discount": 0,
            "total": subtotal, "currency": lines[0]["currency"]}, **details,
            "customerName": user.get("fullName", "")})


def confirmed_order_view(order):
    # Transactions are inserted before inventory reservation. A crashed attempt
    # must not be treated as a successfully placed/payable order on replay.
    inventory = order.get("inventoryStatus")
    released_terminal = inventory == "released" and order.get("status") in {"cancelled", "rejected", "refunded"}
    if order.get("inventoryOperation") or (order.get("transactionType") == "order" and
            inventory not in {"reserved", "deducted", "not_required"} and not released_terminal):
        raise HTTPException(409, "Order creation requires reconciliation. Check your orders or contact the business before trying again.")
    return customer_order_view(order)


async def confirm_cart_order(slug, payload, user):
    db = get_database()
    tenant = await get_shopping_business(slug)
    profile, _ = await portal._get_customer_profile_and_user(user)
    conversation_id = parse_object_id(payload.conversationId, "conversationId")
    transaction_id = parse_object_id(payload.reviewId, "reviewId")
    conversation_scope = {"_id": conversation_id, "tenantId": tenant["_id"],
                          "customerUserId": user["_id"], "channel": "customer_portal", "status": "open"}
    order_query = {"_id": transaction_id, "tenantId": tenant["_id"], "customerUserId": user["_id"], "chatCheckout": True}

    async def place(session):
        previous = await db.transactions.find_one(order_query, session=session)
        if previous:
            marker = previous.get("cartCheckout") or {}
            if marker.get("conversationId") != conversation_id or marker.get("revision") != payload.contextRevision:
                # Phase 8 orders have no marker. Require their original owned conversation.
                if marker:
                    raise HTTPException(404, "Order review not found.")
                if not await db.conversations.find_one(conversation_scope, session=session):
                    raise HTTPException(404, "Conversation not found.")
            return previous, False
        conv = await db.conversations.find_one(conversation_scope, session=session)
        if not conv:
            raise HTTPException(404, "Conversation not found.")
        check_shopping_revision(conv, payload.contextRevision)
        review = conv.get("chatCheckoutReview") or {}
        expiry = review.get("expiresAt")
        if (review.get("id") != payload.reviewId or review.get("revision") != payload.contextRevision
            or not expiry or expiry.replace(tzinfo=UTC) <= datetime.now(UTC)):
            raise conflict()
        cart = await db.carts.find_one(active_cart_scope(user["_id"], tenant["_id"]), session=session)
        if not cart or cart_version(cart) != review.get("cartVersion") or proposal_matches_cart(conv.get("pendingBasketConfirmation"), cart):
            raise conflict()
        details = review["details"]
        fresh = await validate_details(tenant, details["fulfillment"], details["paymentMethod"], details["notes"], details["customFields"])
        available_methods = fresh.pop("availableMethods", None)
        if fresh != details:
            raise conflict()
        validate_chat_payment(details["paymentMethod"], review["transactionType"], review["lines"], review["subtotal"], available_methods=available_methods)
        # Writing the reviewed conversation fences context switches and competing chat turns.
        now = datetime.now(UTC)
        result = await db.conversations.update_one(
            {**conversation_scope, "chatCheckoutReview.id": payload.reviewId, **unlocked_shopping_conversation(now)},
            {"$set": {"pendingOrderDraft": {}, "pendingBasketConfirmation": {}, "summary": "Order confirmed.", "updatedAt": now},
             "$unset": {"chatCheckoutReview": ""}}, session=session,
        )
        if not result.matched_count:
            raise conflict()
        await consume_cart(db, cart, transaction_id, session=session)
        transaction = await portal._build_transaction_from_items(
            tenant, cart["items"], details["fulfillment"], details["notes"], details["customFields"],
            user, profile, "customer_portal", review["transactionType"], details["paymentMethod"],
            _transaction_id=transaction_id, _expected_subtotal=review["subtotal"], _expected_commercial_lines=review["lines"],
            _chat_checkout=True, _session=session,
            _checkout_marker={"cartId": cart["_id"], "version": cart_version(cart), "channel": "chat",
                              "conversationId": conversation_id, "revision": payload.contextRevision},
        )
        return transaction, True

    transaction, created = await atomic_checkout(db, place)
    response = confirmed_order_view(transaction)
    if created:
        await portal.after_customer_checkout(tenant, transaction, user)
        try:
            await save_message({"_id": conversation_id}, tenant["_id"], "system",
                f"Order {transaction['transactionNumber']} placed successfully. Open your orders for payment and status.",
                intent="chat_order_confirmed", confidence=1.0)
        except Exception:
            logger.exception("Order placed; chat notification failed.")
    return response
