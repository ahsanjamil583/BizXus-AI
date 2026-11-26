"""Test-only Stripe Checkout lifecycle. All settlement uses an exact, stored attempt.

The order lease serializes checkout/settlement across API instances. Stripe's own
idempotency key survives HTTP timeouts; event leases can be reclaimed after crashes.
No browser return URL is evidence of payment.
"""
import json
import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from urllib.parse import urljoin, urlparse
from uuid import uuid4

import httpx
import jwt
from bson import ObjectId
from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.config import settings
from app.core.object_ids import parse_object_id, serialize_document
from app.core.public_views import customer_order_view
from app.db.mongodb import get_database
from app.integrations.payments.provider_base import PaymentContext, PaymentProviderError
from app.integrations.payments.providers import StripeProvider


def payments():
    # Keep the existing payment summaries, notifications and permission checks shared.
    from app.services import payment_service
    return payment_service


def minor_units(amount) -> int:
    try:
        value = Decimal(str(amount))
        if not value.is_finite() or value <= 0:
            raise ValueError
        return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (ValueError, InvalidOperation, TypeError):
        raise HTTPException(422, "Invalid payment amount.") from None


def require_test_configuration():
    if not settings.stripe_test_ready:
        raise HTTPException(503, "Stripe test payments are not configured. Cash on Delivery remains available.")


@asynccontextmanager
async def order_lease(transaction_id):
    db = get_database()
    token = uuid4().hex
    now = datetime.now(UTC)
    order = await db.transactions.find_one_and_update(
        {"_id": transaction_id, "workflowOperation": {"$exists": False}, "inventoryOperation": {"$exists": False},
         "$or": [{"paymentOperation": {"$exists": False}}, {"paymentOperation.expiresAt": {"$lt": now}}]},
        {"$set": {"paymentOperation": {"token": token, "expiresAt": now + timedelta(seconds=90)}}},
        return_document=ReturnDocument.AFTER,
    )
    if not order:
        raise HTTPException(503, "This order is being updated. Please retry shortly.")
    try:
        yield order
    finally:
        await db.transactions.update_one({"_id": transaction_id, "paymentOperation.token": token}, {"$unset": {"paymentOperation": ""}})


async def retrieve_session(session_id):
    require_test_configuration()
    if not re.fullmatch(r"cs_test_[A-Za-z0-9_]+", str(session_id or "")):
        raise HTTPException(422, "Invalid Stripe test session reference.")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(f"https://api.stripe.com/v1/checkout/sessions/{session_id}", auth=(settings.stripe_secret_key, ""))
        response.raise_for_status()
        session = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Stripe could not be checked. Please retry shortly.") from exc
    if session.get("livemode") is not False or session.get("id") != session_id:
        raise HTTPException(422, "Stripe session environment or identity mismatch.")
    return session


def validate_session(session, order, record):
    metadata = session.get("metadata") or {}
    expected = {"tenantId": str(order["tenantId"]), "transactionId": str(order["_id"]), "paymentRecordId": str(record["_id"])}
    if record.get("verificationVersion") == 2:
        expected["customerUserId"] = str(record.get("customerUserId") or "guest")
        customer_matches = record.get("customerUserId") == order.get("customerUserId")
    else:
        # Older stored attempts lack customer metadata. Their existing session id,
        # record id, order id, tenant and original creator must all still match.
        customer_matches = bool(record.get("providerSessionId")) and record.get("createdBy") == order.get("customerUserId")
    if (session.get("livemode") is not False or session.get("mode") != "payment"
            or any(metadata.get(key) != value for key, value in expected.items())
            or session.get("client_reference_id") != str(order["_id"])
            or record.get("tenantId") != order["tenantId"] or record.get("transactionId") != order["_id"]
            or record.get("provider") != "stripe" or record.get("providerMode") != "test"
            or record.get("method") != "stripe_test"
            or not customer_matches
            or (record.get("providerSessionId") and session.get("id") != record["providerSessionId"])):
        raise HTTPException(422, "Stripe payment identity does not match this order.")
    if (type(session.get("amount_total")) is not int or session["amount_total"] != minor_units(record["amount"])
            or str(session.get("currency") or "").upper() != str(record.get("currency") or "").upper()):
        raise HTTPException(422, "Stripe payment amount or currency mismatch.")
    if not re.fullmatch(r"cs_test_[A-Za-z0-9_]+", str(session.get("id") or "")):
        raise HTTPException(422, "Invalid Stripe test session.")


def return_url(default, override=""):
    target = override or urljoin(settings.frontend_base_url.rstrip("/") + "/", default.lstrip("/"))
    expected = urlparse(settings.frontend_base_url)
    parsed = urlparse(target)
    if (parsed.scheme, parsed.netloc) != (expected.scheme, expected.netloc) or parsed.username or parsed.password:
        raise HTTPException(422, "Payment return URL must belong to this application.")
    return target


def public_payment_token(order):
    return jwt.encode({"purpose": "public_payment", "transactionId": str(order["_id"]), "tenantId": str(order["tenantId"]),
                       "exp": datetime.now(UTC) + timedelta(hours=1)}, settings.signing_key, algorithm=settings.jwt_algorithm)


async def authorize(order_id, user=None, slug=None, access_token="", session_id=""):
    db = get_database()
    query = {"_id": parse_object_id(order_id, "orderId")}
    if user is not None:
        query["customerUserId"] = user["_id"]
    else:
        tenant = await db.tenants.find_one({"slug": slug, "status": "active", "websiteStatus": "published", "settings.publicVisibility": True})
        if not tenant:
            raise HTTPException(404, "Published business not found.")
        query.update({"tenantId": tenant["_id"], "$or": [
            {"source": {"$in": ["public_website", "public_chat"]}},
            {"source": "website", "channel": "whatsapp", "whatsappConversationId": {"$type": "objectId"}},
        ]})
    order = await db.transactions.find_one(query)
    if not order:
        raise HTTPException(404, "Order not found.")
    if user is None:
        permitted = False
        if access_token:
            try:
                claims = jwt.decode(access_token, settings.signing_key, algorithms=[settings.jwt_algorithm])
                permitted = claims.get("purpose") == "public_payment" and claims.get("transactionId") == str(order["_id"]) and claims.get("tenantId") == str(order["tenantId"])
            except jwt.PyJWTError:
                pass
        elif re.fullmatch(r"cs_test_[A-Za-z0-9_]{20,}", session_id):
            # The unguessable Stripe return reference is scoped to this exact order.
            permitted = bool(await db.payment_records.find_one({"tenantId": order["tenantId"], "transactionId": order["_id"], "provider": "stripe", "providerSessionId": session_id}))
        if not permitted:
            raise HTTPException(403, "A valid order payment reference is required.")
    return order


async def create_checkout(order_id, user=None, slug=None, success_url="", cancel_url="", access_token=""):
    require_test_configuration()
    p = payments()
    db = get_database()
    order = await authorize(order_id, user, slug, access_token=access_token)
    options = await p.get_customer_payment_options_for_tenant(order["tenantId"])
    p.normalize_customer_payment_preference("stripe_test", options)
    if order.get("transactionType") not in p.PAYABLE_TRANSACTION_TYPES or order.get("status") in {"cancelled", "rejected", "refunded"}:
        raise HTTPException(422, "This order cannot be paid online.")
    if slug:
        base = f"/businesses/{slug}"
        default_success = f"{base}?payment=stripe_success&order={order['_id']}"
        default_cancel = f"{base}?payment=stripe_cancelled&order={order['_id']}"
    else:
        default_success = settings.stripe_success_path.replace("{orderId}", str(order["_id"]))
        default_cancel = settings.stripe_cancel_path.replace("{orderId}", str(order["_id"]))
    success = return_url(default_success, success_url)
    cancel = return_url(default_cancel, cancel_url)
    if "session_id=" not in success:
        success += ("&" if "?" in success else "?") + "session_id={CHECKOUT_SESSION_ID}"
    async with order_lease(order["_id"]) as order:
        if order.get("status") in {"cancelled", "rejected", "refunded"}:
            raise HTTPException(422, "This order cannot be paid online.")
        summary = await p._calculate_payment_summary(order["tenantId"], order)
        if summary["balance"] <= 0:
            raise HTTPException(422, "This order is already paid.")
        balance = summary["balance"]
        currency = p._stripe_currency_for(order)
        previous = await db.payment_records.find_one({"transactionId": order["_id"], "provider": "stripe", "status": "pending_verification"}, sort=[("createdAt", -1)])
        if previous and previous.get("providerSessionId"):
            session = await retrieve_session(previous["providerSessionId"])
            validate_session(session, order, previous)
            if session.get("payment_status") == "paid":
                await apply_session(session, order, previous)
                raise HTTPException(409, "Stripe has already received payment. Refresh this order.")
            if session.get("status") == "open":
                if minor_units(previous["amount"]) != minor_units(balance):
                    raise HTTPException(409, "The order balance changed while checkout was open. Reconcile or expire the existing Stripe session first.")
                return {"checkoutUrl": session["url"], "sessionId": session["id"], "paymentRecordId": str(previous["_id"]), "reused": True}
            if session.get("status") == "complete":
                raise HTTPException(409, "Stripe is still processing this payment. Check payment status before retrying.")
            await apply_session(session, order, previous)
            previous = None
        now = datetime.now(UTC)
        # A timeout during session creation is uncertain, not a failed payment. Reuse
        # the same attempt and Stripe idempotency key until its outcome is known.
        record = previous or {
            "_id": ObjectId(), "tenantId": order["tenantId"], "transactionId": order["_id"],
            "customerUserId": order.get("customerUserId"), "transactionNumber": order.get("transactionNumber", ""),
            "customerSnapshot": order.get("customerSnapshot", {}), "recordType": "payment", "amount": float(balance),
            "currency": currency, "method": "stripe_test", "methodLabel": "Stripe (Test)", "status": "pending_verification",
            "provider": "stripe", "providerMode": "test", "providerSessionId": "", "createdAt": now, "updatedAt": now,
            "verificationVersion": 2,
            "checkoutSuccessUrl": success, "checkoutCancelUrl": cancel,
        }
        if not previous:
            await db.payment_records.insert_one(record)
        elif minor_units(record["amount"]) != minor_units(balance):
            raise HTTPException(409, "An uncertain checkout attempt needs reconciliation before the amount can change.")
        context = PaymentContext(provider="stripe", reference=str(record["_id"]), amount=record["amount"], currency=record["currency"],
                                 order_id=str(order["_id"]), order_number=order.get("transactionNumber", ""), tenant_id=str(order["tenantId"]),
                                 customer_email=(order.get("customerSnapshot") or {}).get("email") or "",
                                 success_url=record["checkoutSuccessUrl"], cancel_url=record["checkoutCancelUrl"],
                                 metadata={"customerUserId": str(order.get("customerUserId") or "guest")})
        try:
            session = await StripeProvider().create_session(context)
        except PaymentProviderError as exc:
            raise HTTPException(502, "Stripe checkout could not be opened. Retry to safely recover the same attempt.") from exc
        validate_session(session, order, record)
        checkout = urlparse(str(session.get("url") or ""))
        if checkout.scheme != "https" or checkout.hostname != "checkout.stripe.com":
            raise HTTPException(502, "Stripe did not return a valid hosted checkout URL.")
        await db.payment_records.update_one({"_id": record["_id"]}, {"$set": {"providerSessionId": session["id"], "providerSessionUrl": session["url"], "referenceNumber": session["id"], "updatedAt": now}})
        preference = {"method": "stripe_test", "methodLabel": "Stripe (Test)", "requiresOwnerApproval": False, "selectedAt": now}
        await db.transactions.update_one({"_id": order["_id"]}, {"$set": {"paymentPreference": preference}})
        order["paymentPreference"] = preference
        await p._sync_transaction_payment_status(order["tenantId"], order, None, "Stripe test checkout started.")
        return {"checkoutUrl": session["url"], "sessionId": session["id"], "paymentRecordId": str(record["_id"]), "mode": "test"}


async def apply_session(session, order, record, event_type=""):
    """Caller holds the order lease. Validate before every update, including retries."""
    validate_session(session, order, record)
    p = payments()
    db = get_database()
    now = datetime.now(UTC)
    paid = session.get("payment_status") == "paid" and session.get("status") == "complete"
    next_status = record["status"]
    if record["status"] == "paid":
        # Recompute even on replay: a crash may have occurred after the record write.
        paid = True
    elif paid:
        summary = await p._calculate_payment_summary(order["tenantId"], order)
        if minor_units(record["amount"]) != minor_units(summary["balance"]) or order.get("status") in {"cancelled", "rejected", "refunded"}:
            await db.payment_records.update_one({"_id": record["_id"]}, {"$set": {"needsOwnerReview": True, "lastProviderSyncStatus": "paid_requires_review", "updatedAt": now}})
            raise HTTPException(409, "Stripe received a payment that requires reconciliation; the order was not credited again.")
        if not session.get("payment_intent"):
            raise HTTPException(422, "Stripe payment intent is missing.")
        next_status = "paid"
    elif session.get("status") == "expired":
        next_status = "expired"
    elif event_type == "checkout.session.async_payment_failed" and session.get("status") == "complete":
        next_status = "failed"
    else:
        next_status = "pending_verification"
    update = {"status": next_status, "providerSessionId": session["id"],
              "lastProviderSyncAt": now, "lastProviderSyncStatus": "paid" if paid else session.get("status"), "updatedAt": now}
    if paid:
        update.update({"providerPaymentIntentId": session.get("payment_intent"), "referenceNumber": session.get("payment_intent"),
                       "verification": {"verifiedBy": "stripe_test_api", "verifiedAt": now}})
    await db.payment_records.update_one({"_id": record["_id"]}, {"$set": update})
    updated = await p._sync_transaction_payment_status(order["tenantId"], order, None, "Stripe test payment status checked.")
    if paid and record["status"] != "paid":
        # Notifications are not part of payment verification; a delivery failure must
        # never roll a verified payment back or cause a second credit.
        try:
            await p.create_business_notification(order["tenantId"], "stripe_payment_paid", "Stripe test payment received",
                f"Stripe confirmed a test payment for {order.get('transactionNumber', 'order')}. No real money moved.",
                metadata={"transactionId": str(order["_id"]), "paymentRecordId": str(record["_id"])})
            if order.get("customerUserId"):
                await p.create_customer_notification(order["customerUserId"], order["tenantId"], "payment_paid", "Stripe test payment confirmed",
                    "Your order is Paid (Test).", {"transactionId": str(order["_id"])})
        except Exception:
            p.logger.exception("Stripe test payment notification could not be delivered.")
    return {"payment": p._customer_safe_payment_record(await db.payment_records.find_one({"_id": record["_id"]})),
            "transaction": customer_order_view(updated), "synced": True,
            "providerStatus": "paid" if paid else next_status, "alreadyProcessed": record["status"] == "paid"}


async def sync_order(order, session_id="", record_id=None, event_type=""):
    db = get_database()
    query = {"transactionId": order["_id"], "tenantId": order["tenantId"], "provider": "stripe", "providerMode": "test"}
    if session_id:
        query["providerSessionId"] = session_id
    if record_id:
        query["_id"] = parse_object_id(record_id, "paymentRecordId")
    async with order_lease(order["_id"]) as order:
        record = await db.payment_records.find_one(query, sort=[("createdAt", -1)])
        if not record or not record.get("providerSessionId"):
            raise HTTPException(404, "Stripe payment attempt not found for this order.")
        session = await retrieve_session(record["providerSessionId"])
        return await apply_session(session, order, record, event_type)


async def process_webhook(payload, signature):
    p = payments()
    if not p._verify_stripe_signature(payload, signature):
        raise HTTPException(400, "Invalid Stripe webhook signature.")
    try:
        event = json.loads(payload)
        if not isinstance(event, dict):
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "Invalid Stripe webhook payload.") from exc
    if event.get("livemode") is not False or event.get("account"):
        raise HTTPException(400, "Only platform Stripe test events are accepted.")
    event_type = event.get("type")
    if event_type not in {"checkout.session.completed", "checkout.session.async_payment_succeeded", "checkout.session.async_payment_failed", "checkout.session.expired"}:
        return {"processed": False, "ignored": True}
    event_id = event.get("id")
    session = (event.get("data") or {}).get("object") or {}
    if not isinstance(event_id, str) or not event_id.startswith("evt_") or not session.get("id"):
        raise HTTPException(400, "Invalid Stripe event identity.")
    metadata = session.get("metadata") or {}
    # Ignore unrelated checkouts in the same platform test account.
    if not metadata.get("paymentRecordId") or not metadata.get("transactionId"):
        return {"processed": False, "ignored": True}
    db = get_database()
    now = datetime.now(UTC)
    token = uuid4().hex
    existing = await db.stripe_webhook_events.find_one({"eventId": event_id})
    if existing and existing.get("status") == "processed":
        return {"processed": True, "duplicate": True}
    claim = {"status": "processing", "leaseToken": token, "updatedAt": now, "eventType": event_type,
             "tenantId": parse_object_id(metadata.get("tenantId"), "tenantId"), "transactionId": metadata["transactionId"],
             "paymentRecordId": metadata["paymentRecordId"], "stripeObjectId": session["id"], "providerMode": "test"}
    if existing:
        result = await db.stripe_webhook_events.update_one({"eventId": event_id, "$or": [{"status": "failed"}, {"updatedAt": {"$lt": now - timedelta(seconds=90)}}]}, {"$set": claim})
        if not result.modified_count:
            raise HTTPException(503, "This Stripe event is being processed; retry delivery.")
    else:
        try:
            await db.stripe_webhook_events.insert_one({"eventId": event_id, "createdAt": now, **claim})
        except DuplicateKeyError:
            raise HTTPException(503, "This Stripe event is being processed; retry delivery.") from None
    try:
        order = await db.transactions.find_one({"_id": parse_object_id(metadata.get("transactionId"), "transactionId"), "tenantId": parse_object_id(metadata.get("tenantId"), "tenantId")})
        if not order:
            raise HTTPException(404, "Stripe order not found.")
        # Retrieve under this platform's API key: this verifies account ownership and
        # current state, so old failure/expiry events cannot overwrite a later success.
        result = await sync_order(order, session["id"], metadata["paymentRecordId"], event_type)
        await db.stripe_webhook_events.update_one({"eventId": event_id, "leaseToken": token}, {"$set": {"status": "processed", "processedAt": datetime.now(UTC)}})
        return {"processed": True, "eventType": event_type, "providerStatus": result["providerStatus"]}
    except Exception:
        await db.stripe_webhook_events.update_one({"eventId": event_id, "leaseToken": token}, {"$set": {"status": "failed", "updatedAt": datetime.now(UTC)}})
        raise


async def collect_cod(tenant_id, order_id, user, payload=None):
    from app.services.cod_collection_service import collect_cod_cash
    return await collect_cod_cash(tenant_id, order_id, user, payload)
