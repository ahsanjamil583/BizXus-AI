"""Marketplace discovery regressions without live AI calls or production data."""
import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from app.db import mongodb
from app.services import marketplace_ai_service as marketplace
from app.services.ai_chat_service import send_customer_chat_message, send_marketplace_chat_message, send_public_chat_message
from app.services.customer_guidance_service import guidance_catalog_query, guidance_reply
from app.services.marketplace_ai_service import fallback_plan, plan_query, run_marketplace_discovery
from app.services.shopping_context_service import ShoppingContext, get_or_create_shopping_conversation
from tests.local_mongo import local_test_mongo_uri

FOOD = "acha mera fast food khany ko dil kr rh hy"
PHARMACY = "acha meri tabiyat khrab hy medicone chayhe mjy"
PHARMACY_TYPO = "i want to purchase a medicne form pharmacy"
PROVIDER = "app.services.marketplace_ai_service.generate_{}_response"


class EverydayDiscoveryPlanningTests(unittest.IsolatedAsyncioTestCase):
    async def test_assistant_identity_questions_bypass_catalog_and_model(self):
        context = ShoppingContext(ObjectId(), ObjectId(), 0)
        previous_plan = {"mode": "products", "terms": ["pizza"]}
        with (
            patch.object(marketplace, "get_database") as database,
            patch.object(marketplace, "plan_query", new_callable=AsyncMock) as planner,
            patch.object(marketplace, "search_marketplace", new_callable=AsyncMock) as search,
        ):
            for text in ("tell me about yourself", "Please tell me a little about yourself.", "Who are you?", "Aap kaun ho?"):
                with self.subTest(text=text):
                    turn = await run_marketplace_discovery(context, text, [], [], previous_plan=previous_plan)
                    self.assertEqual(turn["source"], "assistant_identity")
                    self.assertIn("BizXusAI", turn["reply"])
                    self.assertFalse(turn["results"]["products"])
                    self.assertFalse(turn["results"]["businesses"])
                    self.assertNotIn("plan", turn)
            database.assert_not_called()
            planner.assert_not_awaited()
            search.assert_not_awaited()

    async def test_personal_health_question_does_not_resume_or_start_a_search(self):
        context = ShoppingContext(ObjectId(), ObjectId(), 0)
        previous_plan = {"discovery": "pharmacy", "needsCity": True}
        with (
            patch.object(marketplace, "get_database") as database,
            patch.object(marketplace, "plan_query", new_callable=AsyncMock) as planner,
            patch.object(marketplace, "search_marketplace", new_callable=AsyncMock) as search,
        ):
            for prior_search in (None, previous_plan):
                turn = await run_marketplace_discovery(
                    context, "ok i am feeling sick right now. what should i do now ?? should i eat pizza or not ?",
                    [], [], previous_plan=prior_search,
                )
                self.assertEqual(turn["source"], "safety_rule")
                self.assertIn("your symptoms", turn["reply"])
                self.assertFalse(turn["results"]["products"])
                self.assertFalse(turn["results"]["businesses"])
                self.assertNotIn("plan", turn)
            database.assert_not_called()
            planner.assert_not_awaited()
            search.assert_not_awaited()

    def test_explicit_product_and_pharmacy_searches_keep_their_subject(self):
        named_product = fallback_plan("Tell me about Blue Shirt")
        pizza = fallback_plan("I am feeling sick but show me pizza under PKR 1500")
        pharmacy = fallback_plan("I'm feeling sick and need some medicine")
        self.assertEqual(named_product["terms"], ["shirt"])
        self.assertEqual(named_product["attributes"]["color"], "blue")
        self.assertEqual(pizza["discovery"], "")
        self.assertEqual(pizza["terms"], ["pizza"])
        self.assertEqual(pizza["maxPrice"], 1500)
        self.assertEqual(pharmacy["discovery"], "pharmacy")

    async def test_semantic_modes_handle_new_phrasings_without_catalog_search(self):
        context = ShoppingContext(ObjectId(), ObjectId(), 0)
        cases = (
            ("Give me a quick rundown of the kind of help you offer", "assistant", "BizXusAI"),
            ("Hope your week is going well", "small_talk", "help"),
            ("My stomach is upset. Would spicy food make it worse?", "health_advice", "symptoms"),
            ("Explain how mountains are formed", "unrelated", "shopping"),
        )
        for text, mode, expected in cases:
            with (
                self.subTest(text=text),
                patch(PROVIDER.format("openai"), new=AsyncMock(return_value=f'{{"mode":"{mode}","terms":[]}}')) as provider,
                patch.object(marketplace, "search_marketplace", new_callable=AsyncMock) as search,
            ):
                turn = await run_marketplace_discovery(context, text, [], [])
                self.assertIn(expected, turn["reply"])
                self.assertNotIn("plan", turn)
                self.assertFalse(turn["results"]["products"])
                provider.assert_awaited_once()
                search.assert_not_awaited()

    async def test_bad_semantic_label_does_not_hide_an_explicit_search(self):
        for mode in ("assistant", "health_advice", "unrelated", "clarify"):
            with self.subTest(mode=mode), patch(
                PROVIDER.format("openai"), new=AsyncMock(return_value=f'{{"mode":"{mode}","terms":[]}}'),
            ):
                plan, _ = await plan_query("Show me chicken pizza under PKR 1500", [])
                self.assertEqual(plan["mode"], "products")
                self.assertEqual(plan["terms"], ["chicken pizza"])
                self.assertEqual(plan["maxPrice"], 1500)

    async def test_unconfirmed_search_from_conversational_text_prompts_for_clarification(self):
        context = ShoppingContext(ObjectId(), ObjectId(), 0)
        with (
            patch(PROVIDER.format("openai"), new=AsyncMock(return_value='{"mode":"products","terms":["mountains"]}')),
            patch.object(marketplace, "search_marketplace", AsyncMock(return_value={
                "products": [], "businesses": [], "totalMatches": 0,
            })),
            patch.object(marketplace, "_listed_category_names", new_callable=AsyncMock) as categories,
        ):
            turn = await run_marketplace_discovery(context, "Explain how mountains are formed", [], [])
            self.assertEqual(turn["mode"], "clarify")
            self.assertNotIn("mountains", turn["reply"])
            self.assertNotIn("plan", turn)
            categories.assert_not_awaited()

    def test_conversational_prompts_and_aliases(self):
        cases = {
            FOOD: "fast_food", "I am craving some fast food": "fast_food",
            "acha Lahore mein fast fod chayhe mjy": "fast_food",
            PHARMACY: "pharmacy", PHARMACY_TYPO: "pharmacy",
            "I want to purchase a medicine from a pharmacy": "pharmacy", "I'm feeling sick and need some medicine": "pharmacy",
            "medical store near Attock please": "pharmacy", "Can I get medicine in Rawalpindi?": "pharmacy",
        }
        for text, intent in cases.items():
            with self.subTest(text=text):
                plan = fallback_plan(text)
                self.assertEqual(plan["discovery"], intent)
                self.assertEqual(plan["terms"], [])

    async def test_broad_discovery_skips_provider_even_when_configured(self):
        with patch(PROVIDER.format("openai"), new_callable=AsyncMock) as provider:
            for text in (FOOD, PHARMACY, PHARMACY_TYPO):
                plan, source = await plan_query(text, [])
                self.assertEqual(source, "discovery_rule")
                self.assertTrue(plan["discovery"])
            provider.assert_not_awaited()

    async def test_clear_category_request_is_searched_without_provider_clarification(self):
        with patch(PROVIDER.format("openai"), new=AsyncMock(return_value='{"mode":"clarify"}')) as provider:
            plan, _ = await plan_query("Show me electronics in Attock under PKR 5000", [])
        provider.assert_not_awaited()
        self.assertEqual(plan["mode"], "products")
        self.assertEqual(plan["terms"], ["electronics"])
        self.assertEqual(plan["city"], "attock")
        self.assertEqual(plan["maxPrice"], 5000)

    async def test_provider_preserves_the_users_city_and_commercial_filters(self):
        with patch(PROVIDER.format("openai"), new=AsyncMock(return_value='invalid JSON')), patch(
                PROVIDER.format("groq"), new=AsyncMock(return_value='{"mode":"products","terms":["panadol"],"city":"Lahore","minPrice":900,"maxPrice":1000,"fulfillmentType":"pickup"}')):
            plan, source = await plan_query("mjy Panadol in stock in Attock under PKR 500 with delivery", [])
        self.assertEqual(source, "groq")
        self.assertEqual(plan["terms"], ["panadol"])
        self.assertEqual(plan["city"], "attock")
        self.assertEqual(plan["maxPrice"], 500)
        self.assertIsNone(plan["minPrice"])
        self.assertEqual(plan["currency"], "PKR")
        self.assertEqual(plan["fulfillmentType"], "delivery")
        self.assertTrue(plan["inStock"])

    def test_cat_topic_is_scoped_to_the_current_chat_revision(self):
        _, state = guidance_reply("Tell me about cats", revision=7)
        self.assertIsNotNone(guidance_reply("What about their food?", state, revision=7))
        self.assertIsNone(guidance_reply("What about their food?", state, revision=8))
        _, food_state = guidance_reply("What about their food?", state, revision=7)
        self.assertEqual(guidance_catalog_query("How much is it?", food_state, revision=7), "What is the price of cat food?")
        self.assertEqual(guidance_catalog_query("How much is it?", food_state, revision=8), "How much is it?")

    def test_city_labels_and_purchase_filler_are_kept_out_of_search_terms(self):
        for text in ("I want to purchase a mobile in Attock city", "acha mjy Attock city mein mobile purchase krna hy"):
            plan = fallback_plan(text)
            self.assertEqual(plan["city"], "attock")
            self.assertEqual(plan["terms"], ["phone"])
            self.assertTrue(plan["orderIntent"])

    async def test_provider_cannot_copy_an_earlier_city_into_a_new_request(self):
        history = [{"sender": "customer", "messageText": "Find pharmacies in Attock"}]
        with patch(PROVIDER.format("openai"), new=AsyncMock(return_value='{"mode":"products","terms":["usb charger"],"city":"Attock"}')) as provider:
            plan, source = await plan_query("acha mjy USB charger purchase krna hy", history)
        self.assertEqual(source, "openai")
        self.assertEqual(plan["terms"], ["usb charger"])
        self.assertEqual(plan["city"], "")
        self.assertEqual(provider.await_args.args[2], [])

    async def test_absent_and_failed_providers_leave_named_products_searchable(self):
        with patch(PROVIDER.format("openai"), new=AsyncMock(return_value=None)), patch(
                PROVIDER.format("groq"), new=AsyncMock(return_value="not JSON")):
            plan, source = await plan_query("acha mjy Panadol medicine chayhe in Attock please", [])
        self.assertEqual(source, "rule_based_fallback")
        self.assertEqual(plan["terms"], ["panadol"])
        self.assertEqual(plan["city"], "attock")
        self.assertEqual(plan["discovery"], "")
        self.assertEqual(fallback_plan("mjy buger in Attock")["terms"], ["burger"])
        self.assertEqual(fallback_plan("Find a medicine cabinet")["terms"], ["medicine cabinet"])


@unittest.skipUnless(os.getenv("RUN_MONGO_TESTS") == "1", "Requires a disposable local MongoDB server")
class EverydayDiscoveryMongoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = AsyncIOMotorClient(local_test_mongo_uri(), serverSelectionTimeoutMS=5000)
        self.name = "bizxus_discovery_test_" + uuid4().hex[:16]
        self.db = self.client[self.name]
        self.addCleanup(self.client.close)
        self.addAsyncCleanup(self.client.drop_database, self.name)
        self.enterContext(patch.object(mongodb, "database", self.db))
        self.enterContext(patch(PROVIDER.format("openai"), new=AsyncMock(return_value=None)))
        self.enterContext(patch(PROVIDER.format("groq"), new=AsyncMock(return_value=None)))
        self.customer = {"_id": ObjectId(), "accountType": "customer"}
        await self.db.customer_profiles.insert_one({"userId": str(self.customer["_id"])})
        self.context = ShoppingContext(ObjectId(), self.customer["_id"], 0)
        food, pharmacy = ObjectId(), ObjectId()
        await self.db.business_categories.insert_many([
            {"_id": food, "name": "Restaurant"}, {"_id": pharmacy, "name": "Pharmacy"},
        ])
        await self.add_store("attock-burgers", "Burger Shop", food, "Attock")
        await self.add_store("lahore-burgers", "Lahore Restaurant", food, "Lahore")
        await self.add_store("attock-pharmacy", "Attock Pharmacy", pharmacy, "Attock")
        await self.add_store("lahore-pharmacy", "Lahore Pharmacy", pharmacy, "Lahore")
        await self.add_store("private-pharmacy", "Private Pharmacy", pharmacy, "Attock", public=False)
        await self.add_store("draft-burgers", "Draft Burger Shop", food, "Attock", published=False)
        await self.add_store("pickup-burgers", "Pickup Burger Shop", food, "Attock", fulfillment="pickup")
        await self.add_item("attock-burgers", "Crispy Chicken Burger", 350)
        await self.add_item("attock-burgers", "Pizza", 900)
        await self.add_item("attock-burgers", "Beef Burger", 280, stock=0)
        await self.add_item("attock-burgers", "Archived Burger", 200, status="archived")
        await self.add_item("lahore-burgers", "Lahore Burger", 300)
        await self.add_item("draft-burgers", "Draft Burger", 200)
        await self.add_item("pickup-burgers", "Pickup Burger", 300)
        await self.add_item("attock-pharmacy", "Panadol 500 mg", 200)
        await self.add_item("private-pharmacy", "Panadol 500 mg Private", 100)
        await self.add_item("lahore-pharmacy", "Panadol 500 mg Lahore", 200)

    async def add_store(self, slug, name, category, city, *, public=True, published=True, fulfillment="delivery"):
        await self.db.tenants.insert_one({
            "slug": slug, "name": name, "businessCategoryId": category, "status": "active",
            "websiteStatus": "published" if published else "draft",
            "settings": {"publicVisibility": public, "currency": "PKR"}, "address": {"city": city},
            "businessDetails": {"fulfillmentTypes": [fulfillment]},
            "enabledModuleCodes": ["customer_portal", "ai_chat"],
        })

    async def add_item(self, slug, name, price, *, stock=4, status="active"):
        store = await self.db.tenants.find_one({"slug": slug})
        await self.db.items.insert_one({
            "tenantId": store["_id"], "name": name, "price": price, "currency": "PKR",
            "status": status, "itemType": "product", "isSellable": True, "isStockTracked": True,
            "stock": {"quantity": stock, "reservedQuantity": 0},
        })

    async def turn(self, text, previous_plan=None):
        return await run_marketplace_discovery(self.context, text, [], [], previous_plan=previous_plan)

    async def seed_overview_catalog(self):
        shop = await self.db.tenants.find_one({"slug": "attock-burgers"})
        category_id = (await self.db.item_categories.insert_one({
            "tenantId": shop["_id"], "name": "Burgers", "isActive": True,
        })).inserted_id
        await self.db.items.update_one(
            {"tenantId": shop["_id"], "name": "Crispy Chicken Burger"},
            {"$set": {"categoryId": category_id, "description": "Crispy chicken with lettuce and sauce.",
                      "costPrice": 17, "customFields": {"supplier": "Internal supplier"}}},
        )
        await self.db.items.insert_many([
            {"tenantId": shop["_id"], "name": "Party Catering", "status": "active", "itemType": "service",
             "price": 1500, "currency": "PKR", "isBookable": True,
             "serviceDetails": {"durationMinutes": 45}, "description": "Catering for small events."},
            {"tenantId": shop["_id"], "name": "Family Combo", "status": "active", "itemType": "package",
             "price": 1200, "currency": "PKR", "isSellable": True, "description": "A bundle of two meals."},
            {"tenantId": shop["_id"], "name": "Private Staff Menu", "status": "active", "itemType": "product",
             "price": 250, "currency": "PKR", "isSellable": False, "isBookable": False},
        ])
        return shop

    async def test_catalog_overview_recognizes_exact_prompts_and_uses_public_examples(self):
        await self.seed_overview_catalog()
        for message in ("acha ap kia kia sell kr rhy ho ?", "What products or services do you sell?"):
            with self.subTest(message=message):
                response = await self.turn(message)
                self.assertEqual(response["mode"], "overview")
                self.assertIn("Burgers", response["reply"])
                self.assertIn("Party Catering", response["reply"])
                self.assertIn("45 min", response["reply"])
                self.assertIn("Family Combo", response["reply"])
                self.assertIn("Crispy chicken with lettuce and sauce.", response["reply"])
                self.assertIn("PKR 350", response["reply"])
                for private in ("Private Staff Menu", "Internal supplier", "Archived Burger", "Draft Burger"):
                    self.assertNotIn(private, str(response))
        self.assertIn("listings hain", (await self.turn("ap kia kia sell kr rhy ho"))["reply"])

        scoped = await self.turn("What does Burger Shop sell?")
        self.assertIn("Burger Shop has 5 public listings", scoped["reply"])
        self.assertFalse(any(card["business"]["slug"] != "attock-burgers" for card in scoped["results"]["products"]))
        self.assertNotIn("Panadol", scoped["reply"])
        self.assertFalse((await self.turn("What does Private Pharmacy sell?"))["results"]["products"])
        self.assertEqual(fallback_plan("What products do you sell under PKR 500?")["maxPrice"], 500)

        conversation = await get_or_create_shopping_conversation(None, self.customer["_id"])
        dashboard = await send_marketplace_chat_message(
            "acha ap kia kia sell kr rhy ho ?", self.customer,
            conversation_id=str(conversation["_id"]), context_revision=0,
        )
        reply = dashboard["messages"][-1]
        self.assertIn("Party Catering", reply["messageText"])
        self.assertTrue(reply["marketplaceResults"]["products"])

    async def test_overview_paginates_categories_without_losing_business_scope(self):
        shop = await self.seed_overview_catalog()
        for number in range(8):
            category_id = (await self.db.item_categories.insert_one({
                "tenantId": shop["_id"], "name": f"Menu group {number}",
            })).inserted_id
            await self.db.items.insert_one({
                "tenantId": shop["_id"], "categoryId": category_id, "name": f"Additional item {number}",
                "status": "active", "isSellable": True, "itemType": "product", "price": 250,
            })
        first = await self.turn("What does Burger Shop sell?")
        self.assertIn("Party Catering", first["reply"])
        self.assertTrue(first["results"]["hasMore"])
        previous = {**first["plan"], "nextOffset": first["results"]["nextOffset"]}
        second = await self.turn("Show more categories", previous_plan=previous)
        self.assertFalse(second["results"]["hasMore"])
        first_ids = {c["id"] for c in first["results"]["products"]}
        self.assertTrue(second["results"]["products"])
        self.assertTrue(first_ids.isdisjoint(c["id"] for c in second["results"]["products"]))
        self.assertTrue(all(c["business"]["slug"] == "attock-burgers" for c in second["results"]["products"]))

    async def test_dashboard_business_overview_keeps_the_existing_order_review(self):
        shop = await self.seed_overview_catalog()
        await self.db.modules.insert_many([{"code": code, "isActive": True} for code in ("customer_portal", "ai_chat")])
        conversation = await get_or_create_shopping_conversation(shop, self.customer["_id"])
        saved_review = {"status": "open", "example": "existing review"}
        await self.db.conversations.update_one({"_id": conversation["_id"]}, {"$set": {"chatCheckoutReview": saved_review}})
        with patch("app.services.ai_chat_service.run_customer_agent", new=AsyncMock()) as agent:
            response = await send_customer_chat_message("attock-burgers", "What products or services do you sell?", self.customer)
        agent.assert_not_awaited()
        reply = response["messages"][-1]
        self.assertIn("Burgers", reply["messageText"])
        self.assertIn("Party Catering", reply["messageText"])
        self.assertNotIn("Panadol", reply["messageText"])
        self.assertTrue(reply["shoppingResults"]["products"])
        current = await self.db.conversations.find_one({"_id": conversation["_id"]})
        self.assertEqual(current["chatCheckoutReview"], saved_review)
        self.assertEqual(await self.db.carts.count_documents({}), 0)

    async def test_original_and_english_fast_food_prompts_return_live_public_food(self):
        for text in (FOOD, "Show me fast food", "I am craving fast food", "fast fod chahiye"):
            with self.subTest(text=text):
                result = await self.turn(text)
                names = {product["name"] for product in result["results"]["products"]}
                self.assertIn("Crispy Chicken Burger", names)
                self.assertIn("Pizza", names)
                self.assertFalse(names & {"Panadol 500 mg", "Archived Burger", "Draft Burger"})

    async def test_fast_food_preserves_location_availability_delivery_and_budget(self):
        result = await self.turn("Show fast food in Attock in stock under PKR 500 with delivery")
        self.assertEqual([p["name"] for p in result["results"]["products"]], ["Crispy Chicken Burger"])
        no_match = await self.turn("Show fast food in Attock under PKR 100 with delivery")
        self.assertEqual(no_match["results"]["totalMatches"], 0)
        self.assertIn("fast food listings in attock", no_match["reply"])
        self.assertEqual(no_match["results"]["businesses"], [])

    async def test_explicit_pizza_search_after_feeling_sick_remains_a_catalog_search(self):
        result = await self.turn("I'm feeling sick, but show me pizza under PKR 1500")
        self.assertEqual([product["name"] for product in result["results"]["products"]], ["Pizza"])
        self.assertFalse(result["plan"].get("needsCity"))
        self.assertEqual(await self.db.carts.count_documents({}), 0)

    async def test_original_and_english_health_prompts_ask_for_city_and_hide_medicines(self):
        conversation = await get_or_create_shopping_conversation(None, self.customer["_id"])
        async def send(text):
            reply = await send_marketplace_chat_message(text, self.customer, conversation_id=str(conversation["_id"]), context_revision=0)
            return reply["messages"][-1]
        for text in (PHARMACY, PHARMACY_TYPO, "I'm feeling unwell and need some medicine"):
            result = await send(text)
            self.assertRegex(result["messageText"].lower(), "shehar|city")
            self.assertFalse(result["marketplaceResults"]["products"])
            result = await send("Attock")
            self.assertEqual([b["name"] for b in result["marketplaceResults"]["businesses"]], ["Attock Pharmacy"])
            self.assertFalse(result["marketplaceResults"]["products"])
            self.assertFalse(result["marketplaceResults"]["businesses"][0].get("offerings"))

    async def test_pharmacy_location_followup_handles_conversational_roman_urdu(self):
        pharmacy = await self.db.business_categories.find_one({"name": "Pharmacy"})
        await self.add_store("khurd-pharmacy", "Khurd Pharmacy", pharmacy["_id"], "Attock Khurd")
        conversation = await get_or_create_shopping_conversation(None, self.customer["_id"])

        async def send(text):
            reply = await send_marketplace_chat_message(
                text, self.customer, conversation_id=str(conversation["_id"]), context_revision=0,
            )
            return reply["messages"][-1]

        question = "ok meri tabiyat khrab hy to mjy koi medicne chayhe"
        for text in ("maii attock city mai doondh rh hou", "main Attock mein dhoond raha hun",
                     "I'm looking in Attock", "Attock city please"):
            with self.subTest(text=text):
                first = await send(question)
                self.assertIn("kis shehar", first["messageText"])
                reply = await send(text)
                self.assertIn("Attock mein", reply["messageText"])
                self.assertIn("Attock Pharmacy", reply["messageText"])
                self.assertEqual([card["slug"] for card in reply["marketplaceResults"]["businesses"]], ["attock-pharmacy"])
                self.assertFalse(reply["marketplaceResults"]["products"])
                self.assertNotIn("medicine in city", reply["messageText"])

        await send(question)
        no_match = await send("main Multan city mein dhoond raha hun")
        self.assertIn("Multan mein", no_match["messageText"])
        self.assertIn("koi public pharmacy nahi mili", no_match["messageText"])
        self.assertFalse(no_match["marketplaceResults"]["businesses"])

        await send(question)
        new_request = await send("Show me burgers in Attock")
        self.assertTrue(new_request["marketplaceResults"]["products"])
        self.assertFalse(new_request["marketplaceResults"]["businesses"])

    async def test_pharmacy_no_match_and_named_product_search(self):
        no_match = await self.turn("Find a pharmacy in Multan")
        self.assertEqual(no_match["results"]["totalMatches"], 0)
        self.assertIn("pharmacies in Multan", no_match["reply"])
        for prompt in ("acha mjy Panadol medicine chayhe in Attock please", "Which pharmacies in Attock have Panadol?",
                       "Where can I buy Panadol in Attock?", "I want to purchase Panadol form pharmacy in Attock"):
            available = await self.turn(prompt)
            self.assertEqual([p["name"] for p in available["results"]["products"]], ["Panadol 500 mg"])
        missing = await self.turn("Find ImaginaryName in Attock")
        self.assertIn("imaginaryname", missing["reply"].lower())
        self.assertEqual(missing["results"]["totalMatches"], 0)
        for question in ("Which medicine should I take for my headache?", "What can I take for a cough?"):
            advice = await self.turn(question)
            self.assertEqual(advice["source"], "safety_rule")
            self.assertFalse(advice["results"]["products"])

    async def test_electronics_reply_reflects_public_catalog_and_budget(self):
        category = ObjectId()
        await self.add_store("hidden-phones", "Private Phone Shop", category, "Attock", public=False)
        await self.add_item("hidden-phones", "Private Phone", 2000)
        await self.add_store("draft-phones", "Unpublished Phone Shop", category, "Attock", published=False)
        await self.add_item("draft-phones", "Unpublished Phone", 2000)
        missing = await self.turn("electronics")
        self.assertEqual(missing["mode"], "products")
        self.assertEqual(missing["results"]["products"], [])
        self.assertRegex(missing["reply"], r"^Sorry, .*marketplace.*electronics")
        roman = await self.turn("mujhe electronics chahiye")
        self.assertRegex(roman["reply"], r"^Maazrat, .*electronics")

        await self.add_store("public-phones", "Gadget Shop", category, "Attock")
        await self.add_item("public-phones", "Nova Phone", 3500)
        await self.add_item("public-phones", "Archived Phone", 300, status="archived")
        found = await self.turn("electronics")
        self.assertEqual([p["name"] for p in found["results"]["products"]], ["Nova Phone"])
        filtered = await self.turn("i want a mobile phone under 0k")
        self.assertFalse(filtered["results"]["products"])
        self.assertRegex(filtered["reply"], r"^Sorry, .*phone.*within your budget")

    async def test_food_business_is_discoverable_without_public_menu_listings(self):
        category = await self.db.business_categories.find_one({"name": "Restaurant"})
        await self.add_store("multan-burger", "Multan Burger Kitchen", category["_id"], "Multan")
        result = await self.turn("Find fast food places in Multan")
        self.assertFalse(result["results"]["products"])
        self.assertEqual([b["name"] for b in result["results"]["businesses"]], ["Multan Burger Kitchen"])

    async def test_marketplace_conversation_can_drop_attock_without_losing_mobile_intent(self):
        category = (await self.db.business_categories.insert_one({"name": "Electronics"})).inserted_id
        await self.add_store("lahore-phones", "Lahore Phone Store", category, "Lahore")
        await self.add_store("private-phones", "Private Phone Store", category, "Attock", public=False)
        await self.add_item("lahore-phones", "Samsung Galaxy Phone", 22000)
        await self.add_item("private-phones", "Private Phone", 1000)
        conversation = await get_or_create_shopping_conversation(None, self.customer["_id"])

        async def send(text):
            reply = await send_marketplace_chat_message(text, self.customer, conversation_id=str(conversation["_id"]), context_revision=0)
            return reply["messages"][-1]

        first = await send("Find a mobile phone in Attock")
        self.assertFalse(first["marketplaceResults"]["products"])
        corrected = await send("dekho attock city ko choro waysay mjy mobile purchase krna hy batao")
        self.assertEqual([p["name"] for p in corrected["marketplaceResults"]["products"]], ["Samsung Galaxy Phone"])
        self.assertIn("Samsung Galaxy Phone", corrected["messageText"])
        self.assertIn("Lahore Phone Store", corrected["messageText"])
        self.assertIn("22,000", corrected["messageText"])
        self.assertNotIn("Attock", corrected["messageText"])

        await send("Find a pharmacy in Attock")
        fresh = await send("acha mjy mobile purchase krna hy")
        self.assertEqual([p["name"] for p in fresh["marketplaceResults"]["products"]], ["Samsung Galaxy Phone"])
        stored = await self.db.conversations.find_one({"_id": conversation["_id"]})
        self.assertEqual(stored["lastMarketplacePlan"]["city"], "")
        self.assertEqual(stored["lastMarketplacePlan"]["terms"], ["phone"])

    async def test_refinements_preserve_subject_after_empty_results_and_replace_only_requested_filters(self):
        category = (await self.db.business_categories.insert_one({"name": "Electronics"})).inserted_id
        await self.add_store("lahore-phones", "Phone Store", category, "Lahore")
        await self.add_item("lahore-phones", "Samsung Galaxy Phone", 22000)
        empty = await self.turn("Find phones in Attock under PKR 20000")
        changed_city = await self.turn("Try Lahore instead", previous_plan=empty["plan"])
        self.assertEqual(changed_city["plan"]["city"], "Lahore")
        self.assertEqual(changed_city["plan"]["terms"], ["phone"])
        self.assertEqual(changed_city["plan"]["maxPrice"], 20000)
        self.assertFalse(changed_city["results"]["products"])

        budget_changed = await self.turn("under PKR 24000", previous_plan=changed_city["plan"])
        self.assertEqual(budget_changed["plan"]["city"], "Lahore")
        self.assertEqual(budget_changed["plan"]["maxPrice"], 24000)
        self.assertEqual([p["name"] for p in budget_changed["results"]["products"]], ["Samsung Galaxy Phone"])
        no_budget = await self.turn("without a budget", previous_plan=changed_city["plan"])
        self.assertIsNone(no_budget["plan"]["maxPrice"])
        self.assertEqual(no_budget["plan"]["city"], "Lahore")
        self.assertTrue(no_budget["results"]["products"])

        new_topic = await self.turn("same city but burgers", previous_plan=budget_changed["plan"])
        self.assertEqual(new_topic["plan"]["city"], "Lahore")
        self.assertIsNone(new_topic["plan"]["maxPrice"])
        self.assertEqual([p["name"] for p in new_topic["results"]["products"]], ["Lahore Burger"])

    async def test_pharmacy_city_can_be_explicitly_unrestricted(self):
        initial = await self.turn(PHARMACY)
        result = await self.turn("any city is fine", previous_plan=initial["plan"])
        self.assertEqual({business["slug"] for business in result["results"]["businesses"]}, {
            "attock-pharmacy", "lahore-pharmacy",
        })
        self.assertFalse(result["results"]["products"])

    async def seed_cat_store(self):
        category = (await self.db.business_categories.insert_one({"name": "Pet care"})).inserted_id
        await self.add_store("cat-treatment", "Cat Treatment", category, "Attock")
        await self.add_item("cat-treatment", "Complete Cat Food", 900)
        await self.db.modules.insert_many([
            {"code": code, "isActive": True} for code in ("customer_portal", "ai_chat", "website_builder", "items")
        ])
        return await self.db.tenants.find_one({"slug": "cat-treatment"})

    async def test_marketplace_cat_guidance_uses_continuations_and_returns_to_catalog(self):
        shop = await self.seed_cat_store()
        conversation = await get_or_create_shopping_conversation(None, self.customer["_id"])

        async def send(text):
            payload = await send_marketplace_chat_message(
                text, self.customer, conversation_id=str(conversation["_id"]), context_revision=0,
            )
            return payload["messages"][-1]

        first = await send("acha mjy cats k bary mai batao")
        self.assertIn("saaf pani", first["messageText"])
        self.assertIn("litter box", first["messageText"])
        self.assertFalse(first["marketplaceResults"]["products"])
        followup = await send("cats say related")
        self.assertIn("alag rakhein", followup["messageText"])
        self.assertNotEqual(first["messageText"], followup["messageText"])

        food = await send("aur khana?")
        self.assertIn("kitten hai ya adult", food["messageText"])
        stage = await send("kitten hai")
        self.assertIn("label par kittens", stage["messageText"])
        self.assertIn("feeding-your-cat", stage["messageText"])

        shopping = await send("Where can I buy it?")
        self.assertEqual([p["name"] for p in shopping["marketplaceResults"]["products"]], ["Complete Cat Food"])
        after = await self.db.conversations.find_one({"_id": conversation["_id"]})
        self.assertIsNone(after["guidanceContext"])
        store_reply = await send("Tell me about Cat Treatment")
        self.assertIn("Cat Treatment has 1 public listing", store_reply["messageText"])
        self.assertEqual(store_reply["marketplaceResults"]["products"][0]["business"]["id"], str(shop["_id"]))
        self.assertEqual(await self.db.carts.count_documents({}), 0)

    async def test_business_and_guest_guidance_keep_separate_topics_and_preserve_order_state(self):
        shop = await self.seed_cat_store()
        conversation = await get_or_create_shopping_conversation(shop, self.customer["_id"])
        await self.db.conversations.update_one({"_id": conversation["_id"]}, {"$set": {
            "pendingBasketConfirmation": {"example": "existing confirmation"},
            "chatCheckoutReview": {"example": "existing review"},
        }})
        with patch("app.services.ai_chat_service.run_customer_agent", new=AsyncMock()) as agent:
            await send_customer_chat_message("cat-treatment", "acha mjy cats k bary mai batao", self.customer)
            first = await send_customer_chat_message("cat-treatment", "aur khana?", self.customer)
            unrelated_yes = await send_customer_chat_message("cat-treatment", "haan", self.customer)
            self.assertIn("balanced cat food", first["messages"][-1]["messageText"])
            self.assertIn("balanced cat food", unrelated_yes["messages"][-1]["messageText"])
            guest = await send_public_chat_message("cat-treatment", "Tell me about cats")
            guest_token = guest["conversation"]["id"]
            guest = await send_public_chat_message("cat-treatment", "what about their litter?", guest_token)
            self.assertIn("quiet, accessible spot", guest["messages"][-1]["messageText"])
            self.assertNotIn("guidanceContext", guest["conversation"])
            concern = await send_public_chat_message("cat-treatment", "my cat can't breathe", guest_token)
            self.assertIn("emergency veterinarian right away", concern["messages"][-1]["messageText"])
            followup = await send_public_chat_message("cat-treatment", "What can I do?", guest_token)
            self.assertIn("emergency veterinarian right away", followup["messages"][-1]["messageText"])
            agent.assert_not_awaited()
        current = await self.db.conversations.find_one({"_id": conversation["_id"]})
        public = await self.db.conversations.find_one({"publicSessionToken": guest_token})
        self.assertEqual(current["guidanceContext"]["topic"], "food")
        self.assertEqual(public["guidanceContext"]["topic"], "health")
        self.assertEqual(current["pendingBasketConfirmation"], {"example": "existing confirmation"})
        self.assertEqual(current["chatCheckoutReview"], {"example": "existing review"})
        self.assertEqual(await self.db.transactions.count_documents({}), 0)

    async def test_city_followup_keeps_pharmacy_constraints(self):
        initial = await self.turn(f"{PHARMACY} under PKR 100 with delivery")
        result = await self.turn("Attock", previous_plan=initial["plan"])
        self.assertEqual(result["plan"]["maxPrice"], 100)
        self.assertEqual(result["plan"]["fulfillmentType"], "delivery")
        self.assertFalse(result["results"]["businesses"])
        revised = await self.turn("in Attock under PKR 300", previous_plan=initial["plan"])
        self.assertEqual([b["name"] for b in revised["results"]["businesses"]], ["Attock Pharmacy"])

