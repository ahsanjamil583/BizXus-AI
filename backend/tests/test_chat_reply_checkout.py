import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bson import ObjectId
from fastapi import HTTPException

from app.ai.agents import orchestrator_agent, tools
from app.ai.agents.tools import build_system_prompt
from app.schemas.public_website_schema import PublicOrderRequest
from app.services import ai_chat_service, public_chat_checkout, public_website_service, whatsapp_ordering_service
from app.services.whatsapp_ordering_service import ground_model_reply


class WhatsAppReplyTests(unittest.TestCase):
    def test_policy_answer_survives_with_an_empty_cart(self):
        reply = "For delivery details, see the shipping policy. Payment is received at pickup. The order is confirmed after payment."
        self.assertEqual(ground_model_reply(reply, {}), reply)

    def test_unverified_claims_are_removed_without_losing_policy(self):
        policy = "Pickup closes at 7 PM."
        reply = ground_model_reply(
            f"I've added 2 shirts. {policy}\nPlease share delivery details.\nReply CONFIRM ORDER.",
            {"isEmpty": True},
        )
        self.assertIn(policy, reply)
        self.assertIn("Your cart is empty", reply)
        for claim in ("I've added", "Please share", "CONFIRM ORDER"):
            self.assertNotIn(claim, reply)

    def test_order_confirmations_belong_to_the_checkout_handler(self):
        for channel in ("website", "whatsapp", "customer_portal"):
            with self.subTest(channel=channel):
                prompt = build_system_prompt({}, [], {}, {}, "english", {}, channel=channel)
                self.assertIn("Do not ask the customer to confirm an order", prompt)
                self.assertIn("No draft order prepared", prompt)


class WhatsAppPolicyRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_saved_cart_does_not_take_over_a_policy_reply(self):
        tenant = {"_id": ObjectId(), "name": "Shop"}
        line = {"itemId": str(ObjectId()), "name": "Blue Shirt", "quantity": 2, "unitPrice": 350, "currency": "PKR"}
        saved_cart = {"lines": [line], "isEmpty": False}
        basket = SimpleNamespace(identity=SimpleNamespace(customerUserId=""), get_checkout_draft=AsyncMock(return_value={}))
        knowledge = {"title": "Delivery policy", "sourceType": "knowledge", "confidence": 1.0,
                     "excerpt": "For delivery details, local delivery takes two days."}
        with (
            patch.object(orchestrator_agent, "retrieve_sellable_items", AsyncMock(return_value=[])),
            patch.object(orchestrator_agent, "retrieve_tenant_knowledge", AsyncMock(return_value=[knowledge])),
            patch.object(orchestrator_agent, "_run_basket_step",
                         AsyncMock(return_value=(saved_cart, {"intent": "none"}, {}, {}))),
            patch.object(whatsapp_ordering_service, "advance_checkout", AsyncMock(return_value=None)),
            patch.object(tools, "generate_openai_response", AsyncMock(return_value=None)),
            patch.object(tools, "generate_groq_response", AsyncMock(return_value=None)),
        ):
            turn = await orchestrator_agent.run_customer_agent(
                tenant, "What is the shipping policy?", channel="whatsapp", basket=basket,
            )
        self.assertIn(knowledge["excerpt"], turn["reply"])
        self.assertNotIn("Draft", turn["reply"])


class GuestCheckoutReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tenant = {"_id": ObjectId()}
        self.line = {"itemId": ObjectId(), "quantity": 2, "name": "Blue Shirt", "currency": "PKR",
                     "unitPrice": 350, "subtotal": 700, "stockSnapshot": {"availableQuantity": 18, "available": True}}
        self.review_id = str(ObjectId())
        self.conversation = {"_id": ObjectId(), "shoppingLease": {"token": ObjectId()},
                             "basketDraft": {"items": [self.line]},
                             "pendingOrderDraft": {"reviewId": self.review_id, "items": [self.line], "transactionType": "order"}}

    async def test_review_uses_the_saved_lines_and_public_stock_information(self):
        db = Mock()
        with patch.object(public_chat_checkout, "resolve_requested_order_items",
                          AsyncMock(return_value=([{"itemType": "product"}], [self.line], 700))) as resolve:
            review = await public_chat_checkout.build_guest_review(self.tenant, {"lines": [self.line]}, db)
        resolve.assert_awaited_once_with(self.tenant, [self.line], db)
        self.assertEqual(review["items"][0]["itemId"], str(self.line["itemId"]))
        self.assertEqual(review["pricing"]["total"], 700)
        self.assertNotIn("availableQuantity", review["items"][0]["stockSnapshot"])

    async def test_guest_review_requires_one_currency(self):
        other = {**self.line, "itemId": ObjectId(), "currency": "USD"}
        basket = {"lines": [self.line, other]}
        with (
            patch.object(public_chat_checkout, "resolve_requested_order_items",
                         AsyncMock(return_value=([{}, {}], basket["lines"], 1400))),
            self.assertRaises(HTTPException) as raised,
        ):
            await public_chat_checkout.build_guest_review(self.tenant, basket, Mock())
        self.assertEqual(raised.exception.status_code, 409)

    def test_legacy_and_stale_reviews_do_not_reopen(self):
        get_review = public_chat_checkout.guest_review_for_basket
        self.assertEqual(get_review({"pendingOrderDraft": {"items": [self.line]}}, [self.line]), {})
        self.assertEqual(get_review(self.conversation, [{**self.line, "unitPrice": 355}]), {})
        self.assertEqual(get_review(self.conversation, [{**self.line, "quantity": 3}]), {})
        self.assertEqual(get_review(self.conversation, [self.line])["reviewId"], self.review_id)

    async def test_public_chat_prepares_a_review_only_for_checkout_without_a_pending_edit(self):
        @asynccontextmanager
        async def lock(conversation):
            yield conversation

        db = Mock()
        stored = dict(self.conversation)

        async def update(_, fields):
            stored.update(fields["$set"])
            return SimpleNamespace(matched_count=1)

        db.conversations.update_one = AsyncMock(side_effect=update)
        db.conversations.find_one = AsyncMock(return_value=stored)
        common = {"reply": "Cart response", "ragSources": [], "toolCalls": [], "basket": {"lines": [self.line]},
                  "meta": {"intent": "place_order", "confidence": 1, "responseSource": "basket_agent",
                           "knowledgeCount": 0, "localizationScore": 1}}
        turns = [
            {**common, "basketPlan": {"intent": "add_to_cart"}, "pendingConfirmation": {"actions": ["add"]}},
            {**common, "basketPlan": {"intent": "checkout"}, "pendingConfirmation": {"actions": ["remove"]}},
            {**common, "basketPlan": {"intent": "checkout"}},
        ]
        with (
            patch.object(ai_chat_service, "get_public_chat_tenant_or_404", AsyncMock(return_value=self.tenant)),
            patch.object(ai_chat_service, "ensure_tenant_module_enabled", AsyncMock()),
            patch.object(ai_chat_service, "ensure_tenant_ai_budget", AsyncMock()),
            patch.object(ai_chat_service, "get_or_create_public_conversation", AsyncMock(return_value=self.conversation)),
            patch.object(ai_chat_service, "shopping_conversation_lock", lock),
            patch.object(ai_chat_service, "get_database", return_value=db),
            patch.object(ai_chat_service, "save_message", AsyncMock(return_value={"_id": ObjectId()})),
            patch.object(ai_chat_service, "load_conversation_messages", AsyncMock(return_value=[])),
            patch.object(ai_chat_service, "sanitize_customer_messages", AsyncMock(return_value=([], [], False))),
            patch.object(ai_chat_service, "build_ai_turn", AsyncMock(side_effect=turns)),
            patch.object(ai_chat_service, "_serialize_chat_tenant", AsyncMock(return_value={})),
            patch.object(ai_chat_service, "public_conversation_view", return_value={}),
            patch.object(ai_chat_service, "build_guest_review",
                         AsyncMock(return_value=self.conversation["pendingOrderDraft"])) as review,
        ):
            for request in ("add two shirts", "checkout"):
                reply = await ai_chat_service.send_public_chat_message("shirt-shop", request, "guest-token")
                self.assertEqual(reply["draftOrder"], {})
                self.assertEqual(reply["basket"], common["basket"])
            reply = await ai_chat_service.send_public_chat_message("shirt-shop", "checkout", "guest-token")
        review.assert_awaited_once()
        self.assertEqual(reply["basket"], common["basket"])
        self.assertEqual(reply["draftOrder"]["reviewId"], self.review_id)
        self.assertIn("Enter your details below", stored["summary"])

    async def test_public_orders_notify_once_after_stock_is_reserved(self):
        for route in ("storefront", "guest_chat"):
            with self.subTest(route=route):
                await self._assert_public_order_confirmation(route)

    async def _assert_public_order_confirmation(self, route):
        @asynccontextmanager
        async def lock(conversation):
            yield conversation

        payload = PublicOrderRequest(
            customerName="Test Customer", customerPhone="03001234567",
            items=[{"itemId": str(self.line["itemId"]), "quantity": self.line["quantity"]}],
            paymentMethod="cod",
            **({"attemptId": str(ObjectId())} if route == "storefront"
               else {"conversationId": "guest-token", "reviewId": self.review_id}),
        )
        db = Mock()
        db.conversations.find_one = AsyncMock(return_value=self.conversation)
        db.transactions.find_one = AsyncMock(return_value=None)
        events = []

        async def insert(transaction, **options):
            events.append("insert")
            return SimpleNamespace(inserted_id=transaction["_id"])

        async def reserve(transaction, actor, **options):
            events.append("reserve")
            return {**transaction, "inventoryStatus": "reserved"}

        async def commit(database, operation):
            result = await operation(object())
            events.append("commit")
            return result

        async def notify(transaction, tenant):
            events.append("notify")
            self.assertEqual(transaction["inventoryStatus"], "reserved")

        db.transactions.insert_one = AsyncMock(side_effect=insert)
        with (
            patch.object(public_website_service, "_get_published_tenant", AsyncMock(return_value=self.tenant)),
            patch.object(public_website_service, "get_database", return_value=db),
            patch.object(public_website_service, "shopping_conversation_lock", lock),
            patch.object(public_website_service, "atomic_checkout", commit),
            patch.object(public_website_service, "_clear_guest_review", AsyncMock()),
            patch.object(public_website_service, "ensure_tenant_module_enabled", AsyncMock()),
            patch.object(public_website_service, "validate_tenant_fulfillment"),
            patch.object(public_website_service, "validate_custom_values_for_tenant_oid",
                         AsyncMock(return_value={"valid": True, "values": {}})),
            patch.object(public_website_service, "resolve_requested_order_items",
                         AsyncMock(return_value=([{"itemType": "product"}], [self.line], 700))),
            patch.object(public_website_service, "get_customer_payment_options_for_tenant",
                         AsyncMock(return_value={"methods": [{"code": "cod"}]})),
            patch.object(public_website_service, "_guard_anonymous_order_volume", AsyncMock()),
            patch.object(public_website_service, "generate_transaction_number", AsyncMock(return_value="ORD-1")),
            patch.object(public_website_service, "reserve_transaction_stock", reserve),
            patch.object(public_website_service, "sync_customer_stats_for_transaction", AsyncMock(return_value=None)),
            patch.object(public_website_service, "create_business_notification", AsyncMock()),
            patch.object(public_website_service, "notify_order_placed", AsyncMock(side_effect=notify)) as sender,
        ):
            result = await public_website_service.create_public_order("shirt-shop", payload)
        self.assertEqual(result["transactionNumber"], "ORD-1")
        expected = ["insert", "reserve", "commit", "notify"] if route == "storefront" else ["insert", "reserve", "notify"]
        self.assertEqual(events, expected)
        sender.assert_awaited_once()

    async def test_stale_price_or_variant_cannot_be_submitted(self):
        payload = SimpleNamespace(items=[self.line], fulfillment={}, notes="", customFields={},
                                  transactionType="order", reviewId=self.review_id)
        for changed in ({**self.line, "unitPrice": 355, "subtotal": 710},
                        {**self.line, "selectedVariantName": "Red"}):
            with (
                self.subTest(line=changed),
                patch.object(public_website_service, "get_database", return_value=Mock()),
                patch.object(public_website_service, "ensure_tenant_module_enabled", AsyncMock()),
                patch.object(public_website_service, "validate_tenant_fulfillment"),
                patch.object(public_website_service, "validate_custom_values_for_tenant_oid",
                             AsyncMock(return_value={"valid": True, "values": {}})),
                patch.object(public_website_service, "resolve_requested_order_items",
                             AsyncMock(return_value=([{"itemType": "product"}], [changed], changed["subtotal"]))),
                patch.object(public_website_service, "claim_order_submission", AsyncMock()) as claim,
                self.assertRaises(HTTPException) as raised,
            ):
                await public_website_service._create_public_transaction(self.tenant, payload, chat_snapshot=self.conversation)
            self.assertEqual(raised.exception.status_code, 409)
            claim.assert_not_called()

    async def test_repeat_submission_reuses_the_order_for_the_same_conversation(self):
        @asynccontextmanager
        async def lock(conversation):
            yield conversation

        order = {"_id": ObjectId(self.review_id), "inventoryStatus": "reserved", "transactionNumber": "ORD-1"}
        db = Mock()
        db.conversations.find_one = AsyncMock(return_value=self.conversation)
        db.transactions.find_one = AsyncMock(return_value=order)
        with (
            patch.object(public_website_service, "_get_published_tenant", AsyncMock(return_value=self.tenant)),
            patch.object(public_website_service, "get_database", return_value=db),
            patch.object(public_website_service, "shopping_conversation_lock", lock),
            patch.object(public_website_service, "_create_public_transaction", AsyncMock()) as create,
            patch.object(public_website_service, "_clear_guest_review", AsyncMock()),
            patch.object(public_website_service, "_public_transaction_result", return_value=order),
        ):
            result = await public_website_service.create_public_order(
                "shop", SimpleNamespace(conversationId="guest-token", reviewId=self.review_id),
            )
        self.assertEqual(result["transactionNumber"], "ORD-1")
        self.assertEqual(db.transactions.find_one.await_args.args[0]["guestChatConversationId"], self.conversation["_id"])
        create.assert_not_called()
