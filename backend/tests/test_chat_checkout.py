"""Focused Phase 6 checkout tests; no live payment provider is invoked."""
import unittest
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId
from fastapi import HTTPException

from app.schemas.customer_portal_schema import ChatCartAddRequest, ChatCheckoutConfirmRequest, ChatCheckoutReviewRequest
from app.services import chat_checkout_service as svc


class CheckoutTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.user = {"_id": ObjectId(), "fullName": "Test Customer"}
        self.tenant = {"_id": ObjectId(), "name": "Store", "slug": "store"}
        self.item = {"_id": ObjectId(), "tenantId": self.tenant["_id"], "name": "Shirt", "price": 100,
                     "currency": "PKR", "isSellable": True, "isStockTracked": True, "stock": {"quantity": 5}}
        self.context = SimpleNamespace(revision=2, focused_item=self.item)
        self.conv = {"_id": ObjectId(), "shoppingLease": {"token": ObjectId()}, "shoppingContext": {"revision": 2}}
        self.cart = {"_id": ObjectId(), "tenantId": self.tenant["_id"], "customerUserId": self.user["_id"], "items": [{"itemId": self.item["_id"], "quantity": 2}]}
        self.lines = [{"itemId": self.item["_id"], "name": "Shirt", "quantity": 2, "unitPrice": 100., "subtotal": 200., "currency": "PKR", "stockSnapshot": {"availableQuantity": 5}}]
        self.details = {"fulfillment": {"type": "pickup", "address": {}}, "paymentMethod": "cod", "paymentLabel": "Cash on Delivery", "notes": "", "customFields": {}}
        self.db = MagicMock()
        self.db.carts.find_one = AsyncMock(return_value=self.cart)
        self.db.carts.find_one_and_update = AsyncMock(return_value=self.cart)
        self.db.carts.update_one = AsyncMock(return_value=SimpleNamespace(matched_count=1))
        self.db.conversations.find_one = AsyncMock(return_value=self.conv)
        self.db.conversations.update_one = AsyncMock(return_value=SimpleNamespace(matched_count=1))
        self.db.transactions.find_one = AsyncMock(return_value=None)
        self.enterContext(patch.object(svc, "get_database", return_value=self.db))
        self.enterContext(patch.object(svc, "locked_context", side_effect=self.lock))
        self.enterContext(patch.object(svc, "get_shopping_business", new=AsyncMock(return_value=self.tenant)))
        self.enterContext(patch.object(svc.portal, "_get_customer_profile_and_user", new=AsyncMock(return_value=({}, str(self.user["_id"])))))
        self.enterContext(patch.object(svc.portal, "after_customer_checkout", new=AsyncMock()))
        self.session = object()
        self.enterContext(patch.object(svc, "atomic_checkout", side_effect=self.run_session))
        self.validate = self.enterContext(patch.object(svc, "validate_details", new=AsyncMock(return_value=self.details)))
        self.resolve = self.enterContext(patch.object(svc, "resolve_requested_order_items", new=AsyncMock(return_value=([self.item], self.lines, 200.))))
        self.build = self.enterContext(patch.object(svc.portal, "_build_transaction_from_items", new=AsyncMock(return_value={"_id": ObjectId(), "transactionNumber": "ORD-1", "items": []})))
        self.enterContext(patch.object(svc, "save_message", new=AsyncMock()))
        self.base = {"conversationId": str(self.conv["_id"]), "contextRevision": 2}

    async def run_session(self, db, callback):
        return await callback(self.session)

    @asynccontextmanager
    async def lock(self, *args):
        yield self.tenant, self.conv, {"_id": ObjectId()}, self.context

    async def make_review(self):
        result = await svc.review_cart_order("store", ChatCheckoutReviewRequest(**self.base, fulfillment={"type":"pickup"}, paymentMethod="cod"), self.user)
        self.conv["chatCheckoutReview"] = self.db.conversations.update_one.await_args.args[1]["$set"]["chatCheckoutReview"]
        return result

    async def confirm(self, review):
        return await svc.confirm_cart_order("store", ChatCheckoutConfirmRequest(**self.base, reviewId=review["reviewId"]), self.user)

    async def test_review_is_read_only_and_customer_safe(self):
        result = await self.make_review()
        self.assertEqual(result["pricing"]["total"], 200.)
        self.assertNotIn("stockSnapshot", result["lines"][0])
        self.assertEqual(result["transactionType"], "order")
        self.build.assert_not_awaited()
        self.db.carts.update_one.assert_not_awaited()

    async def test_confirm_claims_exact_cart_and_uses_reviewed_price(self):
        review = await self.make_review()
        await self.confirm(review)
        query = self.db.carts.update_one.await_args.args[0]
        self.assertIs(self.db.carts.update_one.await_args.kwargs["session"], self.session)
        self.assertEqual(query["items"], self.cart["items"])
        self.assertEqual(query["customerUserId"], self.user["_id"])
        self.assertEqual(query["tenantId"], self.tenant["_id"])
        self.assertEqual(query["status"], "active")
        self.assertEqual(self.build.await_args.kwargs["_transaction_id"], ObjectId(review["reviewId"]))
        self.assertEqual(self.build.await_args.kwargs["_expected_subtotal"], 200.)
        self.assertEqual(self.build.await_args.kwargs["_expected_commercial_lines"], svc.commercial_lines(self.lines))

    async def test_stale_cart_does_not_create_order(self):
        review = await self.make_review()
        self.db.carts.find_one.return_value = None
        with self.assertRaises(HTTPException) as err:
            await self.confirm(review)
        self.assertEqual(err.exception.status_code, 409)
        self.build.assert_not_awaited()

    async def test_expired_review_does_not_claim_cart(self):
        review = await self.make_review()
        self.conv["chatCheckoutReview"]["expiresAt"] = datetime.now(UTC) - timedelta(seconds=1)
        with self.assertRaises(HTTPException):
            await self.confirm(review)
        self.db.carts.update_one.assert_not_awaited()

    async def test_revision_changed_does_not_claim_cart(self):
        review = await self.make_review()
        self.conv["shoppingContext"]["revision"] += 1
        with self.assertRaises(HTTPException):
            await self.confirm(review)
        self.db.carts.update_one.assert_not_awaited()

    async def test_changed_payment_config_rejected(self):
        review = await self.make_review()
        self.validate.return_value = {**self.details, "paymentLabel": "Changed"}
        with self.assertRaises(HTTPException):
            await self.confirm(review)
        self.db.carts.update_one.assert_not_awaited()

    async def test_failed_order_has_no_out_of_session_cart_restore(self):
        review = await self.make_review()
        self.build.side_effect = HTTPException(409, "Price changed")
        with self.assertRaises(HTTPException):
            await self.confirm(review)
        self.assertEqual(self.db.carts.update_one.await_count, 1)
        self.assertIs(self.db.carts.update_one.await_args.kwargs["session"], self.session)
        self.assertEqual(self.db.carts.update_one.await_args.args[1]["$set"]["status"], "checked_out")

    async def test_retry_returns_existing_owned_order(self):
        review = await self.make_review()
        self.db.transactions.find_one.return_value = {"_id": ObjectId(review["reviewId"]), "transactionNumber": "ORD-1"}
        result = await self.confirm(review)
        self.assertEqual(result["transactionNumber"], "ORD-1")
        self.build.assert_not_awaited()
        self.db.carts.update_one.assert_not_awaited()

    async def test_uncertain_commit_does_not_restore_cart_for_existing_order(self):
        review = await self.make_review()
        order = {"_id": ObjectId(review["reviewId"]), "transactionNumber": "ORD-1",
                 "transactionType": "order", "inventoryStatus": "reserved", "chatCheckout": True}
        self.db.transactions.find_one.side_effect = [None, order]
        self.build.side_effect = RuntimeError("database response lost after commit")
        with self.assertRaises(RuntimeError):
            await self.confirm(review)
        result = await self.confirm(review)
        self.assertEqual(result["transactionNumber"], "ORD-1")
        self.assertEqual(self.db.carts.update_one.await_count, 1)
        self.assertTrue(self.db.transactions.find_one.await_args.args[0]["chatCheckout"])

    async def test_incomplete_inventory_replay_cannot_claim_success(self):
        review = await self.make_review()
        self.db.transactions.find_one.return_value = {"_id": ObjectId(review["reviewId"]),
            "transactionType": "order", "inventoryOperation": "reconciliation_required"}
        with self.assertRaises(HTTPException) as error:
            await self.confirm(review)
        self.assertEqual(error.exception.status_code, 409)
        self.build.assert_not_awaited()
        self.db.carts.update_one.assert_not_awaited()

    async def test_failed_recovery_read_does_not_reactivate_uncertain_cart(self):
        review = await self.make_review()
        self.build.side_effect = RuntimeError("uncertain transaction")
        self.db.transactions.find_one.side_effect = [None, RuntimeError("database unavailable")]
        with self.assertRaises(RuntimeError):
            await self.confirm(review)
        with self.assertRaises(RuntimeError):
            await self.confirm(review)
        self.assertEqual(self.db.carts.update_one.await_count, 1)

    async def test_pending_basket_action_blocks_review(self):
        self.conv["pendingBasketConfirmation"] = {"actions": [{"kind": "add"}], "cartVersion": svc.cart_version(self.cart)}
        with self.assertRaises(HTTPException):
            await self.make_review()
        self.resolve.assert_not_awaited()

    async def test_changed_variant_rejected_at_review(self):
        self.cart["items"][0]["selectedVariantIndex"] = 2
        with self.assertRaises(HTTPException):
            await self.make_review()
        self.build.assert_not_awaited()

    async def test_add_requires_valid_focus_and_expected_price(self):
        request = ChatCartAddRequest(**self.base, itemId=str(self.item["_id"]), quantity=1, expectedUnitPrice=99)
        with patch.object(svc, "get_marketplace_item_or_404", new=AsyncMock(return_value=self.item)), patch.object(svc.portal, "add_cart_item", new=AsyncMock()) as add:
            with self.assertRaises(HTTPException):
                await svc.add_focused_cart_item("store", request, self.user)
            add.assert_not_awaited()
            self.context.focused_item = None
            with self.assertRaises(HTTPException):
                await svc.add_focused_cart_item("store", request, self.user)
            add.assert_not_awaited()

    async def test_add_uses_existing_cart_service_after_revision_invalidation(self):
        request = ChatCartAddRequest(**self.base, itemId=str(self.item["_id"]), quantity=1, expectedUnitPrice=100)
        with patch.object(svc, "get_marketplace_item_or_404", new=AsyncMock(return_value=self.item)), patch.object(svc, "save_shopping_context", new=AsyncMock()) as invalidate, patch.object(svc.portal, "add_cart_item", new=AsyncMock()) as add, patch.object(svc, "get_customer_chat_state", new=AsyncMock(return_value={"basket": {}})):
            await svc.add_focused_cart_item("store", request, self.user)
            invalidate.assert_awaited_once()
            self.assertEqual(add.await_args.args[0].quantity, 1)
            self.assertEqual(add.await_args.args[0].tenantId, str(self.tenant["_id"]))


class MarketplaceCartTests(unittest.IsolatedAsyncioTestCase):
    async def test_cart_guidance_queries_only_current_customer(self):
        from app.services.marketplace_ai_service import marketplace_cart_guidance
        from app.services.shopping_context_service import ShoppingContext
        user_id = ObjectId()
        ctx = ShoppingContext(ObjectId(), user_id, 0)
        db = MagicMock()
        db.carts.find.return_value.to_list = AsyncMock(return_value=[{"items": [{"quantity": 2}]}, {"items": [{"quantity": 3}]}])
        with patch("app.services.marketplace_ai_service.get_database", return_value=db):
            response = await marketplace_cart_guidance(ctx, "Show my cart")
            self.assertTrue(response["results"]["cartReview"])
            self.assertIn("5 item(s)", response["reply"])
            self.assertEqual(db.carts.find.call_args.args[0]["customerUserId"], user_id)
            self.assertIsNone(await marketplace_cart_guidance(ctx, "Add 2 burgers"))
            self.assertIsNone(await marketplace_cart_guidance(ctx, "Show me mobile phones"))
            db.carts.find.assert_called_once()
