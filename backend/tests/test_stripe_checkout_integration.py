"""Real local Mongo/HTTP integration; Stripe network calls are explicitly mocked."""
import asyncio
import hashlib
import hmac
import json
import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
from bson import ObjectId
from fastapi import FastAPI, HTTPException
from motor.motor_asyncio import AsyncIOMotorClient

from app.api.v1.router import api_router
from app.core import security
from app.core.config import Settings, settings
from app.db import mongodb
from app.services import payment_service as payments
from tests.local_mongo import local_test_mongo_uri
from tests.preview_fixtures import seed_preview_records


@skipUnless(os.environ.get("RUN_MONGO_TESTS") == "1", "RUN_MONGO_TESTS=1 requires local disposable MongoDB")
class StripeCheckoutIntegrationTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.name = "bizxus_preview_test_" + uuid4().hex[:16]
        self.mongo = AsyncIOMotorClient(local_test_mongo_uri(), serverSelectionTimeoutMS=3000)
        self.db = self.mongo[self.name]
        self.addAsyncCleanup(self.drop_test_database)
        self.patches = []
        def start(p):
            self.patches.append(p)
            self.addCleanup(p.stop)
            return p.start()
        start(patch.object(mongodb, "database", self.db))
        start(patch.object(security, "settings", Settings(_env_file=None, jwt_secret_key="stripe-test-private-" * 4, multi_instance_mode=False)))
        for key, value in {"stripe_secret_key": "sk_test_isolated", "stripe_webhook_secret": "whsec_isolated", "stripe_currency": "pkr"}.items():
            start(patch.object(settings, key, value))
        self.fixtures = await seed_preview_records(self.db)
        self.users = self.fixtures["users"]
        self.tenant = self.fixtures["tenant"]
        self.other = self.fixtures["otherTenant"]
        for tenant in (self.tenant, self.other):
            await self.db.tenants.update_one({"_id": tenant["_id"]}, {"$set": {"status": "active", "websiteStatus": "published"}})
            await self.db.payment_settings.insert_one({**payments._default_settings(tenant["_id"]), "stripeEnabled": True,
                "jazzCashEnabled": True, "easyPaisaEnabled": True, "bankTransferEnabled": True})
        await self.db.modules.insert_many([{"code": code, "isActive": True} for code in ["payments", "customer_portal", "transactions", "items"]])
        await self.db.stripe_webhook_events.create_index("eventId", unique=True)
        await self.db.customer_profiles.insert_one({"userId": str(self.users["customer"]["_id"]), "phone": "+923001234567", "fullName": "Test Customer"})
        start(patch("app.services.order_message_service.notify_order_placed", new=AsyncMock()))
        start(patch("app.services.order_message_service.notify_payment_confirmed", new=AsyncMock()))
        self.sessions = {}
        self.idempotency = {}
        self.calls = []
        self.fail_creation_once = False
        original_client = httpx.AsyncClient
        self.network = start(patch("httpx.AsyncClient", side_effect=lambda *args, **kwargs: original_client(transport=httpx.MockTransport(self.gateway))))
        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")
        self.http = original_client(transport=httpx.ASGITransport(app=app), base_url="http://testserver")

    async def asyncTearDown(self):
        await self.http.aclose()

    async def drop_test_database(self):
        assert self.name.startswith("bizxus_preview_test_") and self.name != "bizxus_ai"
        await self.mongo.drop_database(self.name)
        self.mongo.close()

    def headers(self, role="customer"):
        return {"Authorization": "Bearer " + security.create_access_token(self.users[role])}

    def gateway(self, request):
        self.calls.append((request.method, str(request.url)))
        if request.method == "GET":
            session = self.sessions.get(request.url.path.split("/")[-1])
            return httpx.Response(200 if session else 404, json=session or {})
        if request.url.path.endswith("/expire"):
            session = self.sessions.get(request.url.path.split("/")[-2])
            if not session or session["status"] != "open":
                return httpx.Response(400, json={})
            session["status"] = "expired"
            return httpx.Response(200, json=session)
        self.assertEqual(str(request.url), "https://api.stripe.com/v1/checkout/sessions")
        data = {key: value[0] for key, value in parse_qs(request.content.decode()).items()}
        key = request.headers["Idempotency-Key"]
        if key not in self.idempotency:
            session_id = "cs_test_" + uuid4().hex
            session = {"id": session_id, "livemode": False, "mode": "payment", "status": "open", "payment_status": "unpaid",
                "amount_total": int(data["line_items[0][price_data][unit_amount]"]), "currency": data["line_items[0][price_data][currency]"],
                "client_reference_id": data["client_reference_id"], "metadata": {name[9:-1]: value for name, value in data.items() if name.startswith("metadata[")},
                "url": "https://checkout.stripe.com/c/pay/" + session_id}
            self.sessions[session_id] = session
            self.idempotency[key] = session_id
        if self.fail_creation_once:
            self.fail_creation_once = False
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        return httpx.Response(200, json=self.sessions[self.idempotency[key]])

    async def order(self, method="stripe_test", tenant=None):
        tenant = tenant or self.tenant
        now = datetime.now(UTC)
        order = {"_id": ObjectId(), "tenantId": tenant["_id"], "customerUserId": self.users["customer"]["_id"],
            "transactionNumber": "TEST-" + uuid4().hex[:8], "transactionType": "order", "source": "customer_portal", "status": "pending",
            "items": [{"name": "Test Widget", "price": 125, "quantity": 2, "currency": "PKR"}],
            "pricing": {"total": 250, "currency": "PKR"}, "customerSnapshot": {"name": "Test Customer", "email": "customer@example.com"},
            "paymentPreference": {"method": method, "methodLabel": "Stripe (Test)" if method == "stripe_test" else "Cash on Delivery"},
            "paymentStatus": "unpaid", "createdAt": now, "updatedAt": now}
        await self.db.transactions.insert_one(order)
        return order

    async def checkout(self, order, body=None):
        response = await self.http.post(f"/api/v1/customer/transactions/{order['_id']}/stripe-checkout", json=body or {}, headers=self.headers())
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["data"]

    def paid(self, session_id):
        self.sessions[session_id].update({"status": "complete", "payment_status": "paid", "payment_intent": "pi_test_" + uuid4().hex})

    async def event(self, session_id, kind="checkout.session.completed", event_id=None, **extra):
        event = {"id": event_id or "evt_" + uuid4().hex, "type": kind, "livemode": False,
                 "data": {"object": deepcopy(self.sessions[session_id])}, **extra}
        payload = json.dumps(event).encode()
        timestamp = str(int(datetime.now(UTC).timestamp()))
        signature = hmac.new(b"whsec_isolated", timestamp.encode() + b"." + payload, hashlib.sha256).hexdigest()
        return await self.http.post("/api/v1/payments/stripe/webhook", content=payload, headers={"Stripe-Signature": f"t={timestamp},v1={signature}"})

    async def sync(self, order, session_id="", role="customer"):
        return await self.http.post(f"/api/v1/customer/transactions/{order['_id']}/stripe-checkout/sync", json={"sessionId": session_id}, headers=self.headers(role))

    async def test_marketplace_to_product_checkout_and_verified_stripe_payment(self):
        """All customer AI phases together with disposable Mongo and a fake Stripe gateway."""
        base = "/api/v1/customer"
        path = base + "/businesses/preview-shop/chat"
        item = self.fixtures["items"][0]
        initial = await self.http.get(base + "/chat", headers=self.headers())
        self.assertEqual(initial.status_code, 200, initial.text)
        market = initial.json()["data"]["context"]
        with patch("app.services.marketplace_ai_service.generate_openai_response", new=AsyncMock(return_value=None)), patch("app.services.marketplace_ai_service.generate_groq_response", new=AsyncMock(return_value=None)):
            found = await self.http.post(base + "/chat/messages", headers=self.headers(), json={
                "messageText": "Find Preview Widget under PKR 150", "conversationId": market["conversationId"],
                "contextRevision": market["revision"],
            })
        self.assertEqual(found.status_code, 200, found.text)
        result = found.json()["data"]
        self.assertIn(str(item["_id"]), [p["id"] for p in result["messages"][-1]["marketplaceResults"]["products"]])
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        focus = await self.http.put(base + "/chat/context", headers=self.headers(), json={
            "mode": "product", "businessSlug": "preview-shop", "itemId": str(item["_id"]),
            "fromConversationId": market["conversationId"], "fromRevision": result["context"]["revision"],
        })
        self.assertEqual(focus.status_code, 200, focus.text)
        context = focus.json()["data"]["context"]
        self.assertEqual(context["focusedProduct"]["id"], str(item["_id"]))
        added = await self.http.post(path + "/cart/items", headers=self.headers(), json={
            "conversationId": context["conversationId"], "contextRevision": context["revision"],
            "itemId": str(item["_id"]), "quantity": 2, "expectedUnitPrice": 125,
        })
        self.assertEqual(added.status_code, 200, added.text)
        context = added.json()["data"]["context"]
        scope = {"conversationId": context["conversationId"], "contextRevision": context["revision"]}
        unsupported = await self.http.post(path + "/checkout/review", headers=self.headers(), json={
            **scope, "fulfillment": {"type": "delivery", "address": {"line1": "Street 1", "city": "Lahore"}}, "paymentMethod": "stripe_test",
        })
        self.assertEqual(unsupported.status_code, 422, unsupported.text)
        review = await self.http.post(path + "/checkout/review", headers=self.headers(), json={
            **scope, "fulfillment": {"type": "none"}, "paymentMethod": "stripe_test",
        })
        self.assertEqual(review.status_code, 200, review.text)
        review_data = review.json()["data"]
        self.assertEqual(review_data["pricing"]["total"], 250)
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        body = {**scope, "reviewId": review_data["reviewId"]}
        placed = await self.http.post(path + "/checkout/confirm", headers=self.headers(), json=body)
        self.assertEqual(placed.status_code, 200, placed.text)
        order = await self.db.transactions.find_one({"_id": ObjectId(placed.json()["data"]["id"])})
        self.assertEqual(order["paymentStatus"], "unpaid")
        self.assertEqual(order["inventoryStatus"], "reserved")
        replay = await self.http.post(path + "/checkout/confirm", headers=self.headers(), json=body)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["data"]["id"], str(order["_id"]))
        self.assertEqual(await self.db.transactions.count_documents({}), 1)
        self.assertEqual(await self.db.carts.count_documents({"status": "active"}), 0)
        checkout = await self.checkout(order)
        self.paid(checkout["sessionId"])
        event = await self.event(checkout["sessionId"])
        self.assertEqual(event.status_code, 200, event.text)
        saved = await self.db.transactions.find_one({"_id": order["_id"]})
        self.assertEqual(saved["paymentStatus"], "paid")
        self.assertEqual(saved["inventoryStatus"], "reserved")
        stock = await self.db.items.find_one({"_id": item["_id"]})
        self.assertEqual(stock["stock"]["reservedQuantity"], item["stock"]["reservedQuantity"] + 2)

    async def test_webhook_settles_without_browser_and_receipt_and_tracking_work(self):
        order = await self.order()
        checkout = await self.checkout(order)
        self.paid(checkout["sessionId"])
        result = await self.event(checkout["sessionId"])
        self.assertEqual(result.status_code, 200, result.text)
        updated = await self.db.transactions.find_one({"_id": order["_id"]})
        self.assertEqual(updated["paymentStatus"], "paid")
        self.assertEqual(updated["status"], "pending")
        self.assertEqual(updated["paymentSummary"]["paid"], 250)
        tracking = await self.http.get(f"/api/v1/customer/transactions/{order['_id']}", headers=self.headers())
        self.assertEqual(tracking.status_code, 200, tracking.text)
        record = await self.db.payment_records.find_one({"transactionId": order["_id"]})
        receipt = await self.http.get(f"/api/v1/customer/transactions/{order['_id']}/payments/{record['_id']}/receipt", headers=self.headers())
        self.assertEqual(receipt.status_code, 200, receipt.text)
        self.assertIn("Stripe (Test)", receipt.text)

    async def test_duplicate_and_out_of_order_events_cannot_duplicate_or_downgrade(self):
        order = await self.order()
        checkout = await self.checkout(order)
        self.paid(checkout["sessionId"])
        for kind, event_id in [("checkout.session.completed", "evt_same"), ("checkout.session.completed", "evt_same"),
                               ("checkout.session.expired", "evt_old_expiry"), ("checkout.session.async_payment_failed", "evt_old_failure")]:
            response = await self.event(checkout["sessionId"], kind, event_id)
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(await self.db.payment_records.count_documents({"status": "paid"}), 1)
        self.assertEqual((await self.db.transactions.find_one({"_id": order["_id"]}))["paymentSummary"]["paid"], 250)

    async def test_pending_decline_and_cancel_are_never_paid_and_session_reused(self):
        order = await self.order()
        checkout = await self.checkout(order)
        response = await self.event(checkout["sessionId"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotEqual((await self.db.transactions.find_one({"_id": order["_id"]}))["paymentStatus"], "paid")
        self.assertEqual((await self.checkout(order))["sessionId"], checkout["sessionId"])
        # A cancelled redirect or declined card leaves an open, unpaid Stripe session.
        response = await self.sync(order, checkout["sessionId"])
        self.assertEqual(response.json()["data"]["providerStatus"], "pending_verification")

    async def test_expiry_then_retry_and_delayed_webhook(self):
        order = await self.order()
        first = await self.checkout(order)
        self.sessions[first["sessionId"]]["status"] = "expired"
        self.assertEqual((await self.event(first["sessionId"], "checkout.session.expired")).status_code, 200)
        second = await self.checkout(order)
        self.assertNotEqual(first["sessionId"], second["sessionId"])
        self.paid(second["sessionId"])
        self.assertEqual((await self.sync(order)).status_code, 200)
        self.assertEqual((await self.event(second["sessionId"])).status_code, 200)
        self.assertEqual(await self.db.payment_records.count_documents({"status": "paid"}), 1)

    async def test_missing_identity_wrong_amount_currency_customer_and_environment_rejected(self):
        for mutation in (lambda s: s.update(amount_total=24999), lambda s: s.update(currency="usd"),
                         lambda s: s.update(livemode=True), lambda s: s["metadata"].update(tenantId=str(ObjectId())),
                         lambda s: s["metadata"].update(transactionId=str(ObjectId())), lambda s: s["metadata"].update(customerUserId=str(ObjectId())),
                         lambda s: s["metadata"].pop("paymentRecordId")):
            with self.subTest(mutation=mutation):
                order = await self.order()
                checkout = await self.checkout(order)
                self.paid(checkout["sessionId"])
                mutation(self.sessions[checkout["sessionId"]])
                response = await self.sync(order, checkout["sessionId"])
                self.assertEqual(response.status_code, 422, response.text)
                self.assertNotEqual((await self.db.transactions.find_one({"_id": order["_id"]}))["paymentStatus"], "paid")

    async def test_invalid_signature_live_event_and_connected_account_rejected(self):
        result = await self.http.post("/api/v1/payments/stripe/webhook", content=b"{}", headers={"Stripe-Signature": "invalid"})
        self.assertEqual(result.status_code, 400)
        checkout = await self.checkout(await self.order())
        self.assertEqual((await self.event(checkout["sessionId"], livemode=True)).status_code, 400)
        self.assertEqual((await self.event(checkout["sessionId"], account="acct_wrong")).status_code, 400)

    async def test_sessions_cannot_be_substituted_between_orders_or_customers(self):
        first, second = await self.order(), await self.order(tenant=self.other)
        a, b = await self.checkout(first), await self.checkout(second)
        self.paid(b["sessionId"])
        self.assertEqual((await self.sync(first, b["sessionId"])).status_code, 404)
        self.assertEqual((await self.sync(first, a["sessionId"], "other")).status_code, 403)
        self.assertEqual((await self.event(b["sessionId"])).status_code, 200)
        response = await self.http.post(f"/api/v1/tenants/{self.tenant['_id']}/payments/records/{b['paymentRecordId']}/stripe-sync", headers=self.headers("owner"))
        self.assertEqual(response.status_code, 404)

    async def test_timeout_reuses_attempt_and_idempotency_key(self):
        order = await self.order()
        self.fail_creation_once = True
        response = await self.http.post(f"/api/v1/customer/transactions/{order['_id']}/stripe-checkout", json={}, headers=self.headers())
        self.assertEqual(response.status_code, 502, response.text)
        checkout = await self.checkout(order)
        self.assertIn(checkout["sessionId"], self.sessions)
        self.assertEqual(len(self.sessions), 1)
        self.assertEqual(await self.db.payment_records.count_documents({"transactionId": order["_id"]}), 1)

    async def test_concurrent_creation_only_one_active_attempt(self):
        order = await self.order()
        async def request():
            return await self.http.post(f"/api/v1/customer/transactions/{order['_id']}/stripe-checkout", json={}, headers=self.headers())
        results = await asyncio.gather(request(), request())
        self.assertTrue(all(result.status_code in {200, 503} for result in results))
        self.assertTrue(any(result.status_code == 200 for result in results))
        self.assertEqual(len(self.sessions), 1)

    async def test_disallowed_methods_proofs_and_manual_stripe_approval_rejected(self):
        options = await payments.get_customer_payment_options_for_tenant(self.tenant["_id"])
        self.assertEqual({method["code"] for method in options["methods"]}, {"cod", "stripe_test"})
        for method in ("jazzcash", "easypaisa", "manual_bank", "jazzcash_mock", "easypaisa_mock"):
            with self.assertRaises(HTTPException):
                payments.normalize_customer_payment_preference(method, {"methods": [{"code": method}]})
        order = await self.order()
        checkout = await self.checkout(order)
        result = await self.http.post(f"/api/v1/tenants/{self.tenant['_id']}/payments/records/{checkout['paymentRecordId']}/decision", json={"decision": "approve"}, headers=self.headers("owner"))
        self.assertEqual(result.status_code, 422)
        result = await self.http.post(f"/api/v1/customer/transactions/{order['_id']}/gateway-checkout", json={"provider": "jazzcash"}, headers=self.headers())
        self.assertEqual(result.status_code, 422)
        result = await self.http.post(f"/api/v1/customer/transactions/{order['_id']}/payment-proof", data={"amount": "250", "method": "stripe_test"}, headers=self.headers())
        self.assertEqual(result.status_code, 422)

    async def test_cod_no_keys_collection_authorization_and_idempotency(self):
        order = await self.order("cod")
        path = f"/api/v1/tenants/{self.tenant['_id']}/payments/transactions/{order['_id']}/collect-cod"
        with patch.object(settings, "stripe_secret_key", ""):
            self.assertEqual((await self.http.post(path, headers=self.headers())).status_code, 403)
            self.assertEqual((await self.http.post(path, headers=self.headers("cashier"))).status_code, 403)
            self.assertEqual((await self.http.post(path, headers=self.headers("other"))).status_code, 404)
            self.assertEqual((await self.http.post(path, headers=self.headers("owner"))).status_code, 422)
            await self.db.transactions.update_one({"_id": order["_id"]}, {"$set": {"status": "completed"}})
            for _ in range(2):
                response = await self.http.post(path, headers=self.headers("owner"))
                self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual((await self.db.transactions.find_one({"_id": order["_id"]}))["paymentStatus"], "paid")
            self.assertEqual(await self.db.payment_records.count_documents({"transactionId": order["_id"], "status": "paid"}), 1)
            overview = await self.http.get(f"/api/v1/tenants/{self.tenant['_id']}/payments/overview", headers=self.headers("owner"))
            self.assertEqual(overview.json()["data"]["summary"]["codCollected"], 250)
        self.assertEqual(self.calls, [])

    async def test_return_url_cannot_redirect_to_external_site(self):
        order = await self.order()
        response = await self.http.post(f"/api/v1/customer/transactions/{order['_id']}/stripe-checkout", json={"successUrl": "https://attacker.example"}, headers=self.headers())
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.calls, [])

    async def test_event_lease_recovers_after_process_crash(self):
        checkout = await self.checkout(await self.order())
        self.paid(checkout["sessionId"])
        await self.db.stripe_webhook_events.insert_one({"eventId": "evt_recover", "status": "processing", "updatedAt": datetime.now(UTC) - timedelta(minutes=3)})
        self.assertEqual((await self.event(checkout["sessionId"], event_id="evt_recover")).status_code, 200)

    async def test_live_key_configuration_is_rejected(self):
        with self.assertRaises(ValueError):
            Settings(_env_file=None, stripe_secret_key="sk_live_forbidden")

    async def test_actual_cart_cod_checkout_total_inventory_tracking_and_duplicate(self):
        item = self.fixtures["items"][0]
        response = await self.http.post("/api/v1/customer/cart/items", json={"tenantId": str(self.tenant["_id"]), "itemId": str(item["_id"]), "quantity": 2}, headers=self.headers())
        self.assertEqual(response.status_code, 200, response.text)
        with patch.object(settings, "stripe_secret_key", ""):
            cart = response.json()["data"][0]
            body = {"tenantId": str(self.tenant["_id"]), "cartVersion": cart["cartVersion"], "checkoutQuote": cart["checkoutQuote"],
                    "paymentMethod": "cod", "fulfillment": {"type": "none"}}
            rejected = await self.http.post("/api/v1/customer/transactions", json={**body, "paymentMethod": "manual_bank"}, headers=self.headers())
            self.assertEqual(rejected.status_code, 422, rejected.text)
            response = await self.http.post("/api/v1/customer/transactions", json=body, headers=self.headers())
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()["data"]
            self.assertEqual(data["pricing"]["total"], 250)
            self.assertEqual(data["paymentStatus"], "unpaid")
            self.assertEqual(data["paymentSummary"]["paid"], 0)
            duplicate = await self.http.post("/api/v1/customer/transactions", json=body, headers=self.headers())
            self.assertEqual(duplicate.status_code, 200, duplicate.text)
            self.assertEqual(duplicate.json()["data"]["id"], data["id"])
            self.assertEqual(await self.db.transactions.count_documents({"customerUserId": self.users["customer"]["_id"]}), 1)
            stock = await self.db.items.find_one({"_id": item["_id"]})
            self.assertEqual(stock["stock"]["reservedQuantity"], 4)
        self.assertEqual(self.calls, [])

    async def test_async_failure_then_authoritative_success_and_active_event_lease(self):
        order = await self.order()
        checkout = await self.checkout(order)
        session = self.sessions[checkout["sessionId"]]
        session["status"] = "complete"
        result = await self.event(session["id"], "checkout.session.async_payment_failed")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((await self.db.payment_records.find_one({"transactionId": order["_id"]}))["status"], "failed")
        self.paid(session["id"])
        self.assertEqual((await self.event(session["id"], "checkout.session.async_payment_succeeded")).status_code, 200)
        await self.db.stripe_webhook_events.insert_one({"eventId": "evt_busy", "status": "processing", "updatedAt": datetime.now(UTC)})
        self.assertEqual((await self.event(session["id"], event_id="evt_busy")).status_code, 503)

    async def test_owner_overview_is_isolated_and_stripe_cannot_be_manually_marked_paid(self):
        first = await self.order()
        second = await self.order(tenant=self.other)
        a, b = await self.checkout(first), await self.checkout(second)
        self.paid(a["sessionId"])
        self.assertEqual((await self.event(a["sessionId"])).status_code, 200)
        response = await self.http.get(f"/api/v1/tenants/{self.tenant['_id']}/payments/overview", headers=self.headers("owner"))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(a["paymentRecordId"], response.text)
        self.assertNotIn(b["paymentRecordId"], response.text)
        self.assertTrue(response.json()["data"]["stripeWebhookEvents"])
        response = await self.http.post(f"/api/v1/tenants/{self.other['_id']}/payments/transactions/{second['_id']}/record", json={"amount": 250, "method": "stripe_test", "status": "paid"}, headers=self.headers("other"))
        self.assertEqual(response.status_code, 422)

    async def test_public_checkout_requires_a_selected_item_and_allows_unpaid_inquiries(self):
        from app.services.stripe_checkout_service import public_payment_token

        base = "/api/v1/public/businesses/preview-shop"
        payload = {"customerName": "Guest Test", "customerPhone": "+923001234567", "items": []}
        for suffix, extra in (
            ("/orders", {}),
            ("/transactions", {"transactionType": "order"}),
            ("/transactions", {"paymentMethod": "stripe_test"}),
            ("/transactions", {"paymentMethod": "cod", "transactionType": "inquiry"}),
        ):
            with self.subTest(route=suffix, extra=extra):
                denied = await self.http.post(base + suffix, json={**payload, **extra})
                self.assertEqual(denied.status_code, 422, denied.text)
        self.assertEqual(await self.db.transactions.count_documents({}), 0)

        legacy_order = await self.order()
        await self.db.transactions.update_one(
            {"_id": legacy_order["_id"]},
            {"$set": {"source": "website", "items": []}, "$unset": {"customerUserId": ""}},
        )
        empty_checkout = await self.http.post(
            f"{base}/transactions/{legacy_order['_id']}/stripe-checkout",
            json={"orderAccessToken": public_payment_token(legacy_order)},
        )
        self.assertEqual(empty_checkout.status_code, 422, empty_checkout.text)
        self.assertIn("at least one item", empty_checkout.json()["detail"])
        self.assertEqual(await self.db.payment_records.count_documents({}), 0)
        self.assertFalse(self.calls)

        with patch("app.services.public_website_service.notify_order_placed", new=AsyncMock()):
            inquiry = await self.http.post(base + "/transactions", json={**payload, "transactionType": "inquiry"})
            self.assertEqual(inquiry.status_code, 200, inquiry.text)
            inquiry_data = inquiry.json()["data"]
            self.assertEqual(inquiry_data["paymentStatus"], "not_applicable")
            self.assertFalse(inquiry_data["paymentPreference"])
            self.assertNotIn("paymentAccessToken", inquiry_data)

            product_id = str(self.fixtures["items"][0]["_id"])
            created = await self.http.post(base + "/orders", json={
                **payload, "items": [{"itemId": product_id, "quantity": 3}],
                "paymentMethod": "stripe_test", "transactionType": "order",
            })
        self.assertEqual(created.status_code, 200, created.text)
        order = created.json()["data"]
        self.assertEqual(order["items"][0]["itemId"], product_id)
        checkout = await self.http.post(
            f"{base}/transactions/{order['id']}/stripe-checkout",
            json={"orderAccessToken": order["paymentAccessToken"]},
        )
        self.assertEqual(checkout.status_code, 200, checkout.text)
        self.assertEqual(len(self.sessions), 1)

    async def test_guest_checkout_requires_order_capability_and_return_requires_exact_session(self):
        from app.services.stripe_checkout_service import public_payment_token
        order = await self.order()
        await self.db.transactions.update_one({"_id": order["_id"]}, {"$set": {"source": "website"}, "$unset": {"customerUserId": ""}})
        order.pop("customerUserId")
        base = f"/api/v1/public/businesses/preview-shop/transactions/{order['_id']}/stripe-checkout"
        self.assertEqual((await self.http.post(base, json={})).status_code, 403)
        self.assertEqual((await self.http.post(base, json={"orderAccessToken": public_payment_token(await self.order())})).status_code, 403)
        response = await self.http.post(base, json={"orderAccessToken": public_payment_token(order)})
        self.assertEqual(response.status_code, 200, response.text)
        session_id = response.json()["data"]["sessionId"]
        self.paid(session_id)
        self.assertEqual((await self.http.post(base + "/sync", json={})).status_code, 403)
        response = await self.http.post(base + "/sync", json={"sessionId": session_id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["providerStatus"], "paid")

    async def test_legacy_stored_attempt_can_be_verified_without_inventing_metadata(self):
        order = await self.order()
        checkout = await self.checkout(order)
        await self.db.payment_records.update_one({"transactionId": order["_id"]}, {"$unset": {"verificationVersion": "", "customerUserId": ""}, "$set": {"createdBy": self.users["customer"]["_id"]}})
        self.sessions[checkout["sessionId"]]["metadata"].pop("customerUserId")
        self.paid(checkout["sessionId"])
        response = await self.sync(order, checkout["sessionId"])
        self.assertEqual(response.status_code, 200, response.text)

    async def test_cod_reconciliation_recovers_a_crash_after_recording_cash(self):
        order = await self.order("cod")
        await self.db.transactions.update_one({"_id": order["_id"]}, {"$set": {"status": "completed"}})
        path = f"/api/v1/tenants/{self.tenant['_id']}/payments/transactions/{order['_id']}/collect-cod"
        with patch.object(payments, "_sync_transaction_payment_status", side_effect=RuntimeError("simulated crash")):
            with self.assertRaises(RuntimeError):
                await self.http.post(path, headers=self.headers("owner"))
        response = await self.http.post(path, headers=self.headers("owner"))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["transaction"]["paymentStatus"], "paid")
        self.assertEqual(await self.db.payment_records.count_documents({"transactionId": order["_id"]}), 1)

    async def test_owner_actions_separate_pending_stripe_cod_and_historical_bank(self):
        stripe_order = await self.order()
        checkout = await self.checkout(stripe_order)
        # A legacy preference must not expose manual entry for an actual Stripe attempt.
        await self.db.transactions.update_one({"_id": stripe_order["_id"]}, {"$set": {"paymentPreference.method": "manual_bank"}})
        cod_order = await self.order("cod")
        bank_order = await self.order("manual_bank")
        await self.db.payment_records.insert_one({"tenantId": self.tenant["_id"], "transactionId": bank_order["_id"], "recordType": "payment", "amount": 250, "method": "manual_bank", "status": "pending_verification", "createdAt": datetime.now(UTC)})
        path = f"/api/v1/tenants/{self.tenant['_id']}/payments/overview"
        response = await self.http.get(path, headers=self.headers("owner"))
        self.assertEqual(response.status_code, 200, response.text)
        rows = {row["id"]: row for row in response.json()["data"]["outstandingTransactions"]}
        self.assertEqual(rows[str(stripe_order["_id"])]["paymentAction"], {"kind": "stripe", "canCollectCash": False, "stripePaymentRecordId": checkout["paymentRecordId"]})
        self.assertEqual(rows[str(cod_order["_id"])]["paymentAction"]["kind"], "cod")
        self.assertFalse(rows[str(cod_order["_id"])]["paymentAction"]["canCollectCash"])
        self.assertEqual(rows[str(bank_order["_id"])]["paymentAction"]["kind"], "legacy")
        self.assertFalse(rows[str(bank_order["_id"])]["paymentAction"]["canCollectCash"])
        response = await self.http.post(f"/api/v1/tenants/{self.tenant['_id']}/payments/transactions/{stripe_order['_id']}/record", json={"method": "manual_bank", "status": "paid", "amount": 250}, headers=self.headers("owner"))
        self.assertEqual(response.status_code, 422)
        await self.db.transactions.update_one({"_id": cod_order["_id"]}, {"$set": {"status": "completed"}})
        response = await self.http.get(path, headers=self.headers("owner"))
        row = next(row for row in response.json()["data"]["outstandingTransactions"] if row["id"] == str(cod_order["_id"]))
        self.assertTrue(row["paymentAction"]["canCollectCash"])

    async def test_paid_stripe_is_not_outstanding_even_with_a_stale_legacy_order_snapshot(self):
        order = await self.order()
        checkout = await self.checkout(order)
        self.paid(checkout["sessionId"])
        self.assertEqual((await self.event(checkout["sessionId"])).status_code, 200)
        await self.db.transactions.update_one({"_id": order["_id"]}, {"$set": {"paymentPreference.method": "manual_bank", "paymentStatus": "pending_verification", "paymentSummary.balance": 250}})
        response = await self.http.get(f"/api/v1/tenants/{self.tenant['_id']}/payments/overview", headers=self.headers("owner"))
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertFalse(any(row["id"] == str(order["_id"]) for row in data["outstandingTransactions"]))
        self.assertTrue(any(row["id"] == checkout["paymentRecordId"] and row["status"] == "paid" for row in data["records"]))
        # Reading the dashboard does not rewrite historical business data.
        stored = await self.db.transactions.find_one({"_id": order["_id"]})
        self.assertEqual(stored["paymentStatus"], "pending_verification")
        response = await self.http.post(f"/api/v1/tenants/{self.tenant['_id']}/payments/transactions/{order['_id']}/record", json={"method": "manual_bank", "status": "paid", "amount": 250}, headers=self.headers("owner"))
        self.assertEqual(response.status_code, 422)

    async def test_chat_order_explicit_cancellation_expires_session_and_releases_stock(self):
        from app.services.inventory_service import reserve_transaction_stock
        item = self.fixtures["items"][0]
        original = await self.db.items.find_one({"_id": item["_id"]})
        order = await self.order()
        await self.db.transactions.update_one({"_id": order["_id"]}, {"$set": {"chatCheckout": True, "items": [{"itemId": item["_id"], "name": item["name"], "quantity": 2, "unitPrice": 125, "currency": "PKR", "stockSnapshot": {"tracked": True}}]}})
        order = await self.db.transactions.find_one({"_id": order["_id"]})
        await reserve_transaction_stock(order, self.users["customer"]["_id"])
        checkout = await self.checkout(order)
        endpoint = f"/api/v1/customer/transactions/{order['_id']}/chat-payment/cancel"
        response = await self.http.post(endpoint, headers=self.headers())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["status"], "cancelled")
        self.assertEqual(self.sessions[checkout["sessionId"]]["status"], "expired")
        updated = await self.db.items.find_one({"_id": item["_id"]})
        self.assertEqual(updated["stock"]["reservedQuantity"], original["stock"]["reservedQuantity"])
        self.assertEqual(updated["stock"]["quantity"], original["stock"]["quantity"])
        self.assertEqual((await self.http.post(endpoint, headers=self.headers())).status_code, 200)
        self.assertEqual((await self.http.post(f"/api/v1/customer/transactions/{order['_id']}/stripe-checkout", json={}, headers=self.headers())).status_code, 422)

    async def test_signed_webhook_recovers_session_after_creation_timeout(self):
        order = await self.order()
        self.fail_creation_once = True
        response = await self.http.post(f"/api/v1/customer/transactions/{order['_id']}/stripe-checkout", json={}, headers=self.headers())
        self.assertEqual(response.status_code, 502)
        session_id = next(iter(self.sessions))
        self.paid(session_id)
        response = await self.event(session_id)
        self.assertEqual(response.status_code, 200, response.text)
        saved = await self.db.transactions.find_one({"_id": order["_id"]})
        self.assertEqual(saved["paymentStatus"], "paid")
        self.assertEqual(await self.db.payment_records.count_documents({"transactionId": order["_id"], "status": "paid"}), 1)
