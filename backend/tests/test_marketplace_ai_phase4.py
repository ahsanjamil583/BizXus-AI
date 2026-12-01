"""Correction Phase 4 regression tests (BXA-04, BXA-05, BXA-06, BXA-07)."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ai.agents.shopping_references import resolve_shopping_references
from app.ai.agents.tools import extract_budget_constraint, extract_numeric_quantity, rank_matching_items
import app.db.mongodb as mongodb
from app.services.ai_chat_service import send_marketplace_chat_message
from app.services.marketplace_ai_service import business_result, fallback_plan, product_result, run_marketplace_discovery, sanitize_plan
from app.services.shopping_context_service import ShoppingContext
from app.services.shopping_presentation_service import visible_result_snapshots
from tests.local_mongo import local_test_mongo_uri


class MarketplaceConstraintsAndReferenceUnitTests(unittest.TestCase):
    def test_strict_inclusive_range_currency_and_roman_urdu_budgets(self):
        strict_under = fallback_plan("Show mobile phones under PKR 50,000")
        self.assertEqual(strict_under["maxPrice"], 50000)
        self.assertTrue(strict_under["maxPriceExclusive"])
        self.assertEqual(strict_under["currency"], "PKR")

        urdu_under = fallback_plan("Mujhe 50000 se kam mobile phone chahiye")
        self.assertEqual(urdu_under["maxPrice"], 50000)
        self.assertTrue(urdu_under["maxPriceExclusive"])

        inclusive_max = fallback_plan("Phones up to PKR 50,000")
        self.assertEqual(inclusive_max["maxPrice"], 50000)
        self.assertFalse(inclusive_max["maxPriceExclusive"])

        urdu_inclusive = fallback_plan("Phones 50000 tak dikhao")
        self.assertFalse(urdu_inclusive["maxPriceExclusive"])

        min_strict = fallback_plan("Phones above 30000")
        self.assertEqual(min_strict["minPrice"], 30000)
        self.assertTrue(min_strict["minPriceExclusive"])

        range_plan = fallback_plan("Phones between 20000 and 50000")
        self.assertEqual(range_plan["minPrice"], 20000)
        self.assertEqual(range_plan["maxPrice"], 50000)
        self.assertFalse(range_plan["minPriceExclusive"])
        self.assertFalse(range_plan["maxPriceExclusive"])

        usd_plan = fallback_plan("Laptops under USD 500 with delivery")
        self.assertEqual(usd_plan["currency"], "USD")
        self.assertEqual(usd_plan["fulfillmentType"], "delivery")

        sanitized = sanitize_plan({"maxPrice": 99999, "maxPriceExclusive": False, "fulfillmentType": ""}, usd_plan)
        self.assertEqual(sanitized["maxPrice"], 500)
        self.assertTrue(sanitized["maxPriceExclusive"])
        self.assertEqual(sanitized["fulfillmentType"], "delivery")

    def test_product_result_strict_price_boundaries_fulfillment_and_public_specs(self):
        tenant_id = ObjectId()
        biz = business_result(
            {
                "_id": tenant_id,
                "slug": "gadget-hub",
                "name": "Gadget Hub",
                "enabledModuleCodes": ["ai_chat", "customer_portal"],
                "settings": {"currency": "PKR"},
                "businessDetails": {"fulfillmentTypes": ["pickup"]},
            }
        )
        phone_50k = {
            "_id": ObjectId(),
            "tenantId": tenant_id,
            "name": "Nova Phone 50",
            "price": 50000,
            "currency": "PKR",
            "isSellable": True,
            "isStockTracked": True,
            "stock": {"quantity": 10, "reservedQuantity": 0},
            "costPrice": 32000,
            "customFields": {"ram": "8GB", "supplierCode": "SECRET-SUP-99"},
        }
        self.assertIsNone(product_result(phone_50k, biz, fallback_plan("Show phones under PKR 50,000")))
        card = product_result(phone_50k, biz, fallback_plan("Show phones up to PKR 50,000"), public_custom_keys={"ram"})
        self.assertIsNotNone(card)
        self.assertEqual(card["publicSpecifications"], {"ram": "8GB"})
        self.assertNotIn("supplierCode", str(card))
        self.assertNotIn("costPrice", str(card))
        self.assertIsNone(product_result(phone_50k, biz, fallback_plan("Show phones with delivery")))
        self.assertIsNotNone(product_result(phone_50k, biz, fallback_plan("Show phones for pickup")))

    def test_conversational_references_ordinals_cheaper_specs_typos_and_quantity(self):
        tenant = {"_id": ObjectId(), "name": "Tech Mart", "slug": "tech-mart", "address": {"city": "Lahore"}}
        m1 = {
            "_id": ObjectId(), "tenantId": tenant["_id"], "name": "Galaxy Spark", "description": "8GB RAM 256GB phone",
            "price": 45000, "currency": "PKR", "status": "active", "itemType": "product", "isSellable": True,
            "isStockTracked": True, "stock": {"quantity": 8, "reservedQuantity": 0},
        }
        m2 = {
            "_id": ObjectId(), "tenantId": tenant["_id"], "name": "Pixel Nova", "description": "6GB RAM 128GB phone",
            "price": 42000, "currency": "PKR", "status": "active", "itemType": "product", "isSellable": True,
            "isStockTracked": True, "stock": {"quantity": 6, "reservedQuantity": 0},
            "variants": [
                {"name": "Black / Large", "price": 42000, "isActive": True, "stockQuantity": 4, "optionValues": {"Color": "Black", "Size": "Large"}},
                {"name": "Blue / Small", "price": 41000, "isActive": True, "stockQuantity": 4, "optionValues": {"Color": "Blue", "Size": "Small"}},
            ],
        }
        m3 = {
            "_id": ObjectId(), "tenantId": tenant["_id"], "name": "Galaxy Lite Phone", "description": "8GB RAM 128GB phone",
            "price": 38000, "currency": "PKR", "status": "active", "itemType": "product", "isSellable": True,
            "isStockTracked": True, "stock": {"quantity": 5, "reservedQuantity": 0},
        }
        items = [m1, m2, m3]
        ctx_recent = ShoppingContext(ObjectId(), ObjectId(), 1, tenant, m1, (str(m1["_id"]), str(m2["_id"]), str(m3["_id"])))

        # Compare first and third
        comp_1_3 = resolve_shopping_references("Compare the first and third products", ctx_recent, items, items)
        self.assertEqual(comp_1_3.comparison_ids, [str(m1["_id"]), str(m3["_id"])])

        # Ambiguous "Compare these two products" when 3 recent items and no comparison pair yet
        ambig = resolve_shopping_references("Compare these two products", ctx_recent, items, items)
        self.assertFalse(ambig.comparison_ids)
        self.assertIn("Which two products", ambig.reply)

        # Comparison context + cheaper one + Roman Urdu ordinal
        ctx_comp = ShoppingContext(ObjectId(), ObjectId(), 2, tenant, None, tuple(comp_1_3.comparison_ids), tuple(comp_1_3.comparison_ids))
        cheaper_q = resolve_shopping_references("Which one is cheaper?", ctx_comp, items, items)
        self.assertEqual(cheaper_q.focus_id, str(m3["_id"]))
        self.assertIn("Galaxy Lite Phone", cheaper_q.reply)

        add_cheaper = resolve_shopping_references("Add the cheaper one", ctx_comp, items, items)
        self.assertEqual(add_cheaper.focus_id, str(m3["_id"]))
        self.assertIsNone(add_cheaper.reply)

        ru_ord = resolve_shopping_references("dusre wale ki price kya hai?", ctx_recent, items, items, language="roman_urdu")
        self.assertEqual(ru_ord.focus_id, str(m2["_id"]))

        # Seller lookup
        seller = resolve_shopping_references("Which business sells this product?", ctx_recent, items, items)
        self.assertIn("Tech Mart", seller.reply)

        # Another mobile with same specs
        another = resolve_shopping_references("Do you have another Galaxy with the same specifications?", ctx_recent, items, items)
        self.assertIn("Galaxy Lite Phone", another.reply)

        # Quantity + ordinal ("Add two of the first one")
        self.assertEqual(extract_numeric_quantity("Add two of the first one"), 2)
        self.assertEqual(extract_numeric_quantity("Add 2 of the first one"), 2)
        first_order = resolve_shopping_references("Add two of the first one", ctx_recent, items, items)
        self.assertEqual(first_order.focus_id, str(m1["_id"]))
        self.assertIsNone(first_order.reply)

        # Variant match & missing combination clarification
        ctx_m2 = ShoppingContext(ObjectId(), ObjectId(), 3, tenant, m2, (str(m2["_id"]),))
        ok_var = resolve_shopping_references("black color mein large size", ctx_m2, items, items, language="roman_urdu")
        self.assertEqual(ok_var.items[0]["agentMatchedVariant"]["name"], "Black / Large")
        bad_var = resolve_shopping_references("I want this in blue color, large size", ctx_m2, items, items)
        self.assertFalse(bad_var.items)
        self.assertIn("Available options", bad_var.reply)

        # Typo tolerance asks before action
        typo_ranked = rank_matching_items("Add glaxy spak", [m1])
        self.assertTrue(typo_ranked and typo_ranked[0].get("agentFuzzyMatch"))
        typo_res = resolve_shopping_references("Add glaxy spak", ctx_recent, [m1], typo_ranked)
        self.assertFalse(typo_res.items)
        self.assertIn("Which product do you mean", typo_res.reply)


@unittest.skipUnless(os.getenv("RUN_MONGO_TESTS") == "1", "Requires a disposable local MongoDB server.")
class MarketplacePhase4MongoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db_name = f"bizxus_phase4_test_{os.getpid()}"
        self.client = AsyncIOMotorClient(local_test_mongo_uri())
        self.db = self.client[self.db_name]
        await self.client.drop_database(self.db_name)
        self._old_db = mongodb.database
        self._old_client = mongodb.client
        self._old_avail = mongodb.mongo_available
        mongodb.client = self.client
        mongodb.database = self.db
        mongodb.mongo_available = True

        await self.db.modules.insert_many([
            {"code": "customer_portal", "name": "Customer Portal", "isActive": True},
            {"code": "ai_chat", "name": "AI Chat", "isActive": True},
            {"code": "catalog", "name": "Catalog", "isActive": True},
        ])
        cat_id = ObjectId()
        await self.db.business_categories.insert_one({"_id": cat_id, "name": "Electronics", "slug": "electronics", "isActive": True})

        self.customer_id = ObjectId()
        self.customer_user = {"_id": self.customer_id, "role": "customer", "email": "buyer@example.com", "fullName": "Buyer"}
        await self.db.users.insert_one(self.customer_user)
        await self.db.customer_profiles.insert_one({"_id": ObjectId(), "userId": str(self.customer_id), "fullName": "Buyer"})

        self.tenant_delivery_id = ObjectId()
        self.tenant_pickup_id = ObjectId()
        await self.db.tenants.insert_many([
            {
                "_id": self.tenant_delivery_id, "slug": "lahore-phones", "name": "Lahore Phones",
                "status": "active", "websiteStatus": "published", "businessCategoryId": cat_id,
                "address": {"city": "Lahore"}, "settings": {"publicVisibility": True, "currency": "PKR"},
                "businessDetails": {"fulfillmentTypes": ["delivery", "pickup"]},
                "enabledModuleCodes": ["customer_portal", "ai_chat"],
            },
            {
                "_id": self.tenant_pickup_id, "slug": "pickup-depot", "name": "Pickup Depot",
                "status": "active", "websiteStatus": "published", "businessCategoryId": cat_id,
                "address": {"city": "Karachi"}, "settings": {"publicVisibility": True, "currency": "PKR"},
                "businessDetails": {"fulfillmentTypes": ["pickup"]},
                "enabledModuleCodes": ["customer_portal", "ai_chat"],
            },
        ])
        await self.db.custom_field_definitions.insert_many([
            {"tenantId": self.tenant_delivery_id, "moduleCode": "catalog", "entityType": "item", "key": "warranty_months", "label": "Warranty", "type": "text", "isActive": True, "isPublic": True},
            {"tenantId": self.tenant_delivery_id, "moduleCode": "catalog", "entityType": "item", "key": "supplier_secret", "label": "Supplier", "type": "text", "isActive": True, "isPublic": False},
        ])

    async def asyncTearDown(self):
        await self.client.drop_database(self.db_name)
        mongodb.database = self._old_db
        mongodb.client = self._old_client
        mongodb.mongo_available = self._old_avail
        self.client.close()

    async def test_large_catalog_over_150_items_strict_constraints_and_pagination(self):
        # Seed 155 items where matching targets appear past item #120 and #150.
        bulk_docs = []
        for idx in range(155):
            if idx == 135:
                bulk_docs.append({
                    "_id": ObjectId(), "tenantId": self.tenant_delivery_id, "name": "Aero Phone Z9",
                    "description": "AMOLED mobile phone", "price": 48000, "currency": "PKR",
                    "status": "active", "itemType": "product", "isSellable": True,
                    "isStockTracked": True, "stock": {"quantity": 12, "reservedQuantity": 0},
                    "costPrice": 35000,
                    "customFields": {"warranty_months": "12 months", "supplier_secret": "INTERNAL_XYZ"},
                })
            elif idx == 148:
                # Exactly 50,000 -> excluded by strict "under 50000"
                bulk_docs.append({
                    "_id": ObjectId(), "tenantId": self.tenant_delivery_id, "name": "Aero Phone Boundary 50k",
                    "description": "Mobile phone", "price": 50000, "currency": "PKR",
                    "status": "active", "itemType": "product", "isSellable": True,
                    "isStockTracked": True, "stock": {"quantity": 5, "reservedQuantity": 0},
                })
            elif idx == 152:
                bulk_docs.append({
                    "_id": ObjectId(), "tenantId": self.tenant_pickup_id, "name": "Aero Phone Pickup Only",
                    "description": "Mobile phone", "price": 46000, "currency": "PKR",
                    "status": "active", "itemType": "product", "isSellable": True,
                    "isStockTracked": True, "stock": {"quantity": 5, "reservedQuantity": 0},
                })
            else:
                bulk_docs.append({
                    "_id": ObjectId(), "tenantId": self.tenant_delivery_id, "name": f"Accessory Cable {idx:03d}",
                    "description": "USB accessory", "price": 1200 + idx, "currency": "PKR",
                    "status": "active", "itemType": "product", "isSellable": True,
                    "isStockTracked": True, "stock": {"quantity": 10, "reservedQuantity": 0},
                })
        await self.db.items.insert_many(bulk_docs)

        from app.services.shopping_context_service import get_or_create_shopping_conversation
        conv = await get_or_create_shopping_conversation(None, self.customer_id)
        conv_id = conv["_id"]

        with patch("app.services.marketplace_ai_service.generate_openai_response", new=AsyncMock(return_value=None)), \
             patch("app.services.marketplace_ai_service.generate_groq_response", new=AsyncMock(return_value=None)):
            # 1) Finds position #135 past 120-item boundary, excludes #148 (50,000 exact) on strict under 50,000, excludes #152 pickup-only when delivery required
            turn1 = await send_marketplace_chat_message(
                "Show mobile phones under PKR 50,000 with delivery and 12 months warranty",
                self.customer_user,
                conversation_id=str(conv_id),
                context_revision=0,
            )
            products1 = turn1["messages"][-1]["marketplaceResults"]["products"]
            names1 = [p["name"] for p in products1]
            self.assertEqual(names1, ["Aero Phone Z9"])
            self.assertEqual(products1[0]["publicSpecifications"], {"warranty_months": "12 months"})
            self.assertNotIn("INTERNAL_XYZ", str(turn1))
            self.assertNotIn("costPrice", str(turn1))

            # 2) Browse pagination across >120 matching cables
            turn_page1 = await send_marketplace_chat_message(
                "Find cables under PKR 2000",
                self.customer_user,
                conversation_id=str(conv_id),
                context_revision=0,
            )
            res_p1 = turn_page1["messages"][-1]["marketplaceResults"]
            self.assertEqual(len(res_p1["products"]), 8)
            self.assertTrue(res_p1["hasMore"])
            turn_page2 = await send_marketplace_chat_message(
                "Show more results",
                self.customer_user,
                conversation_id=str(conv_id),
                context_revision=0,
            )
            res_p2 = turn_page2["messages"][-1]["marketplaceResults"]
            self.assertEqual(len(res_p2["products"]), 8)
            self.assertEqual(set(p["id"] for p in res_p1["products"]) & set(p["id"] for p in res_p2["products"]), set())

            # 3) Business seller lookup
            seller_turn = await send_marketplace_chat_message(
                "Which business sells the first product?",
                self.customer_user,
                conversation_id=str(conv_id),
                context_revision=0,
            )
            self.assertIn("Lahore Phones", seller_turn["messages"][-1]["messageText"])

            # 4) Historical card refresh after price increase, variant archiving, and stockout
            target_id = ObjectId(products1[0]["id"])
            await self.db.items.update_one(
                {"_id": target_id},
                {"$set": {
                    "price": 52000,
                    "variants": [
                        {"name": "128GB Silver", "price": 52000, "isActive": True, "stockQuantity": 0},
                        {"name": "Legacy 64GB", "price": 45000, "isActive": False, "stockQuantity": 5},
                    ],
                }},
            )
            # Re-verify via visible_result_snapshots directly against updated live catalog
            refreshed_msgs = await visible_result_snapshots(
                ShoppingContext(conv_id, self.customer_id, 0),
                [turn1["messages"][-1]],
                "marketplaceResults",
            )
            refreshed_card = refreshed_msgs[0]["marketplaceResults"]["products"][0]
            self.assertEqual(refreshed_card["price"], 52000)
            self.assertEqual(refreshed_card["snapshotPrice"], 48000)
            self.assertTrue(refreshed_card["priceChanged"])
            self.assertEqual([v["name"] for v in refreshed_card["variants"]], ["128GB Silver"])
            self.assertFalse(refreshed_card["canAddToCart"])
            # Archived product is hidden completely
            await self.db.items.update_one({"_id": target_id}, {"$set": {"status": "archived"}})
            hidden_msgs = await visible_result_snapshots(
                ShoppingContext(conv_id, self.customer_id, 0),
                [turn1["messages"][-1]],
                "marketplaceResults",
            )
            self.assertEqual(hidden_msgs[0]["marketplaceResults"]["products"], [])


if __name__ == "__main__":
    unittest.main()
