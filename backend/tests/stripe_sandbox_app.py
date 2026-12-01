"""Opt-in LOCAL disposable data with the REAL Stripe test API (no mocks).

For manual hosted-checkout verification only. Never deploy this fixture application.
The imported preview lifespan refuses Atlas and drops this test database on shutdown.
"""
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from app.core.config import settings
from app.db.mongodb import get_database
from app.services.payment_service import _default_settings
from tests.preview_browser_app import app
from tests.preview_browser_app import lifespan as preview_lifespan

if os.environ.get("BIZXUS_STRIPE_SANDBOX_TEST") != "1" or not settings.stripe_test_ready:
    raise RuntimeError("Manual sandbox checks require explicit opt-in and Stripe test credentials.")


@asynccontextmanager
async def lifespan(application):
    async with preview_lifespan(application):
        db = get_database()
        await db.tenants.update_many({}, {"$set": {"status": "active", "websiteStatus": "published"}})
        async for tenant in db.tenants.find({}):
            await db.payment_settings.insert_one({**_default_settings(tenant["_id"]), "stripeEnabled": True})
        customer = await db.users.find_one({"email": "preview-customer@example.com"})
        now = datetime.now(UTC)
        await db.customer_profiles.update_one(
            {"userId": str(customer["_id"])},
            {"$set": {"phone": "+923001234567", "updatedAt": now},
             "$setOnInsert": {"createdAt": now}},
            upsert=True,
        )
        # Keep demonstration orders from sending real email/WhatsApp notifications.
        with patch("app.services.order_message_service.notify_order_placed", new=AsyncMock()), patch("app.services.order_message_service.notify_payment_confirmed", new=AsyncMock()):
            yield


app.router.lifespan_context = lifespan
