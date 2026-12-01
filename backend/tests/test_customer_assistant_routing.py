"""Customer-side AI assistant: routing, conversation state and reply construction.

Covers the reported marketplace failures as a class rather than phrase by phrase:

* a Roman Urdu postposition read as a city ("k bary mein" -> city "bary")
* conversational filler surviving as a *mandatory* search token, which forced zero
  results on requests the catalog could answer
* a family alias that is ordinary vocabulary elsewhere ("tablet") matching unrelated items
* misspelled plurals of "medicine" missing the health route entirely
* a search that found nothing never considering that the words might name a business

The Mongo-backed class uses a disposable loopback database and needs no transactions.
Providers are always stubbed: these assert the deterministic behaviour the assistant must
keep when OpenAI and Groq are unavailable or return something unusable.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bson import ObjectId
from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.db.mongodb as mongodb
from app.services import marketplace_ai_service as market
from app.services.customer_guidance_service import guidance_reply
from app.services.marketplace_ai_service import (
    fallback_plan,
    run_marketplace_discovery,
    sanitize_plan,
    verify_plan_city,
)
from app.services.shopping_context_service import ShoppingContext
from tests.local_mongo import local_test_mongo_uri


def _no_providers():
    return [
        patch("app.services.marketplace_ai_service.generate_openai_response", new=AsyncMock(return_value=None)),
        patch("app.services.marketplace_ai_service.generate_groq_response", new=AsyncMock(return_value=None)),
    ]


class PlannerRoutingUnitTests(unittest.TestCase):
    """No database: the rule planner's own reading of the sentence."""

    def test_roman_urdu_about_phrase_is_not_a_city(self):
        # "k bary mein" means "about". It used to become the city "bary", so the search
        # was filtered to a place that does not exist and could only return nothing.
        plan = fallback_plan("acha mjy ab mobiles k bary mai batao mane mobile purchase krna hy")
        self.assertEqual(plan["city"], "")
        self.assertEqual(plan["terms"], ["phone"])
        self.assertTrue(plan["orderIntent"])

        for phrase in ("acha mjy cats k bary mai batao",
                       "laptop ke baray mein batao",
                       "is product ke mutaliq batao"):
            with self.subTest(phrase=phrase):
                self.assertEqual(fallback_plan(phrase)["city"], "", phrase)

    def test_filler_never_becomes_a_mandatory_search_token(self):
        cases = {
            "acha mjy ab mobiles k bary mai batao mane mobile purchase krna hy": ["phone"],
            "acha mjy mobile purchase krna hy": ["phone"],
            "maii attock city mai doondh rh hou": [],
            "ok tell me about cats services": ["cat"],
            "i am taking about medicnes": [],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(fallback_plan(text)["terms"], expected)

    def test_a_broad_roman_urdu_sell_question_is_routed_to_the_overview(self):
        # "ap kia kia sell kr rhy ho" never reaches the product planner: it is a request
        # for an overview. ("kia" is deliberately NOT treated as filler - it is also a
        # vehicle brand a customer could legitimately search for.)
        for text in ("acha ap kia kia sell kr rhy ho?", "What products or services do you sell?"):
            with self.subTest(text=text):
                self.assertEqual(market.catalog_overview_request(text), "")
        self.assertEqual(fallback_plan("Kia Sportage")["terms"], ["kia sportage"])

    def test_a_craving_names_a_category_whatever_the_word_order(self):
        # "mera dil ... kar raha hai" is an idiom for "I feel like". Stripping it as a
        # fixed contiguous phrase was word-order dependent: one "ab" in the middle left
        # "dil" behind as a mandatory search token, which no catalog can satisfy.
        for text in ("acha mera dil ab fast food khany ko kr rh hy",
                     "acha mera fast food khany ko dil kr rh hy",
                     "mera dil kr rha hai fast food khane ko",
                     "yaar ab dil chah raha hai fast food khane ko",
                     "i am craving fast food",
                     "Show me fast food"):
            with self.subTest(text=text):
                plan = fallback_plan(text)
                self.assertEqual(plan["discovery"], "fast_food", text)
                self.assertEqual(plan["terms"], [], f"a craving must not become a product term: {text}")

    def test_a_named_dish_still_narrows_a_craving(self):
        for text, expected in (("show me fast food burgers", ["burger"]),
                               ("fast food pizza chahiye", ["pizza"])):
            with self.subTest(text=text):
                self.assertEqual(fallback_plan(text)["terms"], expected)

    def test_purchase_verbs_are_not_product_words(self):
        for text in ("mjy mobile phone lena hy", "mujhe phone khareedna hai"):
            with self.subTest(text=text):
                self.assertEqual(fallback_plan(text)["terms"], ["phone"])

    def test_canonical_aliases_are_not_repeated_in_a_term(self):
        # "mobile" and "phone" both canonicalize to "phone"; the term was "phone phone",
        # which also read oddly back in the "no listings for ..." sentence.
        self.assertEqual(fallback_plan("mobile phone")["terms"], ["phone"])
        self.assertEqual(fallback_plan("mobile phones")["terms"], ["phone"])

    def test_an_explicit_city_is_still_honoured_and_not_marked_for_checking(self):
        for text in ("i want a phone in lahore", "mjy attock city mai mobile chahiye"):
            with self.subTest(text=text):
                plan = fallback_plan(text)
                self.assertIn(plan["city"].lower(), {"lahore", "attock"})
                self.assertFalse(plan["cityNeedsCheck"], "a labelled city needs no confirmation")

    def test_bare_postposition_city_is_marked_for_confirmation(self):
        plan = fallback_plan("peshawar mein mobile chahiye")
        self.assertEqual(plan["city"], "peshawar")
        self.assertTrue(plan["cityNeedsCheck"])

    def test_products_and_services_asked_together_is_not_a_services_only_search(self):
        # A substring test on "services" hid every product the customer asked about.
        self.assertEqual(fallback_plan("What products or services do you sell?")["itemType"], "")
        self.assertEqual(fallback_plan("show me services")["itemType"], "service")

    def test_misspelled_medicine_plurals_reach_the_health_route(self):
        for text in ("ok now tell me about medicnes. i am feeling fewer",
                     "i am taking about medicnes",
                     "mujhe medecines chahiye",
                     "koi medsines hain"):
            with self.subTest(text=text):
                self.assertEqual(fallback_plan(text)["discovery"], "pharmacy", text)

    def test_feeling_fewer_reads_as_a_fever_but_fewer_alone_does_not(self):
        self.assertTrue(market.UNWELL.search("i am feeling fewer"))
        self.assertFalse(market.UNWELL.search("show me fewer options"))

    def test_a_model_supplied_city_is_marked_for_confirmation(self):
        # The planner is a query parser, not a source of facts: a city only it produced
        # must be confirmed before it filters anything.
        base = fallback_plan("mujhe mobile chahiye")
        self.assertEqual(base["city"], "")
        plan = sanitize_plan({"mode": "products", "terms": ["phone"], "city": "Atlantis"}, base)
        self.assertEqual(plan["city"], "Atlantis")
        self.assertTrue(plan["cityNeedsCheck"])

    def test_a_misleading_planner_mode_cannot_erase_a_pharmacy_classification(self):
        base = fallback_plan("meri tabiyat khrab hy mjy medicne chahiye")
        self.assertEqual(base["discovery"], "pharmacy")
        plan = sanitize_plan({"mode": "clarify", "terms": [], "city": ""}, base)
        self.assertEqual(plan["discovery"], "pharmacy")
        self.assertNotEqual(plan["mode"], "clarify")

    def test_general_cat_topic_stays_out_of_shopping_and_keeps_its_state(self):
        first = guidance_reply("acha mjy cats k bary mai batao", None, revision=0)
        self.assertIsNotNone(first)
        state = first[1]
        self.assertEqual(state["topic"], "overview")
        self.assertTrue(state["roman"], "a Roman Urdu question must not be answered in English")

        follow = guidance_reply("cats say related", state, revision=0)
        self.assertIsNotNone(follow)
        food = guidance_reply("aur khana?", follow[1], revision=0)
        self.assertIsNotNone(food)
        self.assertEqual(food[1]["topic"], "food")
        kitten = guidance_reply("kitten hai", food[1], revision=0)
        self.assertIsNotNone(kitten)
        self.assertEqual(kitten[1]["stage"], "kitten")

        # "Where can I buy it?" leaves guidance and resolves the reference first.
        self.assertIsNone(guidance_reply("Where can I buy it?", kitten[1], revision=0))
        self.assertEqual(
            market.guidance_catalog_query("Where can I buy it?", kitten[1], revision=0),
            "Is cat food available?",
        )

    def test_health_guidance_refuses_dosage_and_diagnosis(self):
        reply, _ = guidance_reply("meri billi ki tabiyat kharab hai konsi dawa doon", None, revision=0)
        self.assertNotIn("mg", reply.lower())
        self.assertTrue(
            "vet" in reply.lower(),
            "a symptom or dose question must be sent to a qualified professional",
        )


@unittest.skipUnless(os.getenv("RUN_MONGO_TESTS") == "1", "Requires a disposable local MongoDB server.")
class CustomerAssistantMongoTests(unittest.IsolatedAsyncioTestCase):
    """Retrieval, conversation state and replies against a disposable public catalog."""

    async def asyncSetUp(self):
        self.db_name = f"bizxus_assistant_test_{os.getpid()}_{ObjectId()}"
        self.client = AsyncIOMotorClient(local_test_mongo_uri())
        self.db = self.client[self.db_name]
        self._old = (mongodb.database, mongodb.client, mongodb.mongo_available)
        mongodb.client, mongodb.database, mongodb.mongo_available = self.client, self.db, True

        await self.db.modules.insert_many([
            {"code": "customer_portal", "name": "Customer Portal", "isActive": True},
            {"code": "ai_chat", "name": "AI Chat", "isActive": True},
            {"code": "items", "name": "Items", "isActive": True},
        ])
        self.cats = {}
        for label in ("Pharmacy", "Mobile Shop", "Veterinary", "Fast Food", "Clothing"):
            self.cats[label] = ObjectId()
            await self.db.business_categories.insert_one(
                {"_id": self.cats[label], "name": label, "slug": label.lower().replace(" ", "-"), "isActive": True})

        self.tenants = {}
        for name, slug, city, label in (
            ("Mobication", "mobication", "Attock", "Mobile Shop"),
            ("City Pharmacy", "city-pharmacy", "Attock", "Pharmacy"),
            ("Lahore Medics", "lahore-medics", "Lahore", "Pharmacy"),
            ("Cat Treatment", "cat-treatment", "Rawalpindi", "Veterinary"),
            ("Burger Hub", "burger-hub", "Attock", "Fast Food"),
            ("Elegance Threads", "elegance-threads", "Attock", "Clothing"),
        ):
            doc = {
                "_id": ObjectId(), "name": name, "slug": slug, "description": f"{label} business",
                "status": "active", "websiteStatus": "published",
                "settings": {"publicVisibility": True, "currency": "PKR"},
                "enabledModuleCodes": ["customer_portal", "items", "ai_chat"],
                "businessCategoryId": self.cats[label], "address": {"city": city},
                "businessDetails": {"fulfillmentTypes": ["delivery", "pickup"]},
                "ownerUserId": ObjectId(),
            }
            self.tenants[name] = doc
            await self.db.tenants.insert_one(doc)

        # A registered but NOT publicly discoverable business, to prove visibility holds.
        self.hidden = {
            "_id": ObjectId(), "name": "Secret Phones", "slug": "secret-phones",
            "description": "unpublished phone shop", "status": "active",
            "websiteStatus": "unpublished", "settings": {"publicVisibility": False},
            "enabledModuleCodes": ["customer_portal", "items"],
            "businessCategoryId": self.cats["Mobile Shop"], "address": {"city": "Attock"},
            "ownerUserId": ObjectId(),
        }
        await self.db.tenants.insert_one(self.hidden)

        self.phone_cat = ObjectId()
        self.food_cat = ObjectId()
        await self.db.item_categories.insert_many([
            {"_id": self.phone_cat, "tenantId": self.tenants["Mobication"]["_id"],
             "name": "Mobile Phones", "slug": "mobile-phones", "isActive": True},
            {"_id": self.food_cat, "tenantId": self.tenants["Burger Hub"]["_id"],
             "name": "Fast Food", "slug": "fast-food", "isActive": True},
        ])

        def item(shop, name, price, *, kind="product", desc="", tags=(), cat=None, **extra):
            row = {
                "_id": ObjectId(), "tenantId": self.tenants[shop]["_id"] if shop in self.tenants else self.hidden["_id"],
                "name": name, "description": desc, "tags": list(tags), "itemType": kind,
                "price": price, "currency": "PKR", "isSellable": kind != "service",
                "isBookable": kind == "service", "isStockTracked": True,
                "stock": {"quantity": 10, "reservedQuantity": 0}, "variants": [],
                "categoryId": cat, "status": "active", "images": [], "customFields": {},
            }
            row.update(extra)
            return row

        # Public specifications the owner chose to publish; private ones must stay hidden.
        await self.db.custom_field_definitions.insert_many([
            {"tenantId": self.tenants["Mobication"]["_id"], "moduleCode": "items", "entityType": "item",
             "key": "ram", "label": "RAM", "type": "text", "isActive": True, "isPublic": True},
            {"tenantId": self.tenants["Mobication"]["_id"], "moduleCode": "items", "entityType": "item",
             "key": "storage", "label": "Storage", "type": "text", "isActive": True, "isPublic": True},
            {"tenantId": self.tenants["Mobication"]["_id"], "moduleCode": "items", "entityType": "item",
             "key": "supplier_cost", "label": "Supplier", "type": "text", "isActive": True, "isPublic": False},
        ])
        await self.db.items.insert_many([
            item("Mobication", "Infinix Hot 40i", 23999, desc="Android smartphone", tags=["phone"], cat=self.phone_cat,
                 customFields={"ram": "8GB", "storage": "256GB", "supplier_cost": "19000"}),
            item("Mobication", "Samsung Galaxy A15", 54999, desc="Android mobile phone", tags=["phone"], cat=self.phone_cat,
                 customFields={"ram": "6GB", "storage": "128GB", "supplier_cost": "47000"}),
            item("Mobication", "Redmi Note 13", 44999, desc="Smartphone AMOLED", tags=["mobile"], cat=self.phone_cat,
                 customFields={"ram": "8GB", "storage": "256GB"}),
            item("City Pharmacy", "Panadol Extra 20s", 180, desc="Paracetamol tablets", tags=["medicine"]),
            item("City Pharmacy", "Vitamin C 500mg", 650, desc="Supplement tablets", tags=["medicine"]),
            item("Lahore Medics", "Brufen 400mg", 220, desc="Ibuprofen tablets", tags=["medicine"]),
            item("Cat Treatment", "Cat Food Chicken 1kg", 1800, desc="Adult cat food", tags=["cat", "food"]),
            item("Cat Treatment", "Cat Litter 5kg", 1200, desc="Clumping cat litter", tags=["cat"]),
            item("Cat Treatment", "Kitten Milk Replacer", 900, desc="For kittens", tags=["cat"]),
            item("Burger Hub", "Zinger Burger", 520, desc="Crispy chicken burger", tags=["burger"], cat=self.food_cat),
            item("Burger Hub", "Loaded Fries", 380, desc="Fries with cheese", tags=["fries"], cat=self.food_cat),
            item("Elegance Threads", "Kurta Blue Large", 2500, desc="Cotton kurta", tags=["kurta"]),
            # Must never be returned to a customer.
            item("Mobication", "ARCHIVED iPhone 15", 399999, desc="archived phone", status="archived"),
            item("Mobication", "Internal Test Phone", 1, desc="internal phone", isSellable=False, isBookable=False),
            item("Secret Phones", "Hidden Pixel 9", 150000, desc="unpublished phone", tags=["phone"]),
        ])

        self.customer_id = ObjectId()
        self.ctx = ShoppingContext(ObjectId(), self.customer_id, 0)

    async def asyncTearDown(self):
        await self.client.drop_database(self.db_name)
        mongodb.database, mongodb.client, mongodb.mongo_available = self._old
        self.client.close()

    async def _say(self, text, *, previous_plan=None, guidance=None, previous=(), history=()):
        patches = _no_providers()
        for item in patches:
            item.start()
        try:
            return await run_marketplace_discovery(
                self.ctx, text, list(history), list(previous),
                previous_plan=previous_plan, guidance_context=guidance,
            )
        finally:
            for item in patches:
                item.stop()

    def _names(self, turn):
        return {row["name"] for row in turn["results"]["products"]}

    # ---------------------------------------------------------------- reported cases --

    async def test_buy_a_mobile_in_roman_urdu_returns_phones_not_zero(self):
        turn = await self._say("acha mjy ab mobiles k bary mai batao mane mobile purchase krna hy")
        names = self._names(turn)
        self.assertTrue(names, "the reported sentence returned nothing at all")
        self.assertIn("Infinix Hot 40i", names)
        self.assertEqual(turn["plan"]["city"], "", "no location may be invented")
        # Informational/intent wording must not imply a cart change.
        self.assertIn("koi tabdeeli nahi hui", turn["reply"])

    async def test_a_new_topic_does_not_inherit_the_earlier_city(self):
        first = await self._say("ok meri tabiyat khrab hy to mjy koi medicne chayhe")
        self.assertTrue(first["plan"]["needsCity"])
        second = await self._say("maii attock city mai doondh rh hou", previous_plan=first["plan"])
        self.assertEqual(second["plan"]["city"], "Attock")
        self.assertEqual({row["name"] for row in second["results"]["businesses"]}, {"City Pharmacy"})

        third = await self._say("acha mjy mobile purchase krna hy", previous_plan=second["plan"])
        self.assertEqual(third["plan"]["city"], "", "Attock must not follow a new phone search")
        self.assertIn("Infinix Hot 40i", self._names(third))

    async def test_dropping_a_city_keeps_the_product_subject(self):
        first = await self._say("mjy attock mein mobile chahiye")
        self.assertEqual(first["plan"]["city"], "attock")
        second = await self._say(
            "dekho attock city ko choro waysay mjy mobile purchase krna hy batao",
            previous_plan=first["plan"])
        self.assertEqual(second["plan"]["city"], "")
        self.assertEqual(second["plan"]["terms"], ["phone"])
        self.assertIn("Infinix Hot 40i", self._names(second))

    async def test_a_pending_pharmacy_search_consumes_the_city_answer_in_roman_urdu(self):
        first = await self._say("ok meri tabiyat khrab hy to mjy koi medicne chayhe")
        self.assertEqual(first["plan"]["discovery"], "pharmacy")
        self.assertIn("shehar", first["reply"], "a Roman Urdu turn must be answered in Roman Urdu")
        second = await self._say("maii attock city mai doondh rh hou", previous_plan=first["plan"])
        self.assertEqual(second["plan"]["discovery"], "pharmacy", "the pharmacy topic was lost")
        self.assertEqual({row["name"] for row in second["results"]["businesses"]}, {"City Pharmacy"})
        self.assertNotIn("Lahore Medics", [row["name"] for row in second["results"]["businesses"]])

    async def test_english_medicine_typos_get_one_focused_question_and_safe_guidance(self):
        turn = await self._say("ok now tell me about medicnes. i am feeling fewer")
        self.assertEqual(turn["plan"]["discovery"], "pharmacy")
        self.assertEqual(turn["mode"], "clarify")
        reply = turn["reply"].lower()
        self.assertIn("pharmacist", reply, "health concerns need a qualified professional")
        self.assertIn("pharmacy", reply)
        self.assertTrue("particular product" in reply or "available" in reply)
        # No diagnosis, no dose, no named medicine.
        for forbidden in ("mg", "tablet", "panadol", "brufen", "take two"):
            self.assertNotIn(forbidden, reply)
        self.assertFalse(turn["results"]["products"])

        follow = await self._say("i am taking about medicnes", previous_plan=turn["plan"])
        self.assertEqual(follow["plan"]["discovery"], "pharmacy", "the health topic must survive")
        self.assertNotIn("product, service or business", follow["reply"])

    async def test_a_named_business_with_no_services_is_explained_from_the_catalog(self):
        turn = await self._say("ok tell me about cats services")
        reply = turn["reply"]
        self.assertIn("Cat Treatment", reply)
        self.assertIn("no services listed", reply)
        self.assertIn("3 public products", reply, "the count must come from the catalog")
        self.assertEqual(turn["mode"], "clarify", "one focused question, not a guess")

    async def test_a_broad_overview_summarises_real_categories_in_both_languages(self):
        for text, marker in (("What products or services do you sell?", "public listings"),
                             ("acha ap kia kia sell kr rhy ho?", "public listings")):
            with self.subTest(text=text):
                turn = await self._say(text)
                self.assertEqual(turn["mode"], "overview")
                self.assertEqual(turn["source"], "live_catalog")
                self.assertIn(marker, turn["reply"])
                self.assertIn("Mobile Phones", turn["reply"])

    async def test_a_family_word_does_not_match_unrelated_items(self):
        turn = await self._say("electronics")
        names = self._names(turn)
        self.assertTrue(names)
        # "Ibuprofen tablets" contains an electronics alias and used to be returned here.
        for wrong in ("Brufen 400mg", "Panadol Extra 20s", "Vitamin C 500mg", "Kurta Blue Large"):
            self.assertNotIn(wrong, names, f"{wrong} is not electronics")
        self.assertIn("Infinix Hot 40i", names)

    async def test_fast_food_is_a_broad_discovery_request(self):
        for text in ("acha mera fast food khany ko dil kr rh hy", "Show me fast food"):
            with self.subTest(text=text):
                turn = await self._say(text)
                self.assertEqual(turn["plan"]["discovery"], "fast_food")
                self.assertTrue(self._names(turn) & {"Zinger Burger", "Loaded Fries"})

    async def test_the_reported_craving_finds_the_fast_food_business_and_describes_it(self):
        turn = await self._say("acha mera dil ab fast food khany ko kr rh hy")
        reply = turn["reply"]
        self.assertTrue(self._names(turn), "the reported live turn returned nothing")
        self.assertNotIn("nahi mili", reply, "it still claimed there were no listings")
        # Identifies the business, with its category and city taken from the record.
        self.assertIn("Burger Hub", reply)
        self.assertIn("Fast Food", reply)
        self.assertIn("Attock", reply)
        # Lists real offerings with real prices.
        self.assertIn("Zinger Burger", reply)
        self.assertIn("PKR 520", reply)
        # Ends with one follow-up question.
        self.assertTrue(reply.rstrip().endswith("?"), reply[-120:])

    async def test_a_product_search_lists_specifications_and_asks_a_follow_up(self):
        turn = await self._say("mujhe mobile phone chahiye")
        reply = turn["reply"]
        self.assertIn("Mobication", reply)
        self.assertIn("Infinix Hot 40i", reply)
        self.assertIn("ram: 8GB", reply, "public specifications must be shown")
        self.assertIn("storage", reply)
        self.assertTrue(reply.rstrip().endswith("?"))
        # Grounded only: nothing invented about the shop or the stock.
        self.assertNotIn("Secret Phones", reply)
        self.assertNotIn("ARCHIVED", reply)
        # A field the owner did not publish must never reach the customer.
        self.assertNotIn("supplier", reply.lower())
        self.assertNotIn("19000", reply)

    async def test_the_follow_up_is_drawn_from_the_results(self):
        wide = await self._say("mujhe mobile phone chahiye")
        self.assertIn("budget", wide["reply"].lower(),
                      "a wide price spread with no budget set should ask about budget")
        narrow = await self._say("under PKR 24000", previous_plan=wide["plan"])
        self.assertNotIn("budget kitna", narrow["reply"],
                         "it must not ask for a budget the customer just gave")

    async def test_a_short_english_refinement_keeps_the_conversation_language(self):
        first = await self._say("mjy mobile phone chahiye")
        self.assertTrue(first["plan"]["roman"])
        self.assertIn("listings hain", first["reply"], "a Roman Urdu request is answered in Roman Urdu")
        refined = await self._say("under PKR 30000", previous_plan=first["plan"])
        self.assertIn("listings hain", refined["reply"],
                      "an English price edit must not flip the conversation to English")

    async def test_a_service_listing_shows_its_duration_rather_than_stock(self):
        # Category-agnostic: the same reply builder describes a bookable service by what
        # matters for one, without any per-category branch.
        await self.db.items.insert_one({
            "_id": ObjectId(), "tenantId": self.tenants["Cat Treatment"]["_id"],
            "name": "Cat Grooming Session", "description": "Full groom", "tags": ["grooming"],
            "itemType": "service", "price": 2500, "currency": "PKR", "isSellable": False,
            "isBookable": True, "isStockTracked": False, "stock": {}, "variants": [],
            "categoryId": None, "status": "active", "images": [], "customFields": {},
            "serviceDetails": {"durationMinutes": 45},
        })
        turn = await self._say("cat grooming")
        reply = turn["reply"]
        self.assertIn("Cat Grooming Session", reply)
        self.assertIn("45 min", reply)
        self.assertNotIn("in stock", reply)

    async def test_fast_food_keeps_an_explicit_city_filter(self):
        turn = await self._say("fast food in lahore")
        self.assertEqual(turn["plan"]["city"], "lahore")
        self.assertFalse(turn["results"]["products"], "Burger Hub is in Attock, not Lahore")

    # -------------------------------------------------------- state, edits, isolation --

    async def test_a_failed_search_can_be_corrected_by_city_then_budget(self):
        first = await self._say("mjy attock mein mobile chahiye")
        self.assertIn("Infinix Hot 40i", self._names(first))

        moved = await self._say("Try Lahore instead", previous_plan=first["plan"])
        self.assertEqual(moved["plan"]["city"], "Lahore")
        self.assertEqual(moved["plan"]["terms"], ["phone"], "the subject must survive a zero-result turn")
        self.assertFalse(moved["results"]["products"])

        budget = await self._say("under PKR 24,000", previous_plan=moved["plan"])
        self.assertEqual(budget["plan"]["maxPrice"], 24000)
        self.assertEqual(budget["plan"]["terms"], ["phone"])

        cleared = await self._say("without a budget", previous_plan=budget["plan"])
        self.assertIsNone(cleared["plan"]["maxPrice"])
        self.assertEqual(cleared["plan"]["terms"], ["phone"])

        anywhere = await self._say("any city is fine", previous_plan=cleared["plan"])
        self.assertEqual(anywhere["plan"]["city"], "")
        self.assertIn("Infinix Hot 40i", self._names(anywhere))

    async def test_an_unverifiable_city_is_dropped_instead_of_filtering_everything_out(self):
        plan = await verify_plan_city({"city": "Atlantis", "cityNeedsCheck": True})
        self.assertEqual(plan["city"], "")
        self.assertEqual(plan["droppedCity"], "Atlantis")

        kept = await verify_plan_city({"city": "Attock", "cityNeedsCheck": True})
        self.assertEqual(kept["city"], "Attock")

    async def test_a_model_invented_city_cannot_filter_the_search(self):
        with patch("app.services.marketplace_ai_service.generate_openai_response",
                   new=AsyncMock(return_value=None)), \
             patch("app.services.marketplace_ai_service.generate_groq_response",
                   new=AsyncMock(return_value='{"mode":"products","terms":["phone"],"city":"Atlantis"}')):
            turn = await run_marketplace_discovery(self.ctx, "i want to buy a phone", [], [])
        self.assertEqual(turn["plan"]["city"], "", "a city only the model produced must not survive")
        self.assertIn("Infinix Hot 40i", self._names(turn))

    async def test_an_unavailable_provider_leaves_the_rule_planner_sufficient(self):
        # Both providers return nothing, as they do when no key is configured.
        turn = await self._say("mujhe redmi chahiye")
        self.assertIn("Redmi Note 13", self._names(turn))
        self.assertEqual(turn["source"], "rule_based_fallback")

    async def test_unusable_provider_output_falls_back_instead_of_derailing(self):
        for payload in ("not json at all", "```json {broken", '["wrong", "shape"]', '{"mode":"unrelated"}'):
            with self.subTest(payload=payload):
                with patch("app.services.marketplace_ai_service.generate_openai_response",
                           new=AsyncMock(return_value=None)), \
                     patch("app.services.marketplace_ai_service.generate_groq_response",
                           new=AsyncMock(return_value=payload)):
                    turn = await run_marketplace_discovery(self.ctx, "mujhe redmi chahiye", [], [])
                self.assertIn("Redmi Note 13", self._names(turn),
                              f"unusable planner output must not lose the request: {payload}")

    async def test_a_misleading_planner_classification_cannot_blank_a_clear_request(self):
        # The reported symptom: a provider answered "clarify" for a request the rule
        # planner had already read correctly, and the backend then asked the customer
        # to name a product they had just named.
        with patch("app.services.marketplace_ai_service.generate_openai_response",
                   new=AsyncMock(return_value=None)), \
             patch("app.services.marketplace_ai_service.generate_groq_response",
                   new=AsyncMock(return_value='{"mode":"clarify","terms":[],"city":""}')):
            turn = await run_marketplace_discovery(self.ctx, "acha mjy mobile purchase krna hy", [], [])
        self.assertIn("Infinix Hot 40i", self._names(turn))
        self.assertNotIn("What product, service or business are you looking for?", turn["reply"])

    async def test_a_genuine_no_match_says_so_and_suggests_only_listed_categories(self):
        turn = await self._say("mjy helicopter chahiye")
        self.assertFalse(turn["results"]["products"])
        self.assertIn("helicopter", turn["reply"])
        listed = await market._listed_category_names()
        for name in listed:
            self.assertIn(name, turn["reply"])
        self.assertNotIn("Secret", turn["reply"])

    async def test_private_archived_and_unpublished_listings_never_surface(self):
        for text in ("mobile phone", "electronics", "iphone", "pixel"):
            with self.subTest(text=text):
                turn = await self._say(text)
                names = self._names(turn)
                self.assertNotIn("ARCHIVED iPhone 15", names)
                self.assertNotIn("Internal Test Phone", names)
                self.assertNotIn("Hidden Pixel 9", names)
                for row in turn["results"]["products"]:
                    self.assertNotIn("costPrice", row)
                    self.assertNotIn("Secret Phones", row["business"]["name"])

    async def test_marketplace_results_are_scoped_to_published_businesses_only(self):
        turn = await self._say("phone")
        shops = {row["business"]["name"] for row in turn["results"]["products"]}
        self.assertTrue(shops)
        self.assertNotIn("Secret Phones", shops)

    async def test_an_informational_turn_writes_no_cart_or_order(self):
        before = (await self.db.carts.count_documents({}), await self.db.transactions.count_documents({}))
        for text in ("acha mjy ab mobiles k bary mai batao mane mobile purchase krna hy",
                     "i want to buy a phone",
                     "electronics",
                     "ok tell me about cats services",
                     "What products or services do you sell?"):
            await self._say(text)
        after = (await self.db.carts.count_documents({}), await self.db.transactions.count_documents({}))
        self.assertEqual(before, after, "marketplace discovery must stay read-only")

    async def test_marketplace_scope_cannot_run_tenant_or_basket_tools(self):
        # The BXA read-only marketplace boundary: no cart write is reachable from here.
        for tool in ("business_catalog", "business_knowledge", "basket", "order_draft", "focused_product"):
            with self.subTest(tool=tool):
                with self.assertRaises(HTTPException):
                    self.ctx.require(tool)
        self.ctx.require("marketplace_catalog")


if __name__ == "__main__":
    unittest.main()
