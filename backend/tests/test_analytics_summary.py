import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from app.db import mongodb
from app.services.analytics_service import get_analytics_summary
from tests.local_mongo import local_test_mongo_uri


@unittest.skipUnless(os.getenv("RUN_MONGO_TESTS") == "1", "Requires disposable local MongoDB")
class AnalyticsSummaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_sales_use_local_days_and_keep_stock_and_activity_tenant_scoped(self):
        client = AsyncIOMotorClient(local_test_mongo_uri(), serverSelectionTimeoutMS=3000)
        name = "bizxus_analytics_test_" + uuid4().hex
        self.addCleanup(client.close)
        self.addAsyncCleanup(client.drop_database, name)
        db = client[name]
        self.enterContext(patch.object(mongodb, "database", db))
        owner, tenant, foreign, item = (ObjectId() for _ in range(4))
        zone = ZoneInfo("Asia/Karachi")
        start = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
        before = start - timedelta(minutes=5)
        after = start + timedelta(minutes=5)
        await db.tenants.insert_one({"_id": tenant, "ownerUserId": owner, "name": "Analytics fixture",
                                     "settings": {"timezone": zone.key, "currency": "PKR"}})
        await db.modules.insert_one({"code": "analytics", "isActive": True})
        await db.tenant_modules.insert_one({"tenantId": tenant, "moduleCode": "analytics", "status": "enabled"})
        await db.items.insert_one({"_id": item, "tenantId": tenant, "name": "Tracked product", "status": "active",
            "isStockTracked": True, "itemType": "product", "variants": [
                {"name": "Small", "stockQuantity": 10, "reservedQuantity": 9, "lowStockThreshold": 2},
                {"name": "Inactive", "stockQuantity": 0, "lowStockThreshold": 5, "isActive": False},
            ]})
        user = {"_id": owner}
        empty = await get_analytics_summary(str(tenant), user)
        self.assertEqual((empty["summary"]["totalItems"], empty["summary"]["totalOrders"], empty["revenue"]["grossRevenue"]), (1, 0, 0))

        def order(when, total, status="completed", currency="PKR", **extra):
            return {"tenantId": tenant, "createdAt": when, "status": status, "transactionType": "order",
                    "pricing": {"total": total, "currency": currency}, **extra}

        lines = [{"itemId": item, "name": "Tracked product", "quantity": 1, "subtotal": 50},
                 {"itemId": item, "name": "Tracked product", "quantity": 2, "subtotal": 150}]
        await db.transactions.insert_many([
            order(before, 200, items=lines),
            order(after, 100, source="imported", items=[{"name": "Custom item", "sku": "SKU", "quantity": 1.5, "subtotal": 100}]),
            order(after, 800, status="cancelled"),
            order(after, 40, currency="USD"),
            {**order(after, 1000), "tenantId": foreign},
            {"tenantId": tenant, "createdAt": after, "transactionType": "booking_request", "status": "completed"},
            *[{"tenantId": tenant, "createdAt": after, "transactionType": "inquiry", "status": "open"} for _ in range(7)],
        ])
        result = await get_analytics_summary(str(tenant), user)
        self.assertEqual((result["summary"]["totalTransactions"], result["summary"]["totalOrders"], result["summary"]["todayOrders"]), (12, 4, 3))
        self.assertEqual(result["revenue"], {"grossRevenue": 300.0, "averageOrderValue": 150.0})
        self.assertEqual(result["otherCurrencyOrders"], 1)
        self.assertEqual([(day["orders"], day["revenue"]) for day in result["trends"][-2:]], [(1, 200.0), (3, 100.0)])
        self.assertEqual(result["conversion"]["bookingConfirmationRate"], 100.0)
        self.assertEqual([(row["name"], row["quantity"], row["orders"]) for row in result["topItems"]],
                         [("Tracked product", 3.0, 1), ("Custom item", 1.5, 1)])
        self.assertEqual(result["lowStockItems"][0]["variantName"], "Small")
        self.assertEqual(result["lowStockItems"][0]["stock"]["availableQuantity"], 1)
        self.assertEqual(len(result["recentTransactions"]), 10)
        self.assertTrue(result["recentTransactions"][0]["createdAt"].endswith("+00:00"))
