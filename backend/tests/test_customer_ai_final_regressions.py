"""Final customer AI integration regressions: no network or real payments."""
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId
from fastapi import HTTPException

from app.services import ai_chat_service as chat
from app.services import customer_portal_service as portal
from app.services import payment_service as payments
from app.services import stripe_checkout_service as stripe


class FinalCustomerAIRegressions(IsolatedAsyncioTestCase):
    async def test_completed_draft_order_survives_chat_cleanup_failure(self):
        user = {"_id": ObjectId()}
        tenant = {"_id": ObjectId()}
        order = {"_id": ObjectId(), "transactionNumber": "ORD-1", "transactionType": "order", "inventoryStatus": "reserved"}
        payload = SimpleNamespace(conversationId=str(ObjectId()), contextRevision=1, items=[],
                                  paymentMethod="cod", transactionType="order", fulfillment={}, notes="", customFields={})
        db = MagicMock()
        db.carts.find_one = AsyncMock(return_value=None)
        db.carts.insert_one = AsyncMock()

        async def atomic_checkout(_, callback):
            return await callback(object())

        with patch.object(portal, "atomic_checkout", side_effect=atomic_checkout), \
             patch.object(portal, "after_customer_checkout", new=AsyncMock()), \
             patch.object(portal, "get_database", return_value=db), \
             patch.object(portal, "_get_customer_profile_and_user", new=AsyncMock(return_value=({}, str(user["_id"])))), \
             patch.object(portal, "_get_marketplace_tenant_or_404", new=AsyncMock(return_value=tenant)), \
             patch.object(portal, "_claim_conversation_draft", new=AsyncMock()), \
             patch.object(portal, "claim_order_submission", new=AsyncMock()), \
             patch.object(portal, "_build_transaction_from_items", new=AsyncMock(return_value=order)) as build, \
             patch.object(portal, "clear_customer_conversation_draft", new=AsyncMock(side_effect=RuntimeError("chat write failed"))):
            with self.assertLogs(portal.logger, level="ERROR"):
                result = await portal.confirm_customer_draft_order("shop", payload, user)
        self.assertEqual(result["transactionNumber"], "ORD-1")
        build.assert_awaited_once()

    async def test_post_order_cleanup_cannot_erase_new_draft(self):
        user = {"_id": ObjectId()}
        tenant = {"_id": ObjectId()}
        conversation = {"_id": ObjectId(), "pendingOrderDraft": {"items": ["new draft"]}}
        db = MagicMock()
        db.conversations.find_one = AsyncMock(return_value=conversation)
        db.conversations.update_one = AsyncMock()
        with patch.object(chat, "get_database", return_value=db), \
             patch.object(chat, "get_marketplace_tenant_or_404", new=AsyncMock(return_value=tenant)), \
             patch.object(chat, "save_message", new=AsyncMock()):
            await chat.clear_customer_conversation_draft("shop", str(conversation["_id"]), user, {"transactionNumber": "ORD-1"})
        query, update = db.conversations.update_one.await_args.args
        self.assertEqual(query["pendingOrderDraft"], {})
        self.assertNotIn("pendingOrderDraft", update["$set"])

    async def test_incomplete_chat_inventory_blocks_stripe_before_provider_call(self):
        order = {"_id": ObjectId(), "tenantId": ObjectId(), "transactionType": "order", "status": "pending", "chatCheckout": True}
        @asynccontextmanager
        async def lease(*args):
            yield order
        with patch.object(stripe, "require_test_configuration"), \
             patch.object(stripe, "get_database", return_value=MagicMock()), \
             patch.object(stripe, "authorize", new=AsyncMock(return_value=order)), \
             patch.object(payments, "get_customer_payment_options_for_tenant", new=AsyncMock(return_value={})), \
             patch.object(payments, "normalize_customer_payment_preference"), \
             patch.object(stripe, "order_lease", side_effect=lease), \
             patch.object(payments, "_calculate_payment_summary", new=AsyncMock()) as summary:
            with self.assertRaises(HTTPException) as exc:
                await stripe.create_checkout(str(order["_id"]), user={"_id": ObjectId()})
        self.assertEqual(exc.exception.status_code, 409)
        summary.assert_not_awaited()
