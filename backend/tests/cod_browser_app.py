"""Real local COD browser fixture. Inherits strict local-database lifecycle guards."""
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from bson import ObjectId

from app.db.mongodb import get_database
from tests.preview_browser_app import app
from tests.preview_browser_app import lifespan as preview_lifespan

if os.environ.get("BIZXUS_COD_BROWSER_TEST") != "1":
    raise RuntimeError("COD browser fixture requires explicit opt-in.")


@asynccontextmanager
async def lifespan(application):
    async with preview_lifespan(application):
        db = get_database()
        tenant = await db.tenants.find_one({"slug": "preview-shop"})
        await db.tenants.update_one({"_id": tenant["_id"]}, {"$set": {"status": "active", "websiteStatus": "published"}, "$addToSet": {"enabledModuleCodes": "cashier"}})
        await db.tenant_modules.insert_one({"tenantId": tenant["_id"], "moduleCode": "cashier", "status": "enabled"})
        cashier = await db.users.find_one({"email": "preview-cashier@example.com"})
        now = datetime.now(UTC)
        denied = {**cashier, "_id": ObjectId(), "email": "preview-denied@example.com", "phone": "+923009999111", "fullName": "Denied Cashier"}
        await db.users.insert_one(denied)
        for account, allowed in ((cashier, True), (denied, False)):
            await db.cashiers.insert_one({"userId": account["_id"], "tenantId": tenant["_id"], "fullName": account["fullName"],
                "email": account["email"], "phone": account["phone"], "isActive": True,
                "permissions": {"canCollectCod": allowed}, "createdAt": now, "updatedAt": now})
        customer = await db.users.find_one({"email": "preview-customer@example.com"})
        await db.customer_profiles.update_one(
            {"userId": str(customer["_id"])},
            {"$set": {"defaultAddress": {}, "savedAddresses": [], "preferences": {}, "updatedAt": now},
             "$setOnInsert": {"phone": customer.get("phone", ""), "createdAt": now}},
            upsert=True,
        )
        for suffix, status in (("PARTIAL", "delivered"), ("OWNER", "completed"), ("RETRY", "delivered"), ("WAITING", "pending")):
            order = {"_id": ObjectId(), "tenantId": tenant["_id"], "customerUserId": customer["_id"], "transactionNumber": f"COD-UI-{suffix}",
                "transactionType": "order", "status": status, "source": "customer_portal" if suffix == "PARTIAL" else "website",
                "pricing": {"total": 1000, "subtotal": 1000, "currency": "PKR"}, "paymentStatus": "unpaid",
                "paymentSummary": {"balance": 1000, "paid": 0, "total": 1000}, "paymentPreference": {"method": "cod"},
                "customerSnapshot": {"name": "Synthetic COD Buyer"}, "items": [], "createdAt": now, "updatedAt": now}
            await db.transactions.insert_one(order)
            await db.payment_records.insert_one({"tenantId": tenant["_id"], "transactionId": order["_id"], "transactionNumber": order["transactionNumber"],
                "recordType": "payment", "method": "cod", "status": "cod", "amount": 1000, "currency": "PKR", "createdAt": now, "updatedAt": now})
        with patch("app.services.order_message_service.notify_payment_confirmed", AsyncMock()):
            yield


app.router.lifespan_context = lifespan
