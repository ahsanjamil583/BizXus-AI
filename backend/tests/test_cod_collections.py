"""COD persistence and concurrency checks: explicitly opted-in disposable LOCAL Mongo."""
import asyncio
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from bson import ObjectId
from fastapi import FastAPI, HTTPException
from motor.motor_asyncio import AsyncIOMotorClient

from app.api.v1.router import api_router
from app.core import security
from app.core.config import Settings
from app.db import mongodb
from app.services import payment_service
from app.services.cashier_service import normalize_cashier_permissions
from app.services.order_receipt_service import build_order_receipt_html
from tests.preview_fixtures import seed_preview_records


@unittest.skipUnless(os.environ.get("RUN_COD_MONGO_TESTS") == "1", "RUN_COD_MONGO_TESTS=1 enables guarded local COD tests")
class CodCollectionsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.name = "bizxus_preview_test_cod_" + uuid4().hex
        self.mongo = AsyncIOMotorClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=2000)
        self.db = self.mongo[self.name]
        self.patches = [patch.object(mongodb, "database", self.db), patch.object(security, "settings", Settings(_env_file=None,
            multi_instance_mode=False, mongodb_uri="mongodb://127.0.0.1:27017", jwt_secret_key="cod-isolated-local-test-signing-" * 3)),
            patch("app.services.order_message_service.notify_payment_confirmed", AsyncMock())]
        for p in self.patches:
            p.start()
        self.addAsyncCleanup(self.cleanup)
        fixture = await seed_preview_records(self.db)
        self.users, self.tenant, self.other = fixture["users"], fixture["tenant"], fixture["otherTenant"]
        self.tid = self.tenant["_id"]
        await self.db.modules.insert_many([{"code": code, "isActive": True} for code in ("cashier", "payments", "customer_portal")])
        for tenant in (self.tenant, self.other):
            await self.db.tenants.update_one({"_id": tenant["_id"]}, {"$set": {"enabledModuleCodes": tenant["enabledModuleCodes"] + ["cashier"]}})
            await self.db.tenant_modules.insert_one({"tenantId": tenant["_id"], "moduleCode": "cashier", "status": "enabled"})
        now = datetime.now(timezone.utc)
        self.cashier_id = ObjectId()
        await self.db.cashiers.insert_one({"_id": self.cashier_id, "userId": self.users["cashier"]["_id"], "tenantId": self.tid,
            "fullName": "Test Cashier", "email": self.users["cashier"]["email"], "phone": self.users["cashier"]["phone"], "isActive": True, "permissions": {"canCollectCod": True}, "createdAt": now, "updatedAt": now})
        await self.db.customer_profiles.insert_one({"userId": str(self.users["customer"]["_id"]), "phone": "", "defaultAddress": {}, "savedAddresses": [], "preferences": {}, "createdAt": now, "updatedAt": now})
        self.order = await self.make_order()
        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.base = "/api/v1/cashier/cod-collections"

    async def cleanup(self):
        if hasattr(self, "http"):
            await self.http.aclose()
        for p in reversed(self.patches):
            p.stop()
        assert self.name.startswith("bizxus_preview_test_cod_") and self.name != "bizxus_ai"
        await self.mongo.drop_database(self.name)
        self.mongo.close()

    def headers(self, role="cashier"):
        return {"Authorization": "Bearer " + security.create_access_token(self.users[role])}

    async def make_order(self, **changes):
        now = datetime.now(timezone.utc)
        order = {"_id": ObjectId(), "tenantId": self.tid, "transactionNumber": "COD-" + uuid4().hex[:8],
            "customerUserId": self.users["customer"]["_id"], "customerSnapshot": {"name": "Buyer", "phone": "private-phone", "address": {"line1": "private-address"}},
            "source": "website", "transactionType": "order", "status": "delivered", "paymentStatus": "unpaid",
            "paymentPreference": {"method": "cod"}, "pricing": {"total": 1000, "subtotal": 1000, "currency": "PKR"},
            "paymentSummary": {"total": 1000, "paid": 0, "balance": 1000}, "items": [], "notes": "owner-private-note",
            "createdAt": now, "updatedAt": now, **changes}
        await self.db.transactions.insert_one(order)
        await self.db.payment_records.insert_one({"tenantId": order["tenantId"], "transactionId": order["_id"], "recordType": "payment", "method": "cod", "status": "cod", "amount": 1000, "createdAt": now})
        return order

    async def receive(self, order=None, amount=1000, key=None, role="cashier", **extra):
        order = order or self.order
        body = {"idempotencyKey": key or uuid4().hex, "amount": amount, **extra}
        url = f"{self.base}/{order['_id']}/receive" if role == "cashier" else f"/api/v1/tenants/{order['tenantId']}/payments/transactions/{order['_id']}/collect-cod"
        return await self.http.post(url, headers=self.headers(role), json=body)

    async def test_permission_defaults_off_and_owner_can_explicitly_enable(self):
        self.assertFalse(normalize_cashier_permissions({})["canCollectCod"])
        await self.db.cashiers.update_one({"_id": self.cashier_id}, {"$unset": {"permissions.canCollectCod": ""}})
        self.assertEqual((await self.http.get(self.base, headers=self.headers())).status_code, 403)
        self.assertEqual((await self.receive()).status_code, 403)
        result = await self.http.put(f"/api/v1/tenants/{self.tid}/cashiers/{self.cashier_id}", headers=self.headers("owner"), json={"permissions": {"canCollectCod": True}})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["data"]["permissions"]["canCollectCod"])
        self.assertEqual((await self.http.get(self.base, headers=self.headers())).status_code, 200)
        await self.db.cashiers.update_one({"_id": self.cashier_id}, {"$set": {"permissions.canCollectCod": False}})
        self.assertEqual((await self.receive()).status_code, 403)

    async def test_list_is_tenant_scoped_source_scoped_and_minimal(self):
        portal = await self.make_order(source="customer_portal")
        await self.make_order(tenantId=self.other["_id"])
        await self.make_order(source="cashier")
        await self.make_order(paymentPreference={"method": "stripe_test"})
        await self.make_order(status="cancelled")
        result = await self.http.get(self.base, headers=self.headers())
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual({row["id"] for row in result.json()["data"]}, {str(self.order["_id"]), str(portal["_id"])})
        for secret in ("private-phone", "private-address", "owner-private-note", "customerUserId", "tenantId", "paymentOperation"):
            self.assertNotIn(secret, result.text)
        result = await self.http.get(self.base, headers=self.headers(), params={"search": portal["transactionNumber"], "limit": 1})
        self.assertEqual(result.json()["meta"]["total"], 1)
        self.assertEqual(result.json()["data"][0]["id"], str(portal["_id"]))

    async def test_authentication_and_owner_endpoint_remain_separate(self):
        self.assertEqual((await self.http.get(self.base)).status_code, 401)
        for role in ("owner", "customer", "admin"):
            self.assertEqual((await self.http.get(self.base, headers=self.headers(role))).status_code, 403)
        foreign = await self.make_order(tenantId=self.other["_id"])
        self.assertEqual((await self.receive(foreign)).status_code, 404)
        self.assertEqual((await self.http.post(f"/api/v1/tenants/{self.tid}/payments/transactions/{self.order['_id']}/collect-cod", headers=self.headers())).status_code, 403)

    async def test_full_receipt_ledger_audit_status_and_customer_privacy(self):
        result = await self.receive(riderReference="Rider descriptive ref", note="Private handover note")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["data"]["order"]["paymentStatus"], "paid")
        self.assertEqual(result.json()["data"]["order"]["paymentSummary"]["balance"], 0)
        records = await self.db.payment_records.find({"status": "paid"}).to_list(length=None)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["createdBy"], self.users["cashier"]["_id"])
        self.assertEqual(records[0]["codCollection"]["cashierId"], self.cashier_id)
        self.assertEqual(await self.db.audit_logs.count_documents({"action": "cod_cash_received"}), 1)
        saved = await self.db.transactions.find_one({"_id": self.order["_id"]})
        self.assertEqual(saved["status"], "delivered")
        self.assertEqual(saved["paymentSummary"]["cashReceived"], 1000)
        safe = payment_service._customer_safe_payment_record(records[0])
        self.assertNotIn("codCollection", safe)
        self.assertNotIn("notes", safe)
        detail = await self.http.get(f"/api/v1/customer/orders/{self.order['_id']}", headers=self.headers("customer"))
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["data"]["paymentSummary"]["balance"], 0)
        self.assertEqual(detail.json()["data"]["paymentStatus"], "paid")
        self.assertNotIn("Private handover note", detail.text)
        self.assertNotIn("Rider descriptive ref", detail.text)
        receipt = build_order_receipt_html(self.tenant, saved)
        self.assertIn("Cash received by the store.", receipt)
        self.assertNotIn("Private handover note", receipt)

    async def test_partial_then_owner_remaining_and_dashboard_balances(self):
        first = await self.receive(amount="400.00")
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["data"]["order"]["paymentStatus"], "partially_paid")
        self.assertEqual(first.json()["data"]["order"]["paymentSummary"]["balance"], 600)
        overview = await self.http.get(f"/api/v1/tenants/{self.tid}/payments/overview", headers=self.headers("owner"))
        self.assertEqual(overview.status_code, 200, overview.text)
        self.assertEqual(overview.json()["data"]["summary"]["cod"], 600)
        second = await self.receive(amount=None, role="owner")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["data"]["payment"]["amount"], 600)
        self.assertEqual(second.json()["data"]["transaction"]["paymentStatus"], "paid")

    async def test_amount_validation_and_missing_amount_never_credit_money(self):
        for amount in (0, -1, "NaN", "Infinity", "abc", "0.001", True, 1000.01, None):
            with self.subTest(amount=amount):
                self.assertEqual((await self.receive(amount=amount)).status_code, 422)
        self.assertEqual(await self.db.payment_records.count_documents({"status": "paid"}), 0)

    async def test_delivery_cancelled_noncod_and_counter_sales_rejected(self):
        for changes in ({"status": "pending"}, {"status": "out_for_delivery"}, {"status": "cancelled"}, {"paymentPreference": {"method": "stripe_test"}}, {"source": "cashier"}):
            result = await self.receive(await self.make_order(**changes))
            self.assertIn(result.status_code, (404, 422), result.text)

    async def test_unresolved_stripe_and_refunded_orders_are_blocked(self):
        await self.db.payment_records.insert_one({"tenantId": self.tid, "transactionId": self.order["_id"], "recordType": "payment", "method": "stripe_test", "status": "pending", "amount": 1000})
        self.assertEqual((await self.receive()).status_code, 409)
        await self.db.payment_records.update_many({"method": "stripe_test"}, {"$set": {"status": "failed"}})
        await self.db.payment_records.insert_one({"tenantId": self.tid, "transactionId": self.order["_id"], "recordType": "refund", "amount": 100})
        self.assertEqual((await self.receive()).status_code, 409)

    async def test_replay_is_one_record_and_changed_details_conflict(self):
        key = uuid4().hex
        self.assertEqual((await self.receive(amount=400, key=key)).status_code, 200)
        replay = await self.receive(amount="400.00", key=key)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertTrue(replay.json()["data"]["alreadyProcessed"])
        for changes in ({"amount": 401}, {"note": "different"}, {"riderReference": "different"}, {"role": "owner"}):
            payload = {"amount": 400, "key": key, **changes}
            self.assertEqual((await self.receive(**payload)).status_code, 409)
        self.assertEqual((await self.receive(await self.make_order(), amount=400, key=key)).status_code, 409)
        self.assertEqual(await self.db.payment_records.count_documents({"status": "paid"}), 1)
        self.assertEqual(await self.db.audit_logs.count_documents({"action": "cod_cash_received"}), 1)

    async def test_no_idempotency_or_protected_request_fields_are_rejected(self):
        url = f"{self.base}/{self.order['_id']}/receive"
        for body in ({"amount": 100}, {"idempotencyKey": uuid4().hex, "amount": 100, "tenantId": str(self.other["_id"])},
                     {"idempotencyKey": uuid4().hex, "amount": 100, "paymentStatus": "paid"}):
            result = await self.http.post(url, headers=self.headers(), json=body)
            self.assertEqual(result.status_code, 422, result.text)
    async def test_settled_new_submission_rejected_legacy_owner_retry_preserved(self):
        url = f"/api/v1/tenants/{self.tid}/payments/transactions/{self.order['_id']}/collect-cod"
        first = await self.http.post(url, headers=self.headers("owner"))
        self.assertEqual(first.status_code, 200, first.text)
        again = await self.http.post(url, headers=self.headers("owner"))
        self.assertEqual(again.status_code, 200, again.text)
        self.assertTrue(again.json()["data"]["alreadyProcessed"])
        self.assertEqual((await self.receive()).status_code, 409)

    async def test_retry_recovers_ledger_insert_before_summary_failure(self):
        key = uuid4().hex
        with patch("app.services.payment_service._sync_transaction_payment_status", AsyncMock(side_effect=HTTPException(503, "Injected interruption"))):
            self.assertEqual((await self.receive(amount=400, key=key)).status_code, 503)
        result = await self.receive(amount=400, key=key)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["data"]["alreadyProcessed"])
        self.assertEqual(result.json()["data"]["order"]["paymentSummary"]["balance"], 600)
        self.assertEqual(await self.db.payment_records.count_documents({"status": "paid"}), 1)

    async def test_concurrent_same_submission_and_owner_cashier_race(self):
        key = uuid4().hex
        results = await asyncio.gather(self.receive(amount=600, key=key), self.receive(amount=600, key=key))
        self.assertTrue(any(r.status_code == 200 for r in results), [r.text for r in results])
        self.assertTrue(all(r.status_code in (200, 503) for r in results))
        self.assertEqual((await self.receive(amount=600, key=key)).status_code, 200)
        self.assertEqual(await self.db.payment_records.count_documents({"status": "paid"}), 1)
        other = await self.make_order()
        owner_key, cashier_key = uuid4().hex, uuid4().hex
        results = await asyncio.gather(self.receive(other, amount=800, role="owner", key=owner_key), self.receive(other, amount=800, key=cashier_key))
        self.assertEqual(sum(r.status_code == 200 for r in results), 1)
        self.assertTrue(all(r.status_code in (200, 422, 503) for r in results))
        saved = await self.db.transactions.find_one({"_id": other["_id"]})
        self.assertEqual(saved["paymentSummary"]["paid"], 800)
        self.assertEqual(saved["paymentSummary"]["balance"], 200)

    async def test_filters_use_ledger_even_when_order_snapshot_is_stale(self):
        await self.receive()
        await self.db.transactions.update_one({"_id": self.order["_id"]}, {"$set": {"paymentStatus": "unpaid", "paymentSummary.balance": 1000}})
        pending = await self.http.get(self.base, headers=self.headers())
        self.assertEqual(pending.json()["meta"]["total"], 0)
        collected = await self.http.get(self.base, headers=self.headers(), params={"state": "collected"})
        self.assertEqual(collected.json()["meta"]["total"], 1)
        self.assertEqual(collected.json()["data"][0]["paymentStatus"], "paid")

    async def test_uncollected_cod_receipt_does_not_say_paid(self):
        receipt = build_order_receipt_html(self.tenant, {**self.order, "paymentStatus": "cod"})
        self.assertIn("COD collection pending.", receipt)
        self.assertNotIn('class="pill paid"', receipt)
