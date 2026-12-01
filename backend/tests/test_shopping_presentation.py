"""Phase 5 read-only presentation and scoped catalog re-query tests."""
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId

from app.services.marketplace_ai_service import business_result, product_result, public_image
from app.services.shopping_context_service import ShoppingContext
from app.services.shopping_presentation_service import business_chat_results, shopping_presentation


def tenant(**extra):
    return {"_id": ObjectId(), "slug": "test-store", "name": "Test Store", "enabledModuleCodes": ["customer_portal", "ai_chat"], **extra}


def item(t, **extra):
    return {"_id": ObjectId(), "tenantId": t["_id"], "name": "Sample item", "status": "active", "itemType": "product", "isSellable": True, "price": 300, "currency": "PKR", "isStockTracked": True, "stock": {"quantity": 9, "reservedQuantity": 1}, **extra}


class PresentationTests(unittest.TestCase):
    def test_marketplace_empty_and_service_only(self):
        self.assertEqual(shopping_presentation(items=[], has_businesses=False)["suggestions"], [])
        suggestions = shopping_presentation(items=[{"itemType": "service"}])["suggestions"]
        self.assertIn("Show available services", suggestions)
        self.assertNotIn("Browse available products", suggestions)

    def test_category_and_actual_fulfillment(self):
        t = tenant()
        prompts = shopping_presentation(t, [item(t)], category="Restaurant", fulfillment=["pickup"], payment_options={"methods": [{"code": "cod"}]})["suggestions"]
        self.assertIn("Show me the menu", prompts)
        self.assertIn("What are the pickup options?", prompts)
        self.assertNotIn("What are the delivery options?", prompts)
        self.assertIn("What payment methods are available?", prompts)
        self.assertNotIn("Show me the menu", shopping_presentation(t, [item(t)], category="Pharmacy")["suggestions"])

    def test_disabled_or_unavailable_ordering(self):
        t = tenant()
        for i in (item(t, isSellable=False, isBookable=True), item(t, stock={"quantity": 0})):
            result = shopping_presentation(t, [i], focused=i, payment_options={"methods": [{"code": "stripe_test"}]})
            self.assertNotIn("Add one of these to my cart", result["suggestions"])
            self.assertNotIn("What payment methods are available?", result["suggestions"])
        t["enabledModuleCodes"] = ["ai_chat"]
        self.assertNotIn("How can I place an order?", shopping_presentation(t, [item(t)])["suggestions"])

    def test_focus_variants_and_cart(self):
        t = tenant()
        i = item(t, name="Blue Shirt", variants=[{"name": "Large", "price": 300, "stockQuantity": 6, "optionValues": {"Size": "L"}}])
        result = shopping_presentation(t, [i], focused=i, cart_count=1)
        self.assertIn("Blue Shirt", result["welcome"])
        self.assertIn("What variants are available?", result["suggestions"])
        self.assertIn("Add one of these to my cart", result["suggestions"])
        self.assertIn("Show my cart", result["suggestions"])
        self.assertNotIn("What payment methods are available?", result["suggestions"])

    def test_public_projection_and_image_filter(self):
        t = tenant(logo={"url": "https://example.com/logo.png", "fileId": "hidden"}, privateNotes="secret")
        i = item(t, images=[{"url": "https://example.com/item.png", "fileId": "hidden"}], costPrice=111, customFields={"private": "secret"}, unit="piece", variants=[{"name": "A", "price": 300, "stockQuantity": 6, "costPrice": 100, "optionValues": {"Size": "L"}}])
        b = business_result(t)
        card = product_result(i, b, {})
        self.assertEqual(card["imageUrl"], "https://example.com/item.png")
        self.assertTrue(card["canAddToCart"])
        for field in ("costPrice", "stockQuantity", "reservedQuantity", "fileId", "secret", "customFields"):
            self.assertNotIn(field, str(card))
        for value in ("javascript:alert(1)", "//evil.example/a", "https://user:pass@example.com/a", "/uploads/../private", "/uploads/%2e%2e/private"):
            self.assertEqual(public_image(value), "")

    def test_bookable_service_does_not_advertise_product_purchase(self):
        t = tenant(enabledModuleCodes=["customer_portal", "ai_chat", "bookings"])
        i = item(t, itemType="service", isSellable=False, isBookable=True, serviceDetails={"durationMinutes": 45})
        result = shopping_presentation(t, [i])
        self.assertIn("Show available services", result["suggestions"])
        self.assertIn("How can I request a booking?", result["suggestions"])
        self.assertNotIn("How can I place an order?", result["suggestions"])
        self.assertEqual(product_result(i, business_result(t), {})["durationMinutes"], 45)


class ScopedCardTests(unittest.IsolatedAsyncioTestCase):
    async def test_business_cards_requery_scope_and_preserve_comparison_order(self):
        t = tenant()
        a = item(t, name="A")
        b = item(t, name="B")
        other = item(tenant())
        context = ShoppingContext(ObjectId(), ObjectId(), 0, tenant=t)
        db = MagicMock()
        db.tenants.find_one = AsyncMock(return_value=t)
        db.items.find.return_value.__aiter__.return_value = [b, a]
        with patch("app.services.shopping_presentation_service.get_database", return_value=db):
            result = await business_chat_results(context, {"shoppingPresentation": {"itemIds": [str(a["_id"]), str(other["_id"]), str(b["_id"])], "comparison": True}})
        self.assertEqual([p["name"] for p in result["products"]], ["A", "B"])
        self.assertTrue(result["comparison"])
        query = db.items.find.call_args.args[0]
        self.assertEqual(query["tenantId"], t["_id"])
        self.assertEqual(query["status"], "active")
        self.assertTrue(db.tenants.find_one.call_args.args[0]["settings.publicVisibility"])

    async def test_no_cards_on_missing_or_unpublished_tenant(self):
        t = tenant()
        context = ShoppingContext(ObjectId(), ObjectId(), 0, tenant=t)
        db = MagicMock()
        db.tenants.find_one = AsyncMock(return_value=None)
        with patch("app.services.shopping_presentation_service.get_database", return_value=db):
            self.assertIsNone(await business_chat_results(context, {}))
            self.assertIsNone(await business_chat_results(context, {"shoppingPresentation": {"showBusiness": True}}))
        db.items.find.assert_not_called()

    async def test_stored_cards_are_hidden_after_visibility_revoked(self):
        from app.services.shopping_presentation_service import visible_result_snapshots
        t = tenant()
        i = item(t)
        card = product_result(i, business_result(t), {})
        history = [{"sender": "ai", "messageText": "Previous reply", "marketplaceResults": {"products": [card], "businesses": []}}]
        db = MagicMock()
        db.tenants.find.return_value.__aiter__.return_value = []
        context = ShoppingContext(ObjectId(), ObjectId(), 0)
        with patch("app.services.shopping_presentation_service.get_database", return_value=db):
            visible = await visible_result_snapshots(context, history, "marketplaceResults")
        self.assertEqual(visible[0]["messageText"], "Previous reply")
        self.assertEqual(visible[0]["marketplaceResults"]["products"], [])
        self.assertEqual(history[0]["marketplaceResults"]["products"], [card])
        db.items.find.assert_not_called()

    async def test_valid_history_refreshes_price_variants_and_stock_while_preserving_order(self):
        from app.services.shopping_presentation_service import visible_result_snapshots
        t = tenant()
        i = item(
            t,
            variants=[
                {"name": "Active Red", "price": 300, "isActive": True, "stockQuantity": 4},
                {"name": "Archived Blue", "price": 250, "isActive": False, "stockQuantity": 4},
            ],
        )
        card = product_result(i, business_result(t), {})
        history = [{"shoppingResults": {"products": [card], "businesses": [], "comparison": False}}]
        db = MagicMock()
        db.tenants.find.return_value.__aiter__.return_value = [t]
        updated_item = {
            **i,
            "price": 500,
            "variants": [
                {"name": "Active Red", "price": 500, "isActive": True, "stockQuantity": 0},
                {"name": "Archived Blue", "price": 250, "isActive": False, "stockQuantity": 4},
            ],
        }
        db.items.find.return_value.__aiter__.return_value = [updated_item]
        with patch("app.services.shopping_presentation_service.get_database", return_value=db):
            result = await visible_result_snapshots(ShoppingContext(ObjectId(), ObjectId(), 0, tenant=t), history, "shoppingResults")
        refreshed = result[0]["shoppingResults"]["products"][0]
        self.assertEqual(refreshed["price"], 500)
        self.assertEqual(refreshed["snapshotPrice"], 300)
        self.assertTrue(refreshed["priceChanged"])
        self.assertEqual([v["name"] for v in refreshed["variants"]], ["Active Red"])
        self.assertEqual(refreshed["availability"], "out_of_stock")
        self.assertFalse(refreshed["canAddToCart"])
        self.assertEqual(history[0]["shoppingResults"]["products"][0]["price"], 300)
