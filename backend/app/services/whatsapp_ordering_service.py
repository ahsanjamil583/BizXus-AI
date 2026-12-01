"""WhatsApp-specific conversation references and checkout over the existing basket.

No model can write a cart or place an order. Cart changes keep the existing proposal
handshake; order confirmation freezes a saved basket and uses existing order builders.
"""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from bson import ObjectId
from fastapi import HTTPException

from app.ai.agents.actions import is_affirmative
from app.ai.agents.tools import normalize_message_text
from app.db.atomic_checkout import atomic_checkout
from app.db.mongodb import get_database
from app.services.category_config_service import tenant_fulfillment_rules
from app.services.customer_cart_store import active_cart_scope, cart_changed, cart_version, consume_cart
from app.services.localization_service import normalize_optional_pk_phone_or_blank
from app.services.payment_service import get_customer_payment_options_for_tenant

REFERENCE_TTL = timedelta(minutes=30)


def live_reference(reference):
    if not isinstance(reference, dict):
        return False
    made = reference.get("at")
    if not isinstance(made, datetime):
        return False
    if made.tzinfo is None:
        made = made.replace(tzinfo=UTC)
    return -timedelta(minutes=2) <= datetime.now(UTC) - made <= REFERENCE_TTL


def resolve_product_reference(message, items, reference):
    """Only structured catalog IDs previously surfaced by this conversation count."""
    text = normalize_message_text(message)
    if not re.search(r"\b(?:this|that|it|these|those|same)\b", text) or not live_reference(reference):
        return []
    reference_words = {
        "kindly",
        "please",
        "add",
        "include",
        "order",
        "buy",
        "this",
        "that",
        "it",
        "these",
        "those",
        "same",
        "product",
        "products",
        "item",
        "items",
        "to",
        "the",
        "my",
        "cart",
        "basket",
        "one",
        "two",
        "of",
        "is",
        "available",
        "price",
        "what",
        "about",
    }
    if any(word not in reference_words and not word.isdigit() for word in text.split()):
        return []
    ids = set(reference.get("itemIds") or [])
    return [{**item, "agentMatchScore": 200, "agentMatchedVariant": None} for item in items if str(item["_id"]) in ids]


def safe_cart_reply(summary):
    if summary.get("isEmpty", True):
        return "Your cart is empty. Tell me the product name and quantity, for example: add 1 followed by the product name. I will ask you to confirm before adding it."
    lines = "; ".join(f"{line['quantity']} x {line['name']} ({line['currency']} {line['unitPrice']:,.2f} each)" for line in summary.get("lines", []))
    return f"Your saved cart: {lines}. Total {summary.get('currency', 'PKR')} {summary.get('subtotal', 0):,.2f}."


def ground_model_reply(reply, summary):
    # General information may still use the existing model. Operational claims may
    # only be emitted by deterministic handlers backed by successful storage actions.
    if re.search(
        r"\b(?:added|removed|updated|draft order|your order|order (?:is |has been )?(?:placed|confirmed)|delivery (?:address|details)|your cart)\b",
        reply,
        re.I,
    ):
        return safe_cart_reply(summary)
    return reply


def extract_labelled_details(message, allowed_fields):
    """Only read explicit labels for fields the saved checkout actually asked for."""
    labels = {
        "city": "addressCity",
        "street": "addressLine1",
        "address": "addressLine1",
        "name": "customerName",
        "phone": "customerPhone",
        "phine": "customerPhone",
        "landmark": "landmark",
    }
    found = {}
    for match in re.finditer(r"(?:^|[\n,;])\s*(city|street|address|landmark|name|phone|phine)\s*:\s*([^\n,;]+)", message, re.I):
        found[labels[match[1].lower()]] = match[2].strip()[:200]
    if "addressLine1" in found and found.get("landmark"):
        found["addressLine1"] += ", " + found["landmark"]
    result, errors = {}, []
    for key, value in found.items():
        if key not in allowed_fields:
            continue
        if key == "customerPhone":
            value = normalize_optional_pk_phone_or_blank(value)
            if not value:
                errors.append("Please give a valid Pakistan mobile number, such as 03XXXXXXXXX.")
                continue
        if key in {"customerName", "addressCity"} and (len(value) < 2 or not any(c.isalpha() for c in value)):
            errors.append(f"Please give a valid {'name' if key == 'customerName' else 'city'}.")
            continue
        if value:
            result[key] = value
    return result, errors


def _fingerprint(summary, draft, identity):
    data = {"lines": summary.get("lines", []), "checkout": draft, "kind": identity.kind, "account": identity.customerUserId}
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def _explicit_confirmation(message):
    text = normalize_message_text(message)
    return is_affirmative(message) or text in {"confirm order", "yes confirm order", "place order", "place my order", "confirm this order"}


def _order_reply(order):
    total = (order.get("pricing") or {}).get("total", 0)
    method = (order.get("paymentPreference") or {}).get("method", "cod")
    currency = (order.get("pricing") or {}).get("currency") or ((order.get("items") or [{}])[0]).get("currency") or "PKR"
    payment = (
        "Payment is recorded as paid."
        if order.get("paymentStatus") == "paid"
        else ("Cash on Delivery: unpaid; pay when you receive it." if method == "cod" else "Stripe Test payment is still pending.")
    )
    return f"Order {order['transactionNumber']} was created. Total {currency} {total:,.2f}. {payment}"


async def _submit_order(tenant, basket, conversation, pending):
    """One durable order ID and atomic claim per reviewed checkout snapshot."""
    db = get_database()
    query = {"_id": conversation["_id"], "tenantId": tenant["_id"], "channel": "whatsapp"}
    summary = await basket.summary()
    draft = await basket.get_checkout_draft()
    stored_lines = await basket._stored_lines()

    def line_scope(line):
        return (str(line.get("lineId") or line.get("itemId")), str(line.get("itemId")), line.get("quantity"), line.get("selectedVariantIndex"))

    if _fingerprint(summary, draft, basket.identity) != pending.get("fingerprint") or [line_scope(line) for line in stored_lines] != [
        line_scope(line) for line in summary.get("lines", [])
    ]:
        await db.conversations.update_one(query, {"$set": {"whatsappCheckout": {}}})
        return "Your cart changed. Request checkout again to review the updated order."
    live_tenant = await db.tenants.find_one(
        {"_id": tenant["_id"], "status": "active", "websiteStatus": "published", "settings.publicVisibility": True}
    )
    if not live_tenant:
        return "This business is not currently accepting public orders. Please contact the store."
    tenant = live_tenant
    claim_query = {**query, "whatsappCheckout": pending}
    order_id = pending["orderId"]
    requested = [
        {key: line.get(key) for key in ("itemId", "quantity", "selectedVariantIndex", "selectedVariantName", "selectedOptions", "variantSku")}
        for line in summary["lines"]
    ]
    fulfillment = {
        "type": draft.get("fulfillmentType") or "none",
        "address": {"line1": draft.get("addressLine1", ""), "city": draft.get("addressCity", "")},
    }
    if basket.kind == "cart":
        from app.services.customer_portal_common_service import get_customer_profile_and_user
        from app.services.customer_portal_service import _build_transaction_from_items, after_customer_checkout

        customer_id = ObjectId(basket.identity.customerUserId)
        scope = active_cart_scope(customer_id, tenant["_id"])
        user = await db.users.find_one({"_id": customer_id, "status": "active", "accountType": "customer"})
        if not user:
            return "Your customer account is unavailable. Please contact the store."
        profile, _ = await get_customer_profile_and_user(user)
        user = {**user, "fullName": draft.get("customerName") or user.get("fullName", "")}
        profile = {**profile, "phone": draft.get("customerPhone") or basket.identity.phone}

        async def place(session):
            previous = await db.transactions.find_one({"_id": order_id, "tenantId": tenant["_id"],
                "customerUserId": customer_id, "whatsappConversationId": conversation["_id"]}, session=session)
            if previous:
                return previous, False
            cart = await db.carts.find_one(scope, session=session)
            if (not cart or cart_version(cart) != pending.get("cartVersion") or cart["items"] != stored_lines
                or cart.get("checkoutDraft") != draft):
                raise cart_changed()
            result = await db.conversations.update_one(claim_query,
                {"$set": {"whatsappCheckout": {**pending, "status": "completed"}}}, session=session)
            if not result.matched_count:
                raise cart_changed()
            await consume_cart(db, cart, order_id, session=session)
            order = await _build_transaction_from_items(
                tenant, requested, fulfillment, "", {}, user, profile, "customer_portal",
                payment_method=draft["paymentMethod"], _transaction_id=order_id,
                _whatsapp_conversation_id=conversation["_id"], _expected_subtotal=summary["subtotal"],
                _session=session, _checkout_marker={"cartId": cart["_id"], "version": cart_version(cart), "channel": "whatsapp"},
            )
            return order, True

        try:
            order, created = await atomic_checkout(db, place)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, str) else "Please review your order details."
            return f"The order could not be created. {detail}"
        if created:
            await after_customer_checkout(tenant, order, user)
    else:
        from app.services.public_website_service import create_public_transaction

        claimed = await db.conversations.find_one_and_update(
            {**claim_query, "basketDraft.items": stored_lines, "checkoutDraft": draft},
            {"$set": {"whatsappCheckout.status": "creating"}},
        )
        if not claimed:
            return "This checkout is already being processed. Please wait; do not submit another order."
        payload = SimpleNamespace(
            customerName=draft["customerName"], customerPhone=draft["customerPhone"], customerEmail="",
            transactionType="auto", paymentMethod=draft["paymentMethod"], items=requested,
            fulfillment=fulfillment, notes="", customFields={}, conversationId=None,
        )
        try:
            await create_public_transaction(tenant["slug"], payload, _transaction_id=order_id,
                _whatsapp_conversation_id=conversation["_id"], _expected_subtotal=summary["subtotal"])
            order = await db.transactions.find_one({"_id": order_id, "tenantId": tenant["_id"]})
        except Exception as exc:
            existing = await db.transactions.find_one({"_id": order_id, "tenantId": tenant["_id"]})
            if existing:
                return "Your order submission is being checked. Please contact the store before trying again."
            await db.conversations.update_one(query, {"$set": {"whatsappCheckout": {}}})
            detail = (exc.detail if isinstance(exc, HTTPException) and isinstance(exc.detail, str)
                      and exc.status_code in {404, 409, 422, 429}
                      else "Please review availability, payment and required details with the store.")
            return f"The order could not be created. Your cart is preserved. {detail} Then request checkout again."
        if not order:
            return "Your order submission is being checked. Please contact the store before trying again."
        cleared = await db.conversations.update_one(
            {**query, "basketDraft.items": stored_lines}, {"$set": {"basketDraft.items": [], "checkoutDraft": {}}}
        )
        if not cleared.matched_count:
            return "Your order was submitted, but its cart needs review. Please contact the store before trying again."
        await db.conversations.update_one(query, {"$set": {"whatsappCheckout": {**pending, "status": "completed"}}})
    reply = _order_reply(order)
    if draft["paymentMethod"] == "stripe_test":
        try:
            from app.services.stripe_checkout_service import create_checkout, public_payment_token

            user = {"_id": ObjectId(basket.identity.customerUserId)} if basket.kind == "cart" else None
            payment = await create_checkout(
                str(order_id),
                user=user,
                slug=tenant["slug"] if user is None else None,
                access_token=public_payment_token(order) if user is None else "",
            )
            reply += " Complete Stripe Test payment here: " + payment["checkoutUrl"]
        except Exception:
            reply += " The payment link is unavailable; contact the store. Do not place the order again."
    return reply


async def advance_checkout(state, basket, conversation, previous_pending):
    """Return a deterministic checkout response or None for ordinary catalog chat."""
    if not conversation or not conversation.get("_id"):
        return None
    db = get_database()
    query = {"_id": conversation["_id"], "tenantId": state.tenant["_id"], "channel": "whatsapp"}
    current = await db.conversations.find_one(query) or {}
    pending = current.get("whatsappCheckout") or {}
    intent = state.basketPlan.get("intent")
    confirmation = _explicit_confirmation(state.userMessage)
    if pending.get("status") == "ready" and not confirmation:
        # Only the immediate answer to the displayed review can confirm it. A later
        # yes to opening hours or a product question must not submit an old checkout.
        await db.conversations.update_one({**query, "whatsappCheckout": pending}, {"$set": {"whatsappCheckout": {}}})
        pending = {}
    if pending.get("status") == "creating":
        return "Your order submission is being checked. Please wait or contact the store; do not submit again."
    if pending.get("status") == "completed" and confirmation and state.basket.get("isEmpty", True):
        order = await db.transactions.find_one({"_id": pending["orderId"], "tenantId": state.tenant["_id"]})
        return _order_reply(order) if order else "Please contact the store to check your last order."
    if state.basketActions.get("blocked") == "awaiting_confirmation" or state.basketPlan.get("clarification"):
        return None
    if state.basket.get("isEmpty", True):
        if (
            intent in {"checkout", "view_cart", "add_to_cart"}
            or state.intentProfile.get("intent") == "place_order"
            or not normalize_message_text(state.userMessage)
        ):
            return safe_cart_reply(state.basket)
        return None

    asked = set((previous_pending or {}).get("awaitingDetails") or [])
    editable = asked | {key for key, value in state.checkoutDraft.items() if value}
    details, errors = extract_labelled_details(state.userMessage, editable)
    if details:
        state.checkoutDraft = await basket.set_checkout_draft(details)
    # WhatsApp labels and choices are handled here; web form extraction stays intact.
    if "fulfillmentType" in asked and normalize_message_text(state.userMessage) == "deliveryy":
        state.checkoutDraft = await basket.set_checkout_draft({"fulfillmentType": "delivery"})
    if "paymentMethod" in editable and normalize_message_text(state.userMessage) in {"stripe", "stripe test", "card", "online payment"}:
        state.checkoutDraft = await basket.set_checkout_draft({"paymentMethod": "stripe_test"})
    draft = state.checkoutDraft
    methods = await get_customer_payment_options_for_tenant(state.tenant["_id"], allow_otp=False)
    codes = {row["code"] for row in methods.get("methods", [])}
    missing, fields = [], []
    allowed = tenant_fulfillment_rules(state.tenant)["allowedTypes"]
    fulfillment = draft.get("fulfillmentType")
    if not allowed:
        missing.append("This business has no available fulfillment option. Please contact the store.")
    elif (fulfillment and fulfillment not in allowed) or (not fulfillment and any(value != "none" for value in allowed)):
        missing.append("Choose " + " or ".join(value for value in allowed if value != "none") + ".")
        fields.append("fulfillmentType")
    if fulfillment == "delivery":
        for field, prompt in (("addressLine1", "Street/address"), ("addressCity", "City")):
            if not draft.get(field):
                missing.append(f"Send {prompt}: your details.")
                fields.append(field)
    if draft.get("paymentMethod") not in codes:
        missing.append("Choose a payment method: " + ", ".join(row["label"] for row in methods.get("methods", [])) + ".")
        fields.append("paymentMethod")
    if not draft.get("customerName") and not basket.identity.customerUserId:
        missing.append("Send Name: your name.")
        fields.append("customerName")
    # A provider number determines cart identity, but a checkout contact must be valid.
    if not normalize_optional_pk_phone_or_blank(draft.get("customerPhone") or (basket.identity.phone if basket.identity.customerUserId else "")):
        missing.append("Send Phone: your Pakistan mobile number (03XXXXXXXXX).")
        fields.append("customerPhone")
    state.checkoutReadiness = {**state.checkoutReadiness, "canCheckout": not missing, "missing": missing, "missingFields": fields}
    state.pendingConfirmation = {**state.pendingConfirmation, "awaitingDetails": fields}
    if basket.kind == "cart":
        state.basket = await basket.summary()
        current_cart_version = basket.observed_version
    fingerprint = _fingerprint(state.basket, draft, basket.identity)
    if pending.get("status") == "ready" and confirmation and not missing:
        if (pending.get("fingerprint") == fingerprint and live_reference(pending)
            and (basket.kind != "cart" or pending.get("cartVersion") == current_cart_version)):
            reply = await _submit_order(state.tenant, basket, conversation, pending)
            state.basket = await basket.summary()
            state.checkoutDraft = await basket.get_checkout_draft()
            if state.basket.get("isEmpty", True):
                state.pendingConfirmation = {}
            return reply
        await db.conversations.update_one(query, {"$set": {"whatsappCheckout": {}}})
        errors.append("Your cart or checkout details changed. Please review the updated summary before confirming.")
    progressing = (
        intent == "checkout"
        or bool(details)
        or bool(errors)
        or bool(state.basketActions.get("applied"))
        or (
            editable
            and normalize_message_text(state.userMessage)
            in {"delivery", "deliveryy", "pickup", "cod", "cash", "cash on delivery", "stripe", "stripe test", "card", "online payment"}
        )
        or confirmation
    )
    if not progressing:
        return None
    prefix = " ".join(errors)
    summary = safe_cart_reply(state.basket)
    if missing:
        if pending.get("status") == "ready":
            await db.conversations.update_one(query, {"$set": {"whatsappCheckout": {}}})
        return " ".join(part for part in (prefix, summary, *missing) if part)
    pending = {"status": "ready", "fingerprint": fingerprint, "orderId": ObjectId(), "at": datetime.now(UTC)}
    if basket.kind == "cart":
        pending["cartVersion"] = current_cart_version
    await db.conversations.update_one(query, {"$set": {"whatsappCheckout": pending}})
    fulfillment_text = fulfillment or "none"
    if fulfillment == "delivery":
        fulfillment_text += f" to {draft['addressLine1']}, {draft['addressCity']}"
    contact = ", ".join(value for value in (draft.get("customerName"), draft.get("customerPhone") or basket.identity.phone) if value)
    return f"{prefix} {summary} Fulfillment: {fulfillment_text}. Contact: {contact}. Payment: {draft['paymentMethod']}. No order has been placed yet. Reply CONFIRM ORDER to place this order.".strip()
