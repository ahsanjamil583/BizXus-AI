"""Isolated UI fixture: simulated Stripe API, never an official sandbox test."""
import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from bson import ObjectId
from fastapi import HTTPException

from app.core.config import settings
from app.db.mongodb import get_database
from app.integrations.payments.providers import StripeProvider
from app.services import payment_service, stripe_checkout_service
from tests.preview_browser_app import app
from tests.preview_browser_app import lifespan as preview_lifespan

if os.environ.get("BIZXUS_STRIPE_BROWSER_TEST") != "1":
    raise RuntimeError("Stripe UI fixture requires explicit opt-in, plus the local preview-server guards.")

sessions = {}


async def create_session(provider, context):
    session_id = "cs_test_" + uuid4().hex
    session = {"id": session_id, "livemode": False, "mode": "payment", "status": "open", "payment_status": "unpaid",
               "amount_total": stripe_checkout_service.minor_units(context.amount, context.currency), "currency": context.currency.lower(),
               "client_reference_id": context.order_id, "url": "https://checkout.stripe.com/c/pay/" + session_id,
               "metadata": {"tenantId": context.tenant_id, "transactionId": context.order_id, "paymentRecordId": context.reference,
                            "customerUserId": context.metadata.get("customerUserId", "guest")}}
    sessions[session_id] = session
    return session


async def retrieve(session_id):
    if session_id not in sessions:
        raise HTTPException(404, "Mock Stripe session not found.")
    return sessions[session_id]


@asynccontextmanager
async def lifespan(application):
    async with preview_lifespan(application):
        db = get_database()
        await db.tenants.update_many({}, {"$set": {"status": "active", "websiteStatus": "published"}})
        async for tenant in db.tenants.find({}):
            await db.payment_settings.update_one(
                {"tenantId": tenant["_id"]},
                {"$set": {**payment_service._default_settings(tenant["_id"]), "stripeEnabled": True}},
                upsert=True,
            )
        customer = await db.users.find_one({"email": "preview-customer@example.com"})
        now = datetime.now(UTC)
        await db.customer_profiles.update_one(
            {"userId": str(customer["_id"])},
            {"$set": {"fullName": "Test Customer", "phone": "+923001234567", "updatedAt": now},
             "$setOnInsert": {"createdAt": now}},
            upsert=True,
        )
        tenant = await db.tenants.find_one({"slug": "preview-shop"})
        now = datetime.now(UTC)
        for number, method, fulfillment in [("UI-COD-DUE", "cod", "pending"), ("UI-COD-COMPLETED", "cod", "completed"), ("UI-LEGACY-BANK", "manual_bank", "pending")]:
            order = {"_id": ObjectId(), "tenantId": tenant["_id"], "customerUserId": customer["_id"], "transactionNumber": number,
                     "transactionType": "order", "status": fulfillment, "paymentStatus": "unpaid", "source": "customer_portal",
                     "pricing": {"total": 250, "currency": "PKR"}, "paymentSummary": {"balance": 250, "paid": 0},
                     "paymentPreference": {"method": method, "methodLabel": "Cash on Delivery" if method == "cod" else "Manual bank transfer"},
                     "customerSnapshot": {"name": "Synthetic payment UI customer"}, "items": [], "createdAt": now, "updatedAt": now}
            await db.transactions.insert_one(order)
            if method == "manual_bank":
                await db.payment_records.insert_one({"tenantId": tenant["_id"], "transactionId": order["_id"], "transactionNumber": number,
                    "recordType": "payment", "method": method, "methodLabel": "Manual bank transfer", "status": "pending_verification",
                    "amount": 250, "currency": "PKR", "createdAt": now, "updatedAt": now})
        with patch.object(StripeProvider, "create_session", create_session), patch.object(stripe_checkout_service, "retrieve_session", retrieve):
            yield


app.router.lifespan_context = lifespan


@app.post("/__test__/stripe/{session_id}/{outcome}")
async def result(session_id: str, outcome: str):
    session = await retrieve(session_id)
    if outcome == "paid":
        session.update(status="complete", payment_status="paid", payment_intent="pi_test_" + uuid4().hex)
        kind = "checkout.session.completed"
    elif outcome == "expired":
        session["status"] = "expired"
        kind = "checkout.session.expired"
    else:
        raise HTTPException(422, "Unsupported mock outcome")
    event = {"id": "evt_" + uuid4().hex, "type": kind, "livemode": False, "data": {"object": session}}
    payload = json.dumps(event).encode()
    timestamp = str(int(datetime.now(UTC).timestamp()))
    digest = hmac.new(settings.stripe_webhook_secret.encode(), timestamp.encode() + b"." + payload, hashlib.sha256).hexdigest()
    return await stripe_checkout_service.process_webhook(payload, f"t={timestamp},v1={digest}")
