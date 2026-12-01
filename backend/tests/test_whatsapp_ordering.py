"""Disposable local-Mongo WhatsApp commerce regressions; no external services."""

import asyncio
import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from bson import ObjectId
from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorClient

from app.ai.agents import tools
from app.ai.agents.basket import DraftBasket
from app.core.config import Settings
from app.db import mongodb
from app.services import whatsapp_service as whatsapp
from tests.local_mongo import local_test_mongo_uri


@unittest.skipUnless(os.environ.get("RUN_WHATSAPP_ORDER_TESTS") == "1", "Enable disposable local WhatsApp order tests")
class WhatsAppOrderingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.name = "bizxus_whatsapp_order_test_" + uuid4().hex
        self.mongo = AsyncIOMotorClient(local_test_mongo_uri(), serverSelectionTimeoutMS=2000)
        self.db = self.mongo[self.name]
        self.patches = [
            patch.object(mongodb, "database", self.db),
            patch("app.ai.agents.orchestrator_agent.retrieve_tenant_knowledge", AsyncMock(return_value=[])),
            patch.object(tools, "generate_openai_response", AsyncMock(return_value=None)),
            patch.object(
                tools,
                "generate_groq_response",
                AsyncMock(return_value="I've added 1 x Paracetamol. Draft Order: PKR 70. Please share delivery details."),
            ),
            patch.object(whatsapp, "send_whatsapp_text", AsyncMock(return_value=None)),
            patch("app.services.order_message_service.notify_order_placed", AsyncMock()),
            patch("app.services.public_website_service.notify_order_placed", AsyncMock()),
        ]
        self.patches.append(patch("app.services.customer_portal_service.notify_order_placed", AsyncMock()))
        for p in self.patches:
            p.start()
        self.addAsyncCleanup(self.cleanup)
        self.tenant = {
            "_id": ObjectId(),
            "name": "Synthetic Pharmacy",
            "slug": "synthetic-pharmacy",
            "status": "active",
            "websiteStatus": "published",
            "settings": {
                "publicVisibility": True,
                "currency": "PKR",
                "categoryHints": {"fulfillment": {"allowedTypes": ["none", "pickup", "delivery"]}},
            },
        }
        await self.db.tenants.insert_one(self.tenant)
        await self.db.modules.insert_many([{"code": code, "isActive": True} for code in ("items", "payments")])
        await self.db.tenant_modules.insert_many([
            {"tenantId": self.tenant["_id"], "moduleCode": code, "status": "enabled"}
            for code in ("items", "payments")
        ])
        self.item = {
            "_id": ObjectId(),
            "tenantId": self.tenant["_id"],
            "name": "Paracetamol 500 mg Tablets",
            "itemType": "product",
            "price": 70,
            "currency": "PKR",
            "isSellable": True,
            "status": "active",
            "isStockTracked": True,
            "stock": {"quantity": 20, "reservedQuantity": 0},
            "tags": [],
            "variants": [],
        }
        await self.db.items.insert_one(self.item)
        self.integration = {
            "_id": ObjectId(),
            "tenantId": self.tenant["_id"],
            "provider": "baileys",
            "isConnected": True,
            "agentEnabled": True,
            "autoReplyEnabled": True,
            "handoffKeywords": [],
        }
        await self.db.whatsapp_integrations.insert_one(self.integration)
        self.phone = "+923001234567"

    async def cleanup(self):
        for p in reversed(self.patches):
            p.stop()
        assert self.name.startswith("bizxus_whatsapp_order_test_") and self.name != "bizxus_ai"
        await self.mongo.drop_database(self.name)
        self.mongo.close()

    async def say(self, text, message_id=None, **kwargs):
        return await whatsapp.process_whatsapp_inbound(
            integration=self.integration,
            tenant=self.tenant,
            customer_phone=self.phone,
            customer_name="Synthetic Buyer",
            message_text=text,
            provider_message_id=message_id or uuid4().hex,
            **kwargs,
        )

    async def conversation(self):
        return await self.db.conversations.find_one({"tenantId": self.tenant["_id"], "externalCustomerPhone": self.phone})

    async def test_typo_proposes_actual_product_without_claiming_a_saved_add(self):
        result = await self.say("Ok order 1 peracetamol")
        self.assertIn("Paracetamol", result["reply"])
        self.assertIn("Reply yes or no", result["reply"])
        self.assertFalse((await self.conversation()).get("basketDraft"))

    async def test_punctuation_cannot_fabricate_a_draft(self):
        result = await self.say(".")
        self.assertNotIn("I've added", result["reply"])
        self.assertFalse((await self.conversation()).get("basketDraft"))

    async def test_contextual_add_does_not_loop_on_an_empty_cart(self):
        await self.say("Is Paracetamol available?")
        result = await self.say("Kindly add this product to the cart")
        self.assertIn("Paracetamol", result["reply"])
        self.assertIn("Reply yes or no", result["reply"])

    async def test_labelled_delivery_details_are_saved_and_validated(self):
        await self.say("Add 1 Paracetamol")
        await self.say("yes")
        await self.say("Delivery")
        await self.say("City: Attock\nStreet: 1\nLandmark: Mehria\nPhone: 039393938393")
        draft = (await self.conversation()).get("checkoutDraft") or {}
        self.assertEqual(draft.get("addressCity"), "Attock")
        self.assertIn("Mehria", draft.get("addressLine1", ""))
        self.assertFalse(draft.get("customerPhone"))

    async def ready_checkout(self, *, linked=False):
        if linked:
            user = {
                "_id": ObjectId(),
                "fullName": "Verified buyer",
                "email": "synthetic@example.test",
                "phone": "03001234567",
                "accountType": "customer",
                "status": "active",
                "isPhoneVerified": True,
            }
            await self.db.users.insert_one(user)
            await self.db.customer_profiles.insert_one({"userId": str(user["_id"]), "phone": user["phone"]})
        await self.say("Add 1 Paracetamol")
        added = await self.say("yes")
        self.assertIn("Your saved cart", added["reply"])
        await self.say("Delivery")
        await self.say("City: Attock\nStreet: 1\nLandmark: Mehria\nPhone: 03001234567\nName: Synthetic Buyer")
        result = await self.say("cash on delivery")
        self.assertIn("CONFIRM ORDER", result["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        return result

    async def test_complete_reported_flow_is_grounded_and_requires_two_distinct_confirmations(self):
        await self.say("Ok order 1 peracetamol")
        punctuation = await self.say(".")
        self.assertNotIn("I've added", punctuation["reply"])
        self.assertFalse((await self.conversation()).get("basketDraft"))
        # A punctuation reply declines the pending add; the recovery reference stays.
        await self.say("Kindly add this product to the cart")
        await self.say("yes")
        await self.say("Deliveryy")
        invalid = await self.say("City: Attock\nStreet: 1\nLandmark: Mehria\nPhine: 039393938393")
        self.assertIn("valid Pakistan mobile", invalid["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        await self.say("Name: Synthetic Buyer\nPhone: 03001234567")
        await self.say("cash on delivery")
        result = await self.say("CONFIRM ORDER")
        self.assertIn("was created", result["reply"])
        order = await self.db.transactions.find_one({})
        self.assertEqual(order["items"][0]["quantity"], 1)
        self.assertEqual(order["pricing"]["total"], 70)
        self.assertEqual(order["fulfillment"]["address"], {"line1": "1, Mehria", "city": "Attock"})
        self.assertNotEqual(order["paymentStatus"], "paid")
        self.assertEqual((await self.conversation())["basketDraft"]["items"], [])

    async def test_repeated_confirmation_and_provider_redelivery_do_not_duplicate_stock_or_orders(self):
        await self.ready_checkout()
        first = await self.say("CONFIRM ORDER", message_id="synthetic-final-confirm")
        again = await self.say("CONFIRM ORDER", message_id="synthetic-final-confirm")
        self.assertTrue(again["duplicate"])
        await self.say("CONFIRM ORDER")
        self.assertIn("was created", first["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 1)
        item = await self.db.items.find_one({"_id": self.item["_id"]})
        self.assertEqual(item["stock"]["reservedQuantity"], 1)

    async def test_two_simultaneous_confirmations_claim_the_same_order_once(self):
        await self.ready_checkout()
        await asyncio.gather(self.say("CONFIRM ORDER"), self.say("CONFIRM ORDER"))
        self.assertEqual(await self.db.transactions.count_documents({}), 1)

    async def test_linked_verified_customer_keeps_the_real_cart_and_order_identity(self):
        await self.ready_checkout(linked=True)
        result = await self.say("CONFIRM ORDER")
        self.assertIn("was created", result["reply"])
        order = await self.db.transactions.find_one({})
        self.assertIsNotNone(order["customerUserId"])
        self.assertEqual(order["source"], "customer_portal")
        self.assertEqual((await self.db.carts.find_one({}))["status"], "checked_out")
        self.assertFalse((await self.conversation()).get("basketDraft"))

    async def test_unverified_phone_never_gains_access_to_a_claimed_account_cart(self):
        user = {"_id": ObjectId(), "phone": "03001234567", "accountType": "customer", "status": "active", "isPhoneVerified": False}
        await self.db.users.insert_one(user)
        await self.say("Add Paracetamol")
        await self.say("yes")
        self.assertTrue((await self.conversation())["basketDraft"]["items"])
        self.assertEqual(await self.db.carts.count_documents({}), 0)

    async def test_ambiguous_typo_asks_which_strength_without_proposing_an_arbitrary_add(self):
        await self.db.items.insert_one({**self.item, "_id": ObjectId(), "name": "Paracetamol 650 mg Tablets", "price": 90})
        result = await self.say("order 1 peracetamol")
        self.assertIn("Which product", result["reply"])
        self.assertIn("500", result["reply"])
        self.assertIn("650", result["reply"])
        self.assertFalse((await self.conversation()).get("pendingBasketConfirmation", {}).get("actions"))

    async def test_inquiry_and_unmatched_product_requests_never_add_something_from_history(self):
        await self.say("Is Paracetamol available?")
        await self.say(".")
        result = await self.say("add this burger to cart")
        self.assertNotIn("shall I add 1 x Paracetamol", result["reply"])
        self.assertFalse((await self.conversation()).get("basketDraft"))

    async def test_expired_or_cross_tenant_reference_cannot_resolve_a_product(self):
        await self.say("Is Paracetamol available?")
        conv = await self.conversation()
        await self.db.conversations.update_one({"_id": conv["_id"]}, {"$set": {"catalogReference.at": datetime.now(UTC) - timedelta(hours=1)}})
        result = await self.say("add that")
        self.assertNotIn("Paracetamol", result["reply"])
        foreign = ObjectId()
        await self.db.items.insert_one({**self.item, "_id": foreign, "tenantId": ObjectId()})
        await self.db.conversations.update_one(
            {"_id": conv["_id"]}, {"$set": {"catalogReference": {"at": datetime.now(UTC), "itemIds": [str(foreign)]}}}
        )
        await self.say("add that")
        self.assertFalse((await self.conversation()).get("basketDraft"))

    async def test_failed_cart_write_cannot_be_reported_as_added(self):
        await self.say("Add Paracetamol")
        with patch.object(DraftBasket, "_write_lines", AsyncMock(side_effect=ValueError("Synthetic failed cart write"))):
            result = await self.say("yes")
        self.assertNotIn("Added 1", result["reply"])
        self.assertFalse((await self.conversation()).get("basketDraft"))

    async def test_voice_and_text_share_saved_cart_and_redelivery_guards(self):
        await self.say("Add Paracetamol", raw_payload={"inputType": "voice"})
        await self.say("yes", raw_payload={"inputType": "text"})
        await self.say("show cart", raw_payload={"inputType": "voice"})
        lines = (await self.conversation())["basketDraft"]["items"]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["quantity"], 1)

    async def test_new_price_requires_a_fresh_review_before_checkout(self):
        await self.ready_checkout()
        await self.db.items.update_one({"_id": self.item["_id"]}, {"$set": {"price": 85}})
        changed = await self.say("CONFIRM ORDER")
        self.assertIn("changed", changed["reply"])
        self.assertIn("85.00", changed["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        await self.say("CONFIRM ORDER")
        self.assertEqual((await self.db.transactions.find_one({}))["pricing"]["total"], 85)

    async def test_removed_product_and_stock_failure_cannot_create_an_order(self):
        await self.ready_checkout()
        await self.db.items.update_one({"_id": self.item["_id"]}, {"$set": {"stock.quantity": 0}})
        failed = await self.say("CONFIRM ORDER")
        self.assertNotIn("was created", failed["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        self.assertTrue((await self.conversation())["basketDraft"]["items"])

    async def test_unsupported_payment_does_not_become_a_ready_checkout(self):
        await self.say("Add Paracetamol")
        await self.say("yes")
        await self.say("pickup")
        await self.say("Name: Synthetic Buyer\nPhone: 03001234567")
        await self.say("pay with jazzcash")
        result = await self.say("Kindly place order for me")
        self.assertIn("payment method", result["reply"])
        self.assertNotIn("Reply CONFIRM ORDER", result["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 0)

    async def test_provider_failure_after_persisting_order_does_not_rearm_submission(self):
        await self.ready_checkout()
        from app.db.atomic_checkout import atomic_checkout

        async def lose_response(*args, **kwargs):
            await atomic_checkout(*args, **kwargs)
            raise RuntimeError("Synthetic response loss after commit")

        with patch("app.services.whatsapp_ordering_service.atomic_checkout", side_effect=lose_response):
            result = await self.say("CONFIRM ORDER")
        self.assertIn("could not be verified", result["reply"])
        order = await self.db.transactions.find_one({})
        result = await self.say("CONFIRM ORDER")
        self.assertIn(order["transactionNumber"], result["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 1)

    async def test_a_yes_after_an_unrelated_question_does_not_confirm_an_old_checkout(self):
        await self.ready_checkout()
        await self.say("What are your opening hours?")
        self.assertFalse((await self.conversation()).get("whatsappCheckout"))
        reply = await self.say("yes")
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        self.assertIn("CONFIRM ORDER", reply["reply"])

    async def test_explicit_address_revision_requires_review_of_the_new_saved_address(self):
        await self.ready_checkout()
        reply = await self.say("Street: 2\nCity: Lahore")
        self.assertIn("2, Lahore", reply["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        await self.say("CONFIRM ORDER")
        self.assertEqual((await self.db.transactions.find_one({}))["fulfillment"]["address"], {"line1": "2", "city": "Lahore"})

    async def test_a_processing_submission_freezes_further_cart_mutations(self):
        await self.ready_checkout()
        conv = await self.conversation()
        original = conv["basketDraft"]["items"]
        await self.db.conversations.update_one({"_id": conv["_id"]}, {"$set": {"whatsappCheckout.status": "creating"}})
        await self.say("add 2 Paracetamol")
        await self.say("yes")
        self.assertEqual((await self.conversation())["basketDraft"]["items"], original)
        self.assertEqual(await self.db.transactions.count_documents({}), 0)

    async def test_disabled_or_unpublished_business_cannot_submit_the_reviewed_order(self):
        await self.ready_checkout()
        await self.db.tenants.update_one({"_id": self.tenant["_id"]}, {"$set": {"websiteStatus": "draft"}})
        reply = await self.say("CONFIRM ORDER")
        self.assertIn("not currently accepting", reply["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 0)

    async def test_stripe_test_checkout_uses_scoped_authorization_and_keeps_full_link(self):
        from app.integrations.payments import providers
        from app.services import payment_service, stripe_checkout_service

        config = Settings(_env_file=None, stripe_secret_key="sk_test_synthetic_only")
        await self.db.payment_settings.insert_one({"tenantId": self.tenant["_id"], "codEnabled": True, "stripeEnabled": True})
        link = "https://checkout.stripe.com/c/pay/" + "synthetic" * 80

        attempts = []

        async def checkout(order_id, user, slug, access_token):
            attempts.append(order_id)
            if len(attempts) == 1:
                raise HTTPException(503, "Synthetic Stripe outage")
            order = await stripe_checkout_service.authorize(order_id, user=user, slug=slug, access_token=access_token)
            self.assertEqual(order["paymentPreference"]["method"], "stripe_test")
            with self.assertRaises(HTTPException):
                await stripe_checkout_service.authorize(order_id, slug=slug, access_token="synthetic-invalid-token")
            return {"checkoutUrl": link}

        with (
            patch.object(payment_service, "settings", config),
            patch.object(providers, "settings", config),
            patch.object(stripe_checkout_service, "settings", config),
            patch.object(stripe_checkout_service, "create_checkout", side_effect=checkout),
        ):
            await self.ready_checkout()
            ready = await self.say("Stripe Test")
            self.assertIn("stripe_test", ready["reply"])
            reply = await self.say("CONFIRM ORDER")
            self.assertIn("Reply PAYMENT LINK", reply["reply"])
            reply = await self.say("PAYMENT LINK")
        self.assertIn(link, reply["reply"])
        self.assertEqual(attempts, [attempts[0], attempts[0]])
        self.assertEqual(await self.db.transactions.count_documents({}), 1)
        self.assertNotEqual((await self.db.transactions.find_one({}))["paymentStatus"], "paid")

    async def test_variant_is_revalidated_when_confirming_an_add(self):
        await self.db.items.update_one(
            {"_id": self.item["_id"]}, {"$set": {"variants": [{"name": "Pack", "sku": "PACK", "isActive": True, "price": 90}]}}
        )
        await self.say("add Paracetamol Pack")
        await self.db.items.update_one({"_id": self.item["_id"]}, {"$set": {"status": "inactive"}})
        reply = await self.say("yes")
        self.assertNotIn("Added 1", reply["reply"])
        self.assertFalse((await self.conversation()).get("basketDraft"))

    async def test_repeated_add_confirmation_and_reconnect_reuse_the_saved_basket(self):
        await self.say("add 1 Paracetamol", message_id="synthetic-add")
        self.assertTrue((await self.say("add 1 Paracetamol", message_id="synthetic-add"))["duplicate"])
        await self.say("yes", message_id="synthetic-add-yes")
        self.assertTrue((await self.say("yes", message_id="synthetic-add-yes"))["duplicate"])
        # A fresh inbound call resolves storage again; no bridge in-memory cart exists.
        await self.say("show cart", raw_payload={"source": "synthetic-reconnected-bridge"})
        await self.say("yes")
        self.assertEqual((await self.conversation())["basketDraft"]["items"][0]["quantity"], 1)

    async def test_long_conversations_load_the_latest_turns_in_chronological_order(self):
        from app.services.ai_chat_service import load_conversation_messages

        await self.say(".")
        conv = await self.conversation()
        now = datetime.now(UTC)
        await self.db.messages.insert_many(
            [
                {
                    "tenantId": self.tenant["_id"],
                    "conversationId": conv["_id"],
                    "sender": "customer",
                    "messageText": f"synthetic turn {i}",
                    "createdAt": now + timedelta(seconds=i),
                }
                for i in range(55)
            ]
        )
        messages = await load_conversation_messages(conv["_id"])
        self.assertEqual(len(messages), 50)
        self.assertEqual(messages[0]["messageText"], "synthetic turn 5")
        self.assertEqual(messages[-1]["messageText"], "synthetic turn 54")

    async def test_failed_linked_checkout_restores_the_same_active_cart(self):
        await self.ready_checkout(linked=True)
        cart = await self.db.carts.find_one({})
        await self.db.items.update_one({"_id": self.item["_id"]}, {"$set": {"stock.quantity": 0}})
        result = await self.say("CONFIRM ORDER")
        self.assertNotIn("was created", result["reply"])
        saved = await self.db.carts.find_one({"_id": cart["_id"]})
        self.assertEqual(saved["status"], "active")
        self.assertEqual(saved["items"], cart["items"])
        self.assertEqual(await self.db.transactions.count_documents({}), 0)

    async def test_general_model_prose_cannot_claim_a_saved_cart_change(self):
        result = await self.say("Thanks")
        self.assertNotIn("I've added", result["reply"])
        self.assertIn("Your cart is empty", result["reply"])
        self.assertFalse((await self.conversation()).get("basketDraft"))

    async def test_repeated_confirmation_reports_authoritative_payment_status(self):
        await self.ready_checkout()
        await self.say("CONFIRM ORDER")
        await self.db.transactions.update_one({}, {"$set": {"paymentStatus": "paid"}})
        result = await self.say("CONFIRM ORDER")
        self.assertIn("recorded as paid", result["reply"])
        self.assertNotIn("unpaid", result["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 1)

    async def test_basket_cleanup_failure_aborts_checkout_and_same_review_can_retry(self):
        await self.ready_checkout()
        collection = self.db.conversations
        original = type(collection).update_one
        injected = False

        async def fail_cleanup(target, query, update, *args, **kwargs):
            nonlocal injected
            if target.database.name == self.name and target.name == "conversations" and (update.get("$set") or {}).get("basketDraft.items") == []:
                injected = True
                raise RuntimeError("Synthetic guest basket cleanup failure")
            return await original(target, query, update, *args, **kwargs)

        with patch.object(type(collection), "update_one", new=fail_cleanup):
            await self.say("CONFIRM ORDER")
        self.assertTrue(injected)
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        pending = (await self.conversation())["whatsappCheckout"]
        self.assertEqual(pending["status"], "ready")
        await self.say("CONFIRM ORDER")
        self.assertEqual(await self.db.transactions.count_documents({}), 1)
        self.assertTrue(await self.db.transactions.find_one({"_id": pending["orderId"]}))
        self.assertEqual((await self.conversation())["basketDraft"]["items"], [])

    async def test_legacy_creating_without_an_order_retries_the_same_id(self):
        await self.ready_checkout()
        conversation = await self.conversation()
        pending = conversation["whatsappCheckout"]
        await self.db.conversations.update_one(
            {"_id": conversation["_id"]}, {"$set": {
                "whatsappCheckout.status": "creating",
                "whatsappCheckout.at": datetime.now(UTC) - timedelta(minutes=3),
            }},
        )
        result = await self.say("CONFIRM ORDER")
        self.assertIn("was created", result["reply"])
        self.assertTrue(await self.db.transactions.find_one({"_id": pending["orderId"]}))
        self.assertEqual(await self.db.transactions.count_documents({}), 1)

    async def test_checkout_collects_required_custom_fields_before_review(self):
        await self.ready_checkout()
        await self.db.custom_field_definitions.insert_one({
            "tenantId": self.tenant["_id"], "moduleCode": "transactions", "entityType": "transaction",
            "key": "delivery_slot", "label": "Delivery slot", "type": "select",
            "required": True, "options": ["Morning", "Evening"],
        })
        result = await self.say("CONFIRM ORDER")
        self.assertIn("Delivery slot is required", result["reply"])
        self.assertNotIn("Reply CONFIRM ORDER", result["reply"])
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        result = await self.say("Field delivery_slot: evening")
        self.assertIn("Delivery slot: Evening", result["reply"])
        self.assertIn("CONFIRM ORDER", result["reply"])
        await self.say("CONFIRM ORDER")
        order = await self.db.transactions.find_one({})
        self.assertEqual(order["customFields"]["delivery_slot"], "Evening")

    async def test_legacy_creating_with_a_saved_order_repairs_the_checkout(self):
        await self.ready_checkout()
        before = await self.conversation()
        await self.say("CONFIRM ORDER")
        order = await self.db.transactions.find_one({})
        await self.db.conversations.update_one(
            {"_id": before["_id"]}, {"$set": {
                "whatsappCheckout": {**before["whatsappCheckout"], "status": "creating"},
                "basketDraft": before["basketDraft"], "checkoutDraft": before["checkoutDraft"],
            }, "$unset": {"whatsappLastOrderId": ""}},
        )
        result = await self.say("CONFIRM ORDER")
        self.assertIn(order["transactionNumber"], result["reply"])
        conversation = await self.conversation()
        self.assertEqual(conversation["whatsappCheckout"]["status"], "completed")
        self.assertEqual(conversation["basketDraft"]["items"], [])
        self.assertEqual(await self.db.transactions.count_documents({}), 1)
        self.assertEqual((await self.db.items.find_one({"_id": self.item["_id"]}))["stock"]["reservedQuantity"], 1)
