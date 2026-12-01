"""Phase 3 resolver, context, privacy and guarded ordering checks."""
import unittest
from unittest.mock import AsyncMock, patch

from bson import ObjectId

from app.ai.agents.orchestrator_agent import run_customer_agent
from app.ai.agents.shopping_references import resolve_shopping_references
from app.ai.agents.tools import generate_agent_response
from app.services.shopping_context_service import ShoppingContext


def product(tenant, name, price=350, **extra):
    return {"_id": ObjectId(), "tenantId": tenant["_id"], "name": name, "description": "60 ml bottle",
            "price": price, "currency": "PKR", "status": "active", "itemType": "product", "isSellable": True,
            "isStockTracked": True, "stock": {"quantity": 25, "reservedQuantity": 2},
            "costPrice": 11, "supplierNotes": "PRIVATE SUPPLIER", **extra}


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.tenant = {"_id": ObjectId(), "name": "Test pharmacy", "slug": "pharmacy"}
        self.a = product(self.tenant, "Pediatric Ibuprofen Suspension")
        self.b = product(self.tenant, "Pediatric Paracetamol Suspension", 290)
        self.items = [self.a, self.b]
        self.ctx = ShoppingContext(ObjectId(), ObjectId(), 1, self.tenant, self.a, (str(self.a["_id"]),))

    def resolve(self, text, context=None, **kwargs):
        return resolve_shopping_references(text, context or self.ctx, self.items, [], **kwargs)

    def test_focused_pronoun_price_and_roman_urdu(self):
        for query in ("What is its price?", "Is it available?", "Iski price kya hai?"):
            with self.subTest(query=query):
                result = self.resolve(query)
                self.assertEqual(result.focus_id, str(self.a["_id"]))
                self.assertEqual(result.items[0]["price"], 350)

    def test_focus_changes_on_named_product(self):
        r = self.resolve("Do you have Paracetamol?")
        self.assertEqual(r.focus_id, str(self.b["_id"]))
        self.assertTrue(r.update_context)

    def test_contextual_cart_proposal_keeps_actual_id(self):
        for text in ("Add 2 of these to my cart", "Add two of these to my cart", "Add it to cart"):
            r = self.resolve(text)
            self.assertEqual(r.focus_id, str(self.a["_id"]))
            self.assertIsNone(r.reply)
            self.assertEqual(r.items[0]["_id"], self.a["_id"])

    def test_unknown_product_does_not_use_focused_item(self):
        for text in ("Do you sell burgers?", "Add this laptop to my cart", "Do you have this laptop?"):
            r = self.resolve(text)
            self.assertFalse(r.items)
            self.assertTrue(r.offer_marketplace)
            self.assertFalse(r.update_context)

    def test_unavailable_category_and_named_product_are_clear_in_both_languages(self):
        foreign = product({"_id": ObjectId()}, "Foreign Laptop")
        archived = product(self.tenant, "Archived Phone", status="archived")
        items = [*self.items, foreign, archived]
        for query, language, subject, opening in (
            ("electronics", "english", "electronics", "Sorry,"),
            ("Do you sell electronics?", "english", "electronics", "Sorry,"),
            ("Do you have a Nova Laptop?", "english", "nova laptop", "Sorry,"),
            ("electronics milti hai?", "roman_urdu", "electronics", "Maazrat,"),
        ):
            with self.subTest(query=query):
                result = resolve_shopping_references(query, self.ctx, items, [foreign, archived], language=language)
                self.assertFalse(result.items)
                self.assertTrue(result.offer_marketplace)
                self.assertFalse(result.update_context)
                self.assertTrue(result.reply.startswith(opening))
                self.assertIn(subject, result.reply)
                self.assertIn("Test pharmacy", result.reply)

    def test_available_category_uses_the_current_stores_actual_items(self):
        phone = product(self.tenant, "Nova Phone")
        result = resolve_shopping_references("electronics", self.ctx, [*self.items, phone], [self.a, phone])
        self.assertEqual(result.items, [phone])
        self.assertIsNone(result.reply)
        roman = resolve_shopping_references("mujhe electronics chahiye", self.ctx, [*self.items, phone], [phone], language="roman_urdu")
        self.assertEqual(roman.items, [phone])
        self.assertIn("kaunsa item", roman.reply)

    def test_compare_and_ordinal_followup(self):
        r = self.resolve("Compare it with Paracetamol")
        self.assertEqual(r.comparison_ids, [str(self.a["_id"]), str(self.b["_id"])])
        self.assertIsNone(r.focus_id)
        self.assertIn("PKR 350", r.reply)
        self.assertIn("PKR 290", r.reply)
        self.assertNotIn("PRIVATE SUPPLIER", r.reply)
        ctx = ShoppingContext(self.ctx.conversation_id, self.ctx.customer_id, 2, self.tenant,
                              comparison_item_ids=tuple(r.comparison_ids))
        self.assertEqual(self.resolve("What is the second one's price?", ctx).focus_id, str(self.b["_id"]))
        self.assertEqual(self.resolve("Compare these two", ctx).comparison_ids, r.comparison_ids)
        self.assertEqual(self.resolve("Which is cheaper?", ctx).comparison_ids, r.comparison_ids)
        self.assertIn("Which product", self.resolve("Add it to my cart", ctx).reply)

    def test_missing_comparison_target_is_not_replaced_with_old_focus(self):
        r = self.resolve("Compare Paracetamol and laptop")
        self.assertFalse(r.update_context)
        self.assertIn("name two", r.reply)

    def test_multiple_exact_names_preserve_existing_multi_item_cart(self):
        r = self.resolve("Add Pediatric Ibuprofen Suspension and Pediatric Paracetamol Suspension")
        self.assertEqual(len(r.items), 2)
        self.assertIsNone(r.reply)
        self.assertFalse(r.update_context)

    def test_ambiguous_name_and_marketplace_offer(self):
        r = self.resolve("Add pediatric suspension")
        self.assertIn("Which product", r.reply)
        self.assertFalse(r.items)
        r = self.resolve("Search other shops")
        self.assertTrue(r.offer_marketplace)
        self.assertFalse(r.update_context)

    def test_detail_uses_public_projection(self):
        r = self.resolve("What is its pack size?")
        self.assertIn("60 ml bottle", r.reply)
        self.assertNotIn("PRIVATE SUPPLIER", r.reply)
        self.assertNotIn("costPrice", r.reply)

    def test_never_resolve_foreign_or_archived_product(self):
        foreign = product({"_id": ObjectId()}, "Secret Laptop")
        archived = product(self.tenant, "Archived Phone", status="archived")
        for item in (foreign, archived):
            result = resolve_shopping_references("Do you have " + item["name"], self.ctx, [*self.items, item], [item])
            self.assertFalse(result.items)
            self.assertTrue(result.offer_marketplace)

    def test_off_topic_redirect(self):
        r = self.resolve("Write Python code for me")
        self.assertFalse(r.items)
        self.assertIn("shopping", r.reply)


class OrchestratorReferenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_listed_item_out_of_stock_is_explained_without_inviting_an_order(self):
        tenant = {"_id": ObjectId(), "name": "Test shop"}
        item = product(tenant, "Nova Phone")
        item["stock"]["quantity"] = 2  # All units are already reserved.
        for language, expected in (("english", "Sorry, Nova Phone is currently out of stock."),
                                   ("roman_urdu", "Maazrat, Nova Phone abhi stock mein nahi hai.")):
            reply, source = await generate_agent_response(tenant, "Is Nova Phone available?", [], language,
                {"intent": "ask_availability"}, [], {}, [item], {"allowed": True})
            self.assertEqual(reply, expected)
            self.assertEqual(source, "live_catalog")

    async def test_comparison_is_read_only_even_with_order_words(self):
        tenant = {"_id": ObjectId(), "name": "Test shop", "slug": "shop", "categoryConfig": {}}
        a, b = product(tenant, "Blue Laptop"), product(tenant, "Red Phone", 600)
        customer = ObjectId()
        context = ShoppingContext(ObjectId(), customer, 1, tenant, a)
        conversation = {"_id": context.conversation_id, "customerUserId": customer}
        basket = AsyncMock()
        basket.tenantId = tenant["_id"]
        basket.identity.customerUserId = str(customer)
        basket.summary.return_value = {"isEmpty": True, "lines": []}
        basket.get_checkout_draft.return_value = {}
        path = "app.ai.agents.orchestrator_agent."
        with patch(path + "hydrate_tenant_category", new=AsyncMock(return_value=tenant)), \
             patch(path + "retrieve_sellable_items", new=AsyncMock(return_value=[a,b])), \
             patch(path + "retrieve_tenant_knowledge", new=AsyncMock(return_value=[])), \
             patch(path + "_run_basket_step", new_callable=AsyncMock) as step:
            result = await run_customer_agent(tenant, "Compare Blue Laptop and Red Phone before I order", [],
                shopping_context=context, conversation=conversation, basket=basket)
            step.assert_not_awaited()
            basket.set_checkout_draft.assert_not_awaited()
            self.assertEqual(result["draftOrder"], {})
            self.assertEqual(result["shoppingReference"]["comparisonIds"], [str(a["_id"]), str(b["_id"])])
            self.assertIn("PKR 600", result["reply"])
            self.assertTrue(result["shoppingPresentation"]["comparison"])
            self.assertEqual(result["shoppingPresentation"]["itemIds"], [str(a["_id"]), str(b["_id"])])
