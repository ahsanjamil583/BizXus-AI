"""Regression tests for Correction Phase 3: Payment, Inventory & Guest Checkout (BXA-08, BXA-13, BXA-14, BXA-15)."""

import asyncio
import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from bson import ObjectId
from fastapi import FastAPI
from motor.motor_asyncio import AsyncIOMotorClient

from app.api.v1.router import api_router
from app.core import security
from app.core.config import Settings
from app.db import mongodb
from app.db.indexes import create_indexes
from app.integrations.payments.provider_base import PaymentContext, PaymentProviderError
from app.integrations.payments.providers import StripeProvider, stripe_minor_units
from app.schemas.public_website_schema import PublicOrderRequest
from app.services import payment_service, stripe_checkout_service
from app.services.public_chat_checkout import build_guest_review
from tests.local_mongo import local_test_mongo_uri
from tests.preview_fixtures import seed_preview_records


class StripeProviderUnitTests(unittest.IsolatedAsyncioTestCase):
    def test_currency_minor_unit_conversion(self):
        self.assertEqual(stripe_minor_units(125.50, "PKR"), 12550)
        self.assertEqual(stripe_minor_units(0.50, "USD"), 50)
        self.assertEqual(stripe_minor_units(500, "JPY"), 500)
        with self.assertRaises(ValueError):
            stripe_minor_units(0, "USD")

    def test_optional_email_validation_in_public_order_schema(self):
        blank = PublicOrderRequest(customerName="Ali Khan", customerPhone="03001234567", customerEmail="   ")
        self.assertEqual(blank.customerEmail, "")
        valid = PublicOrderRequest(customerName="Ali Khan", customerPhone="03001234567", customerEmail="ali@example.com")
        self.assertEqual(valid.customerEmail, "ali@example.com")
        with self.assertRaises(ValueError):
            PublicOrderRequest(customerName="Ali Khan", customerPhone="03001234567", customerEmail="not-an-email")

    async def test_stripe_provider_omits_blank_customer_email_and_keeps_valid_email(self):
        captured: list[dict] = []

        class FakeResponse:
            status_code = 200

            def __init__(self, session_id):
                self._id = session_id

            def json(self):
                return {"id": self._id, "livemode": False, "url": f"https://checkout.stripe.com/c/pay/{self._id}"}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, *, data, auth, headers):
                captured.append(dict(data))
                return FakeResponse("cs_test_" + uuid4().hex[:20])

        cfg = Settings(
            _env_file=None,
            stripe_secret_key="sk_test_unit_key",
            stripe_currency="pkr",
            jwt_secret_key="phase3-provider-unit-key-" * 2,
        )
        with patch("app.integrations.payments.providers.settings", cfg), patch("httpx.AsyncClient", return_value=FakeClient()):
            ctx_no_email = PaymentContext(
                provider="stripe",
                reference="ref1",
                amount=500,
                currency="PKR",
                order_id="ord1",
                order_number="ORD-1",
                tenant_id="ten1",
                customer_email="",
                success_url="http://localhost:5173/ok",
                cancel_url="http://localhost:5173/cancel",
            )
            await StripeProvider().create_session(ctx_no_email)
            self.assertNotIn("customer_email", captured[0])

            ctx_with_email = PaymentContext(
                provider="stripe",
                reference="ref2",
                amount=500,
                currency="PKR",
                order_id="ord2",
                order_number="ORD-2",
                tenant_id="ten1",
                customer_email="guest@example.com",
                success_url="http://localhost:5173/ok",
                cancel_url="http://localhost:5173/cancel",
            )
            await StripeProvider().create_session(ctx_with_email)
            self.assertEqual(captured[1]["customer_email"], "guest@example.com")

    async def test_stripe_provider_distinguishes_permanent_4xx_from_transient_errors(self):
        class Fake400Response:
            status_code = 400

            def json(self):
                return {"error": {"code": "amount_too_small", "message": "The Checkout Session's total amount due must be at least $0.50 usd."}}

        class Fake503Response:
            status_code = 503

            def json(self):
                return {"error": {"message": "Temporarily unavailable"}}

        class FakeClient:
            def __init__(self, resp):
                self._resp = resp

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, *args, **kwargs):
                return self._resp

        cfg = Settings(_env_file=None, stripe_secret_key="sk_test_unit_key", stripe_currency="pkr", jwt_secret_key="phase3-provider-unit-key-" * 2)
        ctx = PaymentContext(
            provider="stripe", reference="ref1", amount=125, currency="PKR",
            order_id="ord1", order_number="ORD-1", tenant_id="ten1",
            success_url="http://localhost:5173/ok", cancel_url="http://localhost:5173/cancel",
        )
        with patch("app.integrations.payments.providers.settings", cfg):
            with patch("httpx.AsyncClient", return_value=FakeClient(Fake400Response())):
                with self.assertRaises(PaymentProviderError) as err400:
                    await StripeProvider().create_session(ctx)
                self.assertTrue(err400.exception.permanent)
                self.assertEqual(err400.exception.code, "amount_too_small")

            with patch("httpx.AsyncClient", return_value=FakeClient(Fake503Response())):
                with self.assertRaises(PaymentProviderError) as err503:
                    await StripeProvider().create_session(ctx)
                self.assertFalse(err503.exception.permanent)

    def test_minimum_eligibility_checks_deterministic_currencies_without_hardcoding_pkr_125(self):
        cfg = Settings(_env_file=None, stripe_secret_key="sk_test_unit_key", stripe_currency="usd", jwt_secret_key="phase3-min-test-" * 3)
        with patch.object(stripe_checkout_service, "settings", cfg), patch.object(payment_service, "settings", cfg):
            with self.assertRaises(Exception) as exc_ctx:
                stripe_checkout_service.validate_chat_payment("stripe_test", "order", [{"currency": "USD"}], 0.25, available_methods=["cod", "stripe_test"])
            self.assertIn("Cash on Delivery", str(exc_ctx.exception.detail))
            # If COD is not supported, never advertise COD.
            with self.assertRaises(Exception) as exc_no_cod:
                stripe_checkout_service.validate_chat_payment("stripe_test", "order", [{"currency": "USD"}], 0.25, available_methods=["stripe_test"])
            self.assertNotIn("Cash on Delivery", str(exc_no_cod.exception.detail))
            stripe_checkout_service.validate_chat_payment("stripe_test", "order", [{"currency": "USD"}], 0.50, available_methods=["stripe_test"])

        # PKR without override is NOT hardcoded to 125; provider rejection handles dynamic FX minimums.
        cfg_pkr = Settings(_env_file=None, stripe_secret_key="sk_test_unit_key", stripe_currency="pkr", jwt_secret_key="phase3-min-test-" * 3)
        with patch.object(stripe_checkout_service, "settings", cfg_pkr), patch.object(payment_service, "settings", cfg_pkr):
            stripe_checkout_service.validate_chat_payment("stripe_test", "order", [{"currency": "PKR"}], 125, available_methods=["cod", "stripe_test"])


@unittest.skipUnless(os.environ.get("RUN_MONGO_TESTS") == "1", "Requires a disposable local MongoDB database")
class PaymentInventoryGuestCheckoutMongoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.name = "bizxus_preview_test_p3_" + uuid4().hex[:12]
        self.mongo = AsyncIOMotorClient(local_test_mongo_uri(), serverSelectionTimeoutMS=3000)
        self.addAsyncCleanup(self.drop_database)
        self.db = self.mongo[self.name]

        self.cfg = Settings(
            _env_file=None,
            mongodb_uri="mongodb://127.0.0.1:27017",
            multi_instance_mode=False,
            jwt_secret_key="phase3-mongo-test-key-" * 3,
            stripe_secret_key="sk_test_phase3_mock_key",
            stripe_publishable_key="pk_test_phase3_mock_key",
            stripe_webhook_secret="whsec_phase3_test_secret",
            stripe_currency="pkr",
            stripe_unpaid_reservation_minutes=30,
        )
        self.enterContext(patch.object(mongodb, "database", self.db))
        self.enterContext(patch("app.db.indexes.get_mongo_status", new=AsyncMock(return_value={"connected": True})))
        self.enterContext(patch.object(security, "settings", self.cfg))
        self.enterContext(patch.object(stripe_checkout_service, "settings", self.cfg))
        self.enterContext(patch.object(payment_service, "settings", self.cfg))
        self.enterContext(patch("app.integrations.payments.providers.settings", self.cfg))
        self.enterContext(patch("app.ai.agents.tools.index_tenant_profile_for_rag", new_callable=AsyncMock))
        self.enterContext(patch("app.ai.agents.tools.generate_openai_response", new=AsyncMock(return_value=None)))
        self.enterContext(patch("app.ai.agents.tools.generate_groq_response", new=AsyncMock(return_value=None)))

        await create_indexes()
        await self.db.modules.insert_many([{"code": code, "name": code, "isActive": True} for code in ("items", "website_builder", "customer_portal", "ai_chat", "payments")])
        self.fixtures = await seed_preview_records(self.db)
        await self.db.tenants.update_many(
            {},
            {"$set": {"status": "active", "websiteStatus": "published", "settings.publicVisibility": True}},
        )
        self.tenant = await self.db.tenants.find_one({"_id": self.fixtures["tenant"]["_id"]})
        self.other_tenant = await self.db.tenants.find_one({"_id": self.fixtures["otherTenant"]["_id"]})
        self.customer = self.fixtures["users"]["customer"]
        await self.db.customer_profiles.insert_one({"userId": str(self.customer["_id"])})
        await self.db.payment_settings.insert_one(
            {
                "tenantId": self.tenant["_id"],
                "codEnabled": True,
                "stripeEnabled": True,
                "defaultMethod": "cod",
            }
        )
        self.widget = self.fixtures["items"][0]

        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")
        self.http = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        )

    async def drop_database(self):
        assert self.name.startswith("bizxus_preview_test_p3_") and self.name != "bizxus_ai"
        await self.mongo.drop_database(self.name)
        self.mongo.close()

    def auth_headers(self, user):
        return {"Authorization": f"Bearer {security.create_access_token(user)}"}

    async def test_fulfillment_configurations_and_custom_fields_in_public_chat(self):
        # 1. Delivery-only business rejects pickup, accepts delivery and custom fields.
        await self.db.tenants.update_one(
            {"_id": self.tenant["_id"]},
            {"$set": {"settings.categoryHints.fulfillment": {"allowedTypes": ["delivery"], "defaultType": "delivery"}}},
        )
        await self.db.custom_field_definitions.insert_one(
            {
                "tenantId": self.tenant["_id"],
                "moduleCode": "transactions",
                "entityType": "transaction",
                "key": "delivery_gate",
                "label": "Gate Code",
                "type": "text",
                "required": True,
                "showInForm": True,
                "isActive": True,
            }
        )
        chat_state = (await self.http.get("/api/v1/public/businesses/preview-shop/chat")).json()["data"]
        self.assertEqual(chat_state["tenant"]["fulfillmentRules"], {"allowedTypes": ["delivery"], "defaultType": "delivery"})
        self.assertEqual(chat_state["tenant"]["transactionCustomFields"][0]["key"], "delivery_gate")
        token = chat_state["conversation"]["id"]

        bad_pickup = await self.http.post(
            "/api/v1/public/businesses/preview-shop/orders",
            json={
                "customerName": "Guest Buyer",
                "customerPhone": "03001234567",
                "conversationId": token,
                "paymentMethod": "cod",
                "items": [{"itemId": str(self.widget["_id"]), "quantity": 1}],
                "fulfillment": {"type": "pickup", "address": {}},
                "customFields": {"delivery_gate": "G-12"},
            },
        )
        self.assertEqual(bad_pickup.status_code, 422)

        good_delivery = await self.http.post(
            "/api/v1/public/businesses/preview-shop/orders",
            json={
                "customerName": "Guest Buyer",
                "customerPhone": "03001234567",
                "conversationId": token,
                "paymentMethod": "cod",
                "items": [{"itemId": str(self.widget["_id"]), "quantity": 1}],
                "fulfillment": {"type": "delivery", "address": {"line1": "House 1", "city": "Lahore"}},
                "customFields": {"delivery_gate": "G-12"},
            },
        )
        self.assertEqual(good_delivery.status_code, 200, good_delivery.text)

        # 2. Pickup-only, both, and neither ('none') modes.
        for idx, (allowed, default, valid_type, invalid_type) in enumerate((
            (["pickup"], "pickup", "pickup", "delivery"),
            (["pickup", "delivery"], "pickup", "pickup", "none"),
            (["none"], "none", "none", "pickup"),
        )):
            await self.db.tenants.update_one(
                {"_id": self.tenant["_id"]},
                {"$set": {"settings.categoryHints.fulfillment": {"allowedTypes": allowed, "defaultType": default}}},
            )
            bad = await self.http.post(
                "/api/v1/public/businesses/preview-shop/orders",
                json={
                    "customerName": "Guest Buyer",
                    "customerPhone": "03001234568",
                    "paymentMethod": "cod",
                    "items": [{"itemId": str(self.widget["_id"]), "quantity": 1}],
                    "fulfillment": {"type": invalid_type, "address": {"line1": "A", "city": "B"} if invalid_type == "delivery" else {}},
                    "customFields": {"delivery_gate": "G-12"},
                },
            )
            self.assertEqual(bad.status_code, 422, f"Expected 422 for {invalid_type} under {allowed}")

            good = await self.http.post(
                "/api/v1/public/businesses/preview-shop/orders",
                json={
                    "customerName": "Guest Buyer",
                    "customerPhone": f"0300123457{idx}",
                    "paymentMethod": "cod",
                    "items": [{"itemId": str(self.widget["_id"]), "quantity": 1}],
                    "fulfillment": {"type": valid_type, "address": {}},
                    "customFields": {"delivery_gate": "G-12"},
                },
            )
            self.assertEqual(good.status_code, 200, good.text)

    async def test_guest_stripe_without_email_with_valid_email_and_invalid_email(self):
        # Invalid email is rejected before order creation.
        invalid = await self.http.post(
            "/api/v1/public/businesses/preview-shop/orders",
            json={
                "customerName": "Guest User",
                "customerPhone": "03001234567",
                "customerEmail": "bad-email",
                "paymentMethod": "stripe_test",
                "items": [{"itemId": str(self.widget["_id"]), "quantity": 1}],
                "fulfillment": {"type": "none", "address": {}},
            },
        )
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(await self.db.transactions.count_documents({}), 0)

        # Guest order WITHOUT email succeeds and omits customer_email from Stripe API payload.
        order_blank = (
            await self.http.post(
                "/api/v1/public/businesses/preview-shop/orders",
                json={
                    "customerName": "Guest No Email",
                    "customerPhone": "03001234567",
                    "customerEmail": "",
                    "paymentMethod": "stripe_test",
                    "items": [{"itemId": str(self.widget["_id"]), "quantity": 2}],
                    "fulfillment": {"type": "none", "address": {}},
                },
            )
        ).json()["data"]

        captured_payloads: list[dict] = []

        async def fake_create_session(provider_self, context: PaymentContext):
            captured_payloads.append({"customer_email": context.customer_email, "amount": context.amount})
            sid = "cs_test_" + uuid4().hex[:20]
            return {
                "id": sid,
                "livemode": False,
                "mode": "payment",
                "status": "open",
                "payment_status": "unpaid",
                "amount_total": stripe_minor_units(context.amount, context.currency),
                "currency": context.currency.lower(),
                "client_reference_id": context.order_id,
                "metadata": {
                    "tenantId": context.tenant_id,
                    "transactionId": context.order_id,
                    "paymentRecordId": context.reference,
                    "customerUserId": "guest",
                },
                "url": f"https://checkout.stripe.com/c/pay/{sid}",
            }

        with patch.object(StripeProvider, "create_session", new=fake_create_session):
            checkout_resp = await self.http.post(
                f"/api/v1/public/businesses/preview-shop/transactions/{order_blank['id']}/stripe-checkout",
                json={"orderAccessToken": order_blank["paymentAccessToken"]},
            )
        self.assertEqual(checkout_resp.status_code, 200, checkout_resp.text)
        self.assertEqual(captured_payloads[0]["customer_email"], "")

        # Cross-tenant / unauthorized guest access rejected.
        wrong_token = await self.http.post(
            f"/api/v1/public/businesses/preview-shop/transactions/{order_blank['id']}/stripe-checkout",
            json={"orderAccessToken": "forged"},
        )
        self.assertEqual(wrong_token.status_code, 403)

    async def test_stripe_amount_too_small_rejection_reconciles_safely_without_duplicate_order(self):
        guest_init = (await self.http.get("/api/v1/public/businesses/preview-shop/chat")).json()["data"]
        tenant = await self.db.tenants.find_one({"slug": "preview-shop"})
        saved_line = {"itemId": self.widget["_id"], "quantity": 1}
        review = await build_guest_review(tenant, {"lines": [saved_line]}, self.db)
        await self.db.conversations.update_one(
            {"publicSessionToken": guest_init["conversation"]["id"]},
            {"$set": {"basketDraft": {"items": [saved_line]}, "pendingOrderDraft": review}},
        )
        order = (
            await self.http.post(
                "/api/v1/public/businesses/preview-shop/orders",
                json={
                    "customerName": "Small Order Guest",
                    "customerPhone": "03001234567",
                    "customerEmail": "",
                    "conversationId": guest_init["conversation"]["id"],
                    "reviewId": review["reviewId"],
                    "paymentMethod": "stripe_test",
                    "items": [{"itemId": str(self.widget["_id"]), "quantity": 1}],
                    "fulfillment": {"type": "none", "address": {}},
                },
            )
        ).json()["data"]
        self.assertEqual((await self.db.items.find_one({"_id": self.widget["_id"]}))["stock"]["reservedQuantity"], 3)

        async def reject_small(provider_self, context: PaymentContext):
            raise PaymentProviderError(
                "The Checkout Session's total amount due must be at least $0.50 usd.",
                permanent=True,
                code="amount_too_small",
                status_code=400,
            )

        with patch.object(StripeProvider, "create_session", new=reject_small):
            resp = await self.http.post(
                f"/api/v1/public/businesses/preview-shop/transactions/{order['id']}/stripe-checkout",
                json={"orderAccessToken": order["paymentAccessToken"]},
            )
        self.assertEqual(resp.status_code, 422)
        self.assertIn("minimum", resp.json()["detail"].lower())
        self.assertIn("cash on delivery", resp.json()["detail"].lower())
        self.assertEqual(await self.db.transactions.count_documents({}), 1)

        # Customer can cancel the permanently failed order cleanly and release stock.
        cancel_resp = await self.http.post(
            f"/api/v1/public/businesses/preview-shop/transactions/{order['id']}/chat-payment/cancel",
            json={"orderAccessToken": order["paymentAccessToken"]},
        )
        self.assertEqual(cancel_resp.status_code, 200, cancel_resp.text)
        self.assertEqual(cancel_resp.json()["data"]["status"], "cancelled")
        self.assertEqual((await self.db.items.find_one({"_id": self.widget["_id"]}))["stock"]["reservedQuantity"], 2)

    async def test_abandoned_reservation_reconciliation_protects_paid_and_uncertain_and_releases_expired(self):
        # 1. Expired unpaid order with open session -> expires session & releases stock.
        order_expired = (
            await self.http.post(
                "/api/v1/public/businesses/preview-shop/orders",
                json={
                    "customerName": "Abandon Guest",
                    "customerPhone": "03001234561",
                    "paymentMethod": "stripe_test",
                    "items": [{"itemId": str(self.widget["_id"]), "quantity": 2}],
                    "fulfillment": {"type": "none", "address": {}},
                },
            )
        ).json()["data"]
        sid_expired = "cs_test_expired_" + uuid4().hex[:16]
        rec_expired_id = ObjectId()
        await self.db.payment_records.insert_one(
            {
                "_id": rec_expired_id,
                "tenantId": self.tenant["_id"],
                "transactionId": ObjectId(order_expired["id"]),
                "recordType": "payment",
                "amount": 250.0,
                "currency": "PKR",
                "method": "stripe_test",
                "provider": "stripe",
                "providerMode": "test",
                "providerSessionId": sid_expired,
                "status": "pending_verification",
                "verificationVersion": 2,
                "createdAt": datetime.now(UTC) - timedelta(hours=2),
                "updatedAt": datetime.now(UTC) - timedelta(hours=2),
            }
        )
        await self.db.transactions.update_one(
            {"_id": ObjectId(order_expired["id"])},
            {"$set": {"reservationExpiresAt": datetime.now(UTC) - timedelta(minutes=5)}},
        )

        # 2. Expired-looking order whose Stripe session IS actually paid -> settles PAID, NEVER releases stock!
        order_paid = (
            await self.http.post(
                "/api/v1/public/businesses/preview-shop/orders",
                json={
                    "customerName": "Paid Guest",
                    "customerPhone": "03001234562",
                    "paymentMethod": "stripe_test",
                    "items": [{"itemId": str(self.widget["_id"]), "quantity": 1}],
                    "fulfillment": {"type": "none", "address": {}},
                },
            )
        ).json()["data"]
        sid_paid = "cs_test_paid_" + uuid4().hex[:16]
        rec_paid_id = ObjectId()
        await self.db.payment_records.insert_one(
            {
                "_id": rec_paid_id,
                "tenantId": self.tenant["_id"],
                "transactionId": ObjectId(order_paid["id"]),
                "recordType": "payment",
                "amount": 125.0,
                "currency": "PKR",
                "method": "stripe_test",
                "provider": "stripe",
                "providerMode": "test",
                "providerSessionId": sid_paid,
                "status": "pending_verification",
                "verificationVersion": 2,
                "createdAt": datetime.now(UTC) - timedelta(hours=2),
                "updatedAt": datetime.now(UTC) - timedelta(hours=2),
            }
        )
        await self.db.transactions.update_one(
            {"_id": ObjectId(order_paid["id"])},
            {"$set": {"reservationExpiresAt": datetime.now(UTC) - timedelta(minutes=5)}},
        )

        # 3. Uncertain order (pending_verification with blank providerSessionId) -> NEVER released!
        order_uncertain = (
            await self.http.post(
                "/api/v1/public/businesses/preview-shop/orders",
                json={
                    "customerName": "Uncertain Guest",
                    "customerPhone": "03001234563",
                    "paymentMethod": "stripe_test",
                    "items": [{"itemId": str(self.widget["_id"]), "quantity": 1}],
                    "fulfillment": {"type": "none", "address": {}},
                },
            )
        ).json()["data"]
        await self.db.payment_records.insert_one(
            {
                "_id": ObjectId(),
                "tenantId": self.tenant["_id"],
                "transactionId": ObjectId(order_uncertain["id"]),
                "recordType": "payment",
                "amount": 125.0,
                "currency": "PKR",
                "method": "stripe_test",
                "provider": "stripe",
                "providerMode": "test",
                "providerSessionId": "",
                "status": "pending_verification",
                "verificationVersion": 2,
                "createdAt": datetime.now(UTC) - timedelta(hours=2),
                "updatedAt": datetime.now(UTC) - timedelta(hours=2),
            }
        )
        await self.db.transactions.update_one(
            {"_id": ObjectId(order_uncertain["id"])},
            {"$set": {"reservationExpiresAt": datetime.now(UTC) - timedelta(minutes=5)}},
        )

        # Stock reserved before sweep: initial 2 + 2 + 1 + 1 = 6
        self.assertEqual((await self.db.items.find_one({"_id": self.widget["_id"]}))["stock"]["reservedQuantity"], 6)

        def build_session(sid, oid, rid, status_val, pay_status, amount):
            return {
                "id": sid,
                "livemode": False,
                "mode": "payment",
                "status": status_val,
                "payment_status": pay_status,
                "payment_intent": "pi_test_123" if pay_status == "paid" else None,
                "amount_total": stripe_minor_units(amount, "PKR"),
                "currency": "pkr",
                "client_reference_id": str(oid),
                "metadata": {
                    "tenantId": str(self.tenant["_id"]),
                    "transactionId": str(oid),
                    "paymentRecordId": str(rid),
                    "customerUserId": "guest",
                },
            }

        async def fake_retrieve(sid):
            if sid == sid_expired:
                return build_session(sid_expired, order_expired["id"], rec_expired_id, "open", "unpaid", 250)
            return build_session(sid_paid, order_paid["id"], rec_paid_id, "complete", "paid", 125)

        async def fake_expire(sid):
            return build_session(sid_expired, order_expired["id"], rec_expired_id, "expired", "unpaid", 250)

        with (
            patch.object(stripe_checkout_service, "retrieve_session", side_effect=fake_retrieve),
            patch.object(stripe_checkout_service, "expire_open_session", side_effect=fake_expire),
        ):
            # Concurrent sweep across two simulated backend instances -> idempotent, zero double release.
            res1, res2 = await asyncio.gather(
                stripe_checkout_service.reconcile_abandoned_stripe_orders(),
                stripe_checkout_service.reconcile_abandoned_stripe_orders(),
            )
            # Re-run a third time sequentially -> completely idempotent.
            await stripe_checkout_service.reconcile_abandoned_stripe_orders()

        expired_doc = await self.db.transactions.find_one({"_id": ObjectId(order_expired["id"])})
        paid_doc = await self.db.transactions.find_one({"_id": ObjectId(order_paid["id"])})
        uncertain_doc = await self.db.transactions.find_one({"_id": ObjectId(order_uncertain["id"])})

        self.assertEqual(expired_doc["status"], "cancelled")
        self.assertEqual(expired_doc["inventoryStatus"], "released")
        self.assertEqual(paid_doc["status"], "pending")
        self.assertEqual(paid_doc["paymentStatus"], "paid")
        self.assertEqual(paid_doc["inventoryStatus"], "reserved")
        self.assertEqual(uncertain_doc["status"], "pending")
        self.assertEqual(uncertain_doc["inventoryStatus"], "reserved")
        # Stock reserved after sweep: 6 - 2 (released expired) = 4!
        self.assertEqual((await self.db.items.find_one({"_id": self.widget["_id"]}))["stock"]["reservedQuantity"], 4)

    async def test_interrupted_inventory_operation_recovery_avoids_duplicate_release(self):
        # Create an order with 2 units reserved, then simulate a crash during restore where
        # 1 unit release movement was recorded and inventoryOperation='restore' stayed stuck.
        order = (
            await self.http.post(
                "/api/v1/public/businesses/preview-shop/orders",
                json={
                    "customerName": "Crash Guest",
                    "customerPhone": "03001234565",
                    "paymentMethod": "stripe_test",
                    "items": [{"itemId": str(self.widget["_id"]), "quantity": 2}],
                    "fulfillment": {"type": "none", "address": {}},
                },
            )
        ).json()["data"]
        oid = ObjectId(order["id"])
        # Simulate 1 unit already released before crash, 1 still reserved, stuck inventoryOperation.
        await self.db.items.update_one({"_id": self.widget["_id"]}, {"$inc": {"stock.reservedQuantity": -1}})
        await self.db.inventory_movements.insert_one(
            {
                "tenantId": self.tenant["_id"],
                "transactionId": oid,
                "itemId": self.widget["_id"],
                "variantIndex": None,
                "movementType": "release",
                "quantity": 1.0,
                "createdAt": datetime.now(UTC) - timedelta(minutes=10),
            }
        )
        await self.db.transactions.update_one(
            {"_id": oid},
            {
                "$set": {
                    "inventoryOperation": "restore",
                    "inventoryUpdatedAt": datetime.now(UTC) - timedelta(minutes=10),
                    "reservationExpiresAt": datetime.now(UTC) - timedelta(minutes=1),
                }
            },
        )

        await stripe_checkout_service.reconcile_abandoned_stripe_order(oid)
        recovered = await self.db.transactions.find_one({"_id": oid})
        self.assertNotIn("inventoryOperation", recovered)
        self.assertEqual(recovered["inventoryStatus"], "released")
        self.assertEqual(recovered["status"], "cancelled")
        # Initial reserved was 2, +2 from order = 4, -1 simulated pre-crash release = 3, recovery released ONLY remaining 1 -> back to 2!
        self.assertEqual((await self.db.items.find_one({"_id": self.widget["_id"]}))["stock"]["reservedQuantity"], 2)
