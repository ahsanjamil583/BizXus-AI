import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from app.ai.agents import orchestrator_agent, tools
from app.ai.agents.shopping_references import resolve_shopping_references
from app.services import ai_chat_service
from app.services.localization_service import evaluate_localized_reply


TENANT = {"_id": "shop", "name": "Clothing Shop", "settings": {"languageMode": "english"}}


class ChatResponseQualityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.shirt = {
            "_id": "shirt",
            "name": "Classic Shirt",
            "price": 19.99,
            "currency": "USD",
            "isStockTracked": True,
            "variants": [
                {"name": "Old", "isActive": False, "price": 10},
                {"name": "Blue Medium", "optionValues": {"color": "blue", "size": "medium"},
                 "price": 24.95, "stockQuantity": 27, "reservedQuantity": 27},
                {"name": "Blue Large", "optionValues": {"color": "blue", "size": "large"},
                 "price": 26.50, "stockQuantity": 42},
            ],
        }

    def test_customer_prompt_uses_decimals_currency_and_live_variant_availability(self):
        prompt = tools.build_system_prompt(
            TENANT, [], {}, {}, "roman_urdu", {}, [self.shirt], "whatsapp",
        )
        self.assertIn("Classic Shirt (USD 19.99)", prompt)
        self.assertIn("Blue Medium (color: blue, size: medium) | USD 24.95 | out of stock", prompt)
        self.assertIn("Blue Large (color: blue, size: large) | USD 26.50 | in stock", prompt)
        self.assertIn("Reply in easy Roman Urdu", prompt)
        for excluded in ("Use PKR", "stock 42", "Old"):
            self.assertNotIn(excluded, prompt)

    def test_language_follows_customer_and_preserves_neutral_followups(self):
        history = [
            {"sender": "customer", "messageText": "Kya blue wali milti hai?"},
            {"sender": "customer", "messageText": "medium"},
        ]
        self.assertEqual(tools.resolve_reply_language("yes", history, TENANT), "roman_urdu")
        self.assertEqual(tools.resolve_reply_language("haan", [], TENANT), "roman_urdu")
        self.assertEqual(tools.resolve_reply_language("English mein", history, TENANT), "english")
        self.assertEqual(tools.resolve_reply_language("What is the price?", history, TENANT), "english")

    async def test_direct_facts_clarify_and_use_live_reserved_quantity(self):
        async def answer(text, catalog):
            return await tools.generate_agent_response(
                TENANT, text, [], "english", {"intent": "ask_price"}, [], {}, catalog, {"allowed": True},
            )

        premium = {"name": "Premium Shirt", "price": 35}
        ambiguous, source = await answer("How much is the shirt?", [self.shirt, premium])
        self.assertEqual(source, "live_catalog")
        self.assertIn("Which product", ambiguous)
        self.assertIn("Premium Shirt", ambiguous)
        unspecified, _ = await answer("Price of Classic Shirt in blue?", [self.shirt, premium])
        self.assertIn("Which option", unspecified)
        missing, _ = await answer("Price of Classic Shirt in red medium?", [self.shirt])
        self.assertIn("Which option", missing)
        matched, _ = await answer("Price of Classic Shirt in blue medium?", [self.shirt, premium])
        self.assertIn("USD 24.95", matched)
        self.assertIn("Out of stock", matched)
        self.assertNotIn("27", matched)
        evaluation = evaluate_localized_reply("Price?", matched, "english", "ask_price")
        self.assertTrue(evaluation["checks"]["mentionsCurrencyWhenNeeded"])

    async def test_roman_urdu_variant_followup_keeps_the_focused_product(self):
        shirt = {**self.shirt, "tenantId": TENANT["_id"], "status": "active", "isSellable": True}
        context = SimpleNamespace(tenant=TENANT, focused_item=shirt, recent_item_ids=["shirt"], comparison_item_ids=[])
        text = "Wohi blue wali medium mein hai? Price kya hai?"
        reference = resolve_shopping_references(text, context, [shirt], [], language="mixed")
        self.assertEqual(reference.focus_id, "shirt")
        self.assertIsNone(reference.reply)
        profile = tools.classify_message_intent(text, reference.items)
        reply, _ = await tools.generate_agent_response(
            TENANT, text, [], "mixed", profile, [], {}, reference.items, {"allowed": True},
        )
        self.assertIn("Blue Medium", reply)
        self.assertIn("USD 24.95", reply)
        self.assertIn("Stock mein nahi hai", reply)

    async def test_current_history_entry_is_removed_by_id_only(self):
        same_text = "Is the shirt available?"
        history = [
            {"id": "previous", "sender": "customer", "messageText": same_text},
            {"id": "ai", "sender": "ai", "messageText": "Which shirt?"},
            {"id": "current", "sender": "customer", "messageText": same_text},
        ]
        with (
            patch.object(ai_chat_service, "resolve_basket", AsyncMock(return_value=None)),
            patch.object(ai_chat_service, "_claim_pending_basket_confirmation", AsyncMock(return_value={})),
            patch.object(ai_chat_service, "run_customer_agent", AsyncMock()) as run,
        ):
            await ai_chat_service.build_ai_turn(
                TENANT, same_text, history, current_message_id="current", channel="whatsapp",
            )
        model_messages = tools.build_llm_messages("system", same_text, run.await_args.args[2])
        self.assertEqual([turn["content"] for turn in model_messages], ["system", same_text, "Which shirt?", same_text])

    async def test_outside_window_catalog_lookup_runs_for_each_business_channel(self):
        base = [{"_id": str(index), "name": f"Item {index}"} for index in range(tools.CATALOG_WINDOW)]
        bag = {"_id": "bag", "name": "Classic Travel Bag", "currency": "PKR", "price": 4500}
        for channel in ("website", "whatsapp", "customer_portal"):
            with (
                self.subTest(channel=channel),
                patch.object(orchestrator_agent, "retrieve_sellable_items", AsyncMock(return_value=list(base))),
                patch.object(orchestrator_agent, "retrieve_tenant_knowledge", AsyncMock(return_value=[])),
                patch.object(orchestrator_agent, "hydrate_tenant_category", AsyncMock(return_value=TENANT)),
                patch.object(tools, "get_database") as database,
            ):
                cursor = Mock()
                cursor.to_list = AsyncMock(side_effect=[[bag], []])
                database.return_value.items.find.return_value = cursor
                result = await orchestrator_agent.run_customer_agent(
                    TENANT, "What is the price of Classic Travel Bag?", channel=channel,
                )
                query = database.return_value.items.find.call_args_list[0].args[0]
                self.assertEqual(query["$and"][0]["tenantId"], TENANT["_id"])
                self.assertEqual(query["$and"][0]["status"], "active")
                self.assertEqual(database.return_value.items.find.call_count, 2)
                self.assertIn("Classic Travel Bag", result["reply"])
                self.assertIn("PKR 4500", result["reply"])

    async def test_typo_outside_the_first_catalog_page_only_suggests_the_product(self):
        base = [{"_id": str(index), "name": f"Item {index}"} for index in range(tools.CATALOG_WINDOW)]
        product = {"_id": "zinger", "name": "Zinger", "price": 650, "currency": "PKR",
                   "tenantId": TENANT["_id"], "status": "active", "isSellable": True}
        for channel in ("website", "whatsapp", "customer_portal"):
            with (
                self.subTest(channel=channel),
                patch.object(orchestrator_agent, "retrieve_sellable_items", AsyncMock(return_value=list(base))),
                patch.object(orchestrator_agent, "retrieve_tenant_knowledge", AsyncMock(return_value=[])),
                patch.object(orchestrator_agent, "hydrate_tenant_category", AsyncMock(return_value=TENANT)),
                patch.object(tools, "get_database") as database,
                patch.object(tools, "chat_responses") as model,
            ):
                literal = Mock(to_list=AsyncMock(return_value=[]))
                names = MagicMock(close=AsyncMock())
                names.__aiter__.return_value = [{"_id": "other", "name": "Pizza"},
                                                {"_id": product["_id"], "name": product["name"]}]
                details = Mock(to_list=AsyncMock(return_value=[product]))
                collection = database.return_value.items
                collection.find.side_effect = [literal, names, details]
                context = SimpleNamespace(
                    require=Mock(), tenant=TENANT, focused_item=None, recent_item_ids=[], comparison_item_ids=[],
                    customer_id="customer-test", conversation_id="conversation-test",
                ) if channel == "customer_portal" else None
                result = await orchestrator_agent.run_customer_agent(
                    TENANT, "What is the price of Zingre?", channel=channel, shopping_context=context,
                    conversation={"_id": "conversation-test", "customerUserId": "customer-test"} if context else None,
                )
                self.assertIn("Zinger", result["reply"])
                self.assertNotIn("650", result["reply"])
                self.assertFalse(result["draftOrder"])
                model.assert_not_called()
                scan, projection = collection.find.call_args_list[1].args
                self.assertEqual(projection, {"name": 1})
                self.assertEqual(scan["tenantId"], TENANT["_id"])
                self.assertEqual(scan["status"], "active")
                self.assertEqual(collection.find.call_args_list[2].args[0]["_id"], {"$in": ["zinger"]})
                names.close.assert_awaited_once()
