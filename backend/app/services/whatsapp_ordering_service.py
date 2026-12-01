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
from app.core.cart_lines import cart_line_key
from app.db.atomic_checkout import atomic_checkout
from app.db.mongodb import get_database
from app.services.category_config_service import tenant_fulfillment_rules
from app.services.custom_field_service import list_customer_transaction_fields, validate_custom_values_for_tenant_oid
from app.services.customer_cart_store import active_cart_scope, cart_changed, cart_version, consume_cart
from app.services.localization_service import normalize_optional_pk_phone_or_blank
from app.services.payment_service import get_customer_payment_options_for_tenant
from app.services.stripe_checkout_service import validate_chat_payment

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


_UNVERIFIED_CHECKOUT_CLAIM = re.compile(
    r"\b(?:(?:i(?:['’]ve| have)?|we(?:['’]ve| have)?|successfully|just)\s+(?:added|removed|updated|cleared)\b"
    r"|(?:added|removed)\b[^.!?\n]*\b(?:to|from)\s+(?:your|the)\s+(?:cart|basket)\b"
    r"|(?:your |the )?(?:order|cart|basket)\s+(?:is |was |has been )?(?:placed|confirmed|created|updated|cleared|paid)\b"
    r"(?!\s+(?:once|when|after|if|upon)\b)"
    r"|payment\s+(?:(?:has been|was)\s+(?:received|recorded)|successful)\b"
    r"|your payment\s+(?:is\s+)?(?:received|complete|confirmed)\b(?!\s+(?:at|once|when|after|if|upon)\b)"
    r"|(?:i(?:['’]ve| have)?|we(?:['’]ve| have)?)\s+(?:placed|confirmed|created)\s+(?:your|the|an)\s+order\b"
    r"|(?:reply|type|say)\s+[\x22'“‘]*\s*confirm(?:\s+(?:your|the|this))?\s+order\b"
    r"|draft order\s*:|(?:your |the )?draft order\s+is\s+ready\b"
    r"|(?:provide|send|share|enter)\s+(?:(?:your|the)\s+)?(?:delivery (?:address|details)|payment details)\b"
    r"|(?:add|remove|update|confirm|place|pay)\s+kar\s+(?:diya|di|diy[ae])\b"
    r"|(?:order|payment)\s+(?:confirm|receive|place)\s+(?:ho gaya|ho gayi|kar diya)\b)",
    re.I,
)


def ground_model_reply(reply, summary):
    """Remove checkout claims from prose while retaining unrelated answers."""
    sentences = re.split(r"(?<=[.!?])(?=\s)|(?<=\n)", reply)
    safe = [sentence for sentence in sentences if not _UNVERIFIED_CHECKOUT_CLAIM.search(sentence)]
    if len(safe) == len(sentences):
        return reply
    answer = "".join(safe).strip()
    return "\n\n".join(part for part in (answer, safe_cart_reply(summary)) if part)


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


def _read_custom_fields(message, fields):
    updates = {}
    definitions = {field["key"]: field for field in fields}
    for match in re.finditer(r"^\s*field\s+([a-z0-9_-]+)\s*:\s*(.+)$", message, re.I | re.M):
        key, value = match[1].lower(), match[2].strip()
        field = definitions.get(key)
        if not field or not value or len(value) > 1000:
            continue
        options = {str(option).lower(): option for option in field.get("options", [])}
        if field["type"] == "number":
            try:
                value = float(value)
            except ValueError:
                pass
        elif field["type"] == "boolean":
            value = {"true": True, "false": False, "yes": True, "no": False}.get(value.lower(), value)
        elif field["type"] == "select":
            value = options.get(value.lower(), value)
        elif field["type"] == "multi_select":
            value = [options.get(option.lower(), option) for part in value.split(",") if (option := part.strip())]
        elif field["type"] == "file":
            continue
        updates[key] = value
    return updates


def _custom_field_prompt(field):
    if field["type"] == "file":
        return f"Please use the store's website checkout or contact the store to submit {field['label']}."
    hint = ", ".join(field.get("options", [])) or {"boolean": "yes or no", "date": "YYYY-MM-DD"}.get(field["type"], "your answer")
    return f"Send Field {field['key']}: {hint} ({field['label']})."


def _fingerprint(summary, draft, identity, custom_fields=None):
    data = {"lines": summary.get("lines", []), "checkout": draft, "kind": identity.kind, "account": identity.customerUserId}
    if custom_fields is not None:
        data["customFields"] = custom_fields
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def _explicit_confirmation(message):
    text = normalize_message_text(message)
    return is_affirmative(message) or text in {"confirm order", "yes confirm order", "place order", "place my order", "confirm this order"}


def _order_reply(order):
    total = (order.get("pricing") or {}).get("total", 0)
    method = (order.get("paymentPreference") or {}).get("method", "cod")
    currency = (order.get("pricing") or {}).get("currency") or ((order.get("items") or [{}])[0]).get("currency") or "PKR"
    if order.get("status") == "cancelled":
        return f"Order {order['transactionNumber']} was cancelled."
    if order.get("paymentStatus") == "refunded":
        return f"Order {order['transactionNumber']} was refunded."
    payment = (
        "Payment is recorded as paid."
        if order.get("paymentStatus") == "paid"
        else ("Cash on Delivery: unpaid; pay when you receive it." if method == "cod" else "Stripe Test payment is still pending.")
    )
    return f"Order {order['transactionNumber']} was created. Total {currency} {total:,.2f}. {payment}"


async def _order_reply_with_payment(order, tenant, basket):
    reply = _order_reply(order)
    if ((order.get("paymentPreference") or {}).get("method") != "stripe_test"
            or order.get("paymentStatus") in {"paid", "refunded"}
            or order.get("status") == "cancelled"):
        return reply
    try:
        from app.services.stripe_checkout_service import create_checkout, public_payment_token

        user = {"_id": ObjectId(basket.identity.customerUserId)} if basket.kind == "cart" else None
        payment = await create_checkout(
            str(order["_id"]), user=user, slug=tenant["slug"] if user is None else None,
            access_token=public_payment_token(order) if user is None else "",
        )
        return reply + " Complete Stripe Test payment here: " + payment["checkoutUrl"]
    except Exception:
        return reply + " The payment link is unavailable. Reply PAYMENT LINK to retry payment for this order."


def _checkout_order_query(tenant, conversation, order_id):
    return {"_id": order_id, "tenantId": tenant["_id"], "whatsappConversationId": conversation["_id"]}


async def _submit_order(tenant, basket, conversation, pending, custom_fields=None):
    """One durable order ID and atomic claim per reviewed checkout snapshot."""
    db = get_database()
    query = {"_id": conversation["_id"], "tenantId": tenant["_id"], "channel": "whatsapp"}
    summary = await basket.summary()
    draft = await basket.get_checkout_draft()
    stored_lines = await basket._stored_lines()

    def line_scope(line):
        return (str(line.get("lineId") or line.get("itemId")), str(line.get("itemId")), line.get("quantity"), line.get("selectedVariantIndex"))

    reviewed_fields = custom_fields if pending.get("includesCustomFields") else None
    if _fingerprint(summary, draft, basket.identity, reviewed_fields) != pending.get("fingerprint") or [line_scope(line) for line in stored_lines] != [
        line_scope(line) for line in summary.get("lines", [])
    ]:
        await db.conversations.update_one({**query, "whatsappCheckout": pending}, {"$set": {"whatsappCheckout": {}}})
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
                {"$set": {"whatsappCheckout": {**pending, "status": "completed"}, "whatsappLastOrderId": order_id},
                 "$unset": {"whatsappCustomFields": ""}}, session=session)
            if not result.matched_count:
                raise cart_changed()
            await consume_cart(db, cart, order_id, session=session)
            order = await _build_transaction_from_items(
                tenant, requested, fulfillment, "", custom_fields or {}, user, profile, "customer_portal",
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
        except Exception:
            return "The order could not be verified. Reply CONFIRM ORDER again to check this same submission."
        if created:
            await after_customer_checkout(tenant, order, user)
    else:
        from app.services.public_website_service import _create_public_transaction, after_public_transaction

        payload = SimpleNamespace(
            customerName=draft["customerName"], customerPhone=draft["customerPhone"], customerEmail="",
            transactionType="auto", paymentMethod=draft["paymentMethod"], items=requested,
            fulfillment=fulfillment, notes="", customFields=custom_fields or {}, conversationId=None,
        )

        async def place(session):
            previous = await db.transactions.find_one(_checkout_order_query(tenant, conversation, order_id), session=session)
            if previous:
                return previous, False
            result = await db.conversations.update_one(
                {**claim_query, "basketDraft.items": stored_lines, "checkoutDraft": draft},
                {"$set": {"basketDraft.items": [], "checkoutDraft": {}, "whatsappCheckout": {**pending, "status": "completed"},
                          "whatsappLastOrderId": order_id},
                 "$unset": {"whatsappCustomFields": ""}},
                session=session,
            )
            if not result.matched_count:
                raise cart_changed()
            order = await _create_public_transaction(
                tenant, payload, _transaction_id=order_id, _whatsapp_conversation_id=conversation["_id"],
                _expected_subtotal=summary["subtotal"], _require_items=True, _session=session,
            )
            return order, True

        try:
            order, created = await atomic_checkout(db, place)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, str) else "Review your required checkout details."
            return f"The order could not be created. Your cart is preserved. {detail}"
        except Exception:
            return "The order could not be verified. Reply CONFIRM ORDER again to check this same submission."
        if created:
            await after_public_transaction(tenant, payload, order)
    return await _order_reply_with_payment(order, tenant, basket)


async def _recover_guest_checkout(state, basket, conversation, current, pending, query, confirmation):
    db = get_database()
    order = await db.transactions.find_one(_checkout_order_query(state.tenant, conversation, pending["orderId"]))
    if order:
        inventory_status = order.get("inventoryStatus")
        terminal = order.get("status") == "cancelled" or order.get("paymentStatus") == "refunded"
        stock_confirmed = inventory_status in {"reserved", "deducted", "not_required"} or (terminal and inventory_status == "released")
        if order.get("inventoryOperation") or (order.get("transactionType") == "order" and not stock_confirmed):
            return f"Order {order['transactionNumber']} needs an inventory check. Contact the store with this reference."
        stored_lines = (current.get("basketDraft") or {}).get("items") or []
        match = {**query, "whatsappCheckout": pending}
        if stored_lines:
            saved_lines = [(cart_line_key(line), line.get("quantity")) for line in stored_lines]
            order_lines = [(cart_line_key(line), line.get("quantity")) for line in order.get("items", [])]
            if saved_lines != order_lines:
                return f"Order {order['transactionNumber']} exists, but the cart changed. Contact the store with this reference."
            match["basketDraft.items"] = stored_lines
        result = await db.conversations.update_one(
            match, {"$set": {"basketDraft.items": [], "checkoutDraft": {}, "whatsappCheckout": {**pending, "status": "completed"},
                              "whatsappLastOrderId": order["_id"]},
                    "$unset": {"whatsappCustomFields": ""}},
        )
        if result.matched_count:
            state.basket = await basket.summary()
            state.checkoutDraft = await basket.get_checkout_draft()
            state.pendingConfirmation = {}
        return await _order_reply_with_payment(order, state.tenant, basket)
    started = pending.get("at")
    if isinstance(started, datetime) and datetime.now(UTC) - started.replace(tzinfo=UTC) < timedelta(minutes=2):
        return "Your order is being checked. Reply CONFIRM ORDER again in a moment."
    if not confirmation:
        return "Reply CONFIRM ORDER to recover your previous checkout."
    validated = await validate_custom_values_for_tenant_oid(
        state.tenant["_id"], "transactions", "transaction", current.get("whatsappCustomFields") or {}, form_only=True,
    )
    if not validated["valid"]:
        await db.conversations.update_one({**query, "whatsappCheckout": pending}, {"$set": {"whatsappCheckout": {}}})
        return "Your cart is preserved. Request checkout again to provide the required details."
    reply = await _submit_order(state.tenant, basket, conversation, pending, validated["values"])
    state.basket = await basket.summary()
    state.checkoutDraft = await basket.get_checkout_draft()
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
    payment_link = normalize_message_text(state.userMessage) in {"payment link", "retry payment", "stripe link"}
    if payment_link and pending.get("status") != "creating":
        last_order_id = current.get("whatsappLastOrderId") or (pending.get("orderId") if pending.get("status") == "completed" else None)
        order = await db.transactions.find_one(_checkout_order_query(state.tenant, conversation, last_order_id)) if last_order_id else None
        if order:
            if pending.get("status") == "ready":
                await db.conversations.update_one({**query, "whatsappCheckout": pending}, {"$set": {"whatsappCheckout": {}}})
            return await _order_reply_with_payment(order, state.tenant, basket)
        return "There is no saved order to pay for in this conversation."
    if pending.get("status") == "ready" and not confirmation:
        # Only the immediate answer to the displayed review can confirm it. A later
        # yes to opening hours or a product question must not submit an old checkout.
        await db.conversations.update_one({**query, "whatsappCheckout": pending}, {"$set": {"whatsappCheckout": {}}})
        pending = {}
    if pending.get("status") == "creating":
        return await _recover_guest_checkout(state, basket, conversation, current, pending, query, confirmation)
    if pending.get("status") == "completed" and confirmation and state.basket.get("isEmpty", True):
        order = await db.transactions.find_one(_checkout_order_query(state.tenant, conversation, pending["orderId"]))
        return await _order_reply_with_payment(order, state.tenant, basket) if order else "Please contact the store to check your last order."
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
    if not codes:
        missing.append("This store has no checkout payment method enabled. Please contact the store.")
    elif draft.get("paymentMethod") not in codes:
        missing.append("Choose a payment method: " + ", ".join(row["label"] for row in methods.get("methods", [])) + ".")
        fields.append("paymentMethod")
    if not draft.get("customerName") and not basket.identity.customerUserId:
        missing.append("Send Name: your name.")
        fields.append("customerName")
    # A provider number determines cart identity, but a checkout contact must be valid.
    if not normalize_optional_pk_phone_or_blank(draft.get("customerPhone") or (basket.identity.phone if basket.identity.customerUserId else "")):
        missing.append("Send Phone: your Pakistan mobile number (03XXXXXXXXX).")
        fields.append("customerPhone")
    saved_custom_fields = current.get("whatsappCustomFields") or {}
    custom_definitions = await list_customer_transaction_fields(state.tenant["_id"])
    custom_updates = _read_custom_fields(state.userMessage, custom_definitions)
    if custom_updates:
        saved_custom_fields = {**saved_custom_fields, **custom_updates}
        await db.conversations.update_one(query, {"$set": {"whatsappCustomFields": saved_custom_fields}})
    validated = await validate_custom_values_for_tenant_oid(
        state.tenant["_id"], "transactions", "transaction", saved_custom_fields, form_only=True,
    )
    definitions = {field["key"]: field for field in custom_definitions}
    for error in validated["errors"]:
        field = definitions.get(error["key"])
        missing.append(error["message"] + (" " + _custom_field_prompt(field) if field else ""))
    if draft.get("paymentMethod") == "stripe_test" and "stripe_test" in codes:
        try:
            validate_chat_payment("stripe_test", "order", state.basket["lines"], state.basket["subtotal"], available_methods=codes)
        except HTTPException as exc:
            missing.append(str(exc.detail))
            fields.append("paymentMethod")
    state.checkoutReadiness = {**state.checkoutReadiness, "canCheckout": not missing, "missing": missing, "missingFields": fields}
    state.pendingConfirmation = {**state.pendingConfirmation, "awaitingDetails": fields}
    if basket.kind == "cart":
        state.basket = await basket.summary()
        current_cart_version = basket.observed_version
    fingerprint = _fingerprint(state.basket, draft, basket.identity, validated["values"])
    if pending.get("status") == "ready" and confirmation and not missing:
        if (pending.get("fingerprint") == fingerprint and live_reference(pending)
            and (basket.kind != "cart" or pending.get("cartVersion") == current_cart_version)):
            reply = await _submit_order(state.tenant, basket, conversation, pending, validated["values"])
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
        or bool(custom_updates)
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
    pending = {"status": "ready", "fingerprint": fingerprint, "includesCustomFields": True, "orderId": ObjectId(), "at": datetime.now(UTC)}
    if basket.kind == "cart":
        pending["cartVersion"] = current_cart_version
    await db.conversations.update_one(query, {"$set": {"whatsappCheckout": pending}})
    fulfillment_text = fulfillment or "none"
    if fulfillment == "delivery":
        fulfillment_text += f" to {draft['addressLine1']}, {draft['addressCity']}"
    contact = ", ".join(value for value in (draft.get("customerName"), draft.get("customerPhone") or basket.identity.phone) if value)
    custom_review = ", ".join(
        f"{field['label']}: {validated['values'][field['key']]}"
        for field in custom_definitions
        if validated["values"].get(field["key"]) not in (None, "", []) and field["type"] != "file"
    )
    extra = f" Details: {custom_review}." if custom_review else ""
    return f"{prefix} {summary} Fulfillment: {fulfillment_text}. Contact: {contact}. Payment: {draft['paymentMethod']}.{extra} No order has been placed yet. Reply CONFIRM ORDER to place this order.".strip()
