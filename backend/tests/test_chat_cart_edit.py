"""The customer chat panel edits the real cart, not a model-generated draft."""
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bson import ObjectId
from fastapi import HTTPException

from app.services import customer_portal_service as service


class ChatCartEditTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.user_id, self.tenant_id, self.cart_id = ObjectId(), ObjectId(), ObjectId()
        self.product_id = ObjectId()
        self.cart = {"_id": self.cart_id, "tenantId": self.tenant_id, "customerUserId": self.user_id, "status": "active", "items": [
            {"itemId": self.product_id, "lineId": "red", "quantity": 2},
            {"itemId": self.product_id, "lineId": "blue", "quantity": 1},
        ]}
        self.context = {"mode": "product", "focusedItemId": str(self.product_id), "revision": 3}
        self.conversation = {"_id": ObjectId(), "tenantId": self.tenant_id, "customerUserId": self.user_id,
            "shoppingContext": self.context, "pendingOrderDraft": {"items": [{"itemId": str(self.product_id)}]},
            "pendingBasketConfirmation": {"actions": [{"kind": "add"}]}}
        self.events = []
        self.db = SimpleNamespace(carts=SimpleNamespace(
            find=Mock(return_value=SimpleNamespace(to_list=AsyncMock(return_value=[self.cart]))),
            find_one=AsyncMock(return_value=self.cart), update_one=AsyncMock(side_effect=self.write), update_many=AsyncMock()),
            conversations=SimpleNamespace(find_one=AsyncMock(return_value=self.conversation)))
        self.enterContext(patch.object(service, "get_database", return_value=self.db))
        self.enterContext(patch.object(service, "_get_customer_profile_and_user", new=AsyncMock(return_value=({}, str(self.user_id)))))
        self.enterContext(patch.object(service, "get_customer_cart", new=AsyncMock(return_value=[{"itemsDetailed": []}])))
        self.enterContext(patch.object(service, "shopping_conversation_lock", side_effect=self.lock))
        self.save = self.enterContext(patch.object(service, "save_shopping_context", new=AsyncMock(side_effect=self.invalidate)))

    async def write(self, *args, **kwargs):
        self.events.append("write")
        return SimpleNamespace(matched_count=1)

    async def invalidate(self, *args, **kwargs):
        self.events.append("invalidate")

    @asynccontextmanager
    async def lock(self, conversation):
        self.events.append("lock")
        try:
            yield conversation
        finally:
            self.events.append("unlock")

    async def test_quantity_edit_invalidates_before_write_and_preserves_variant(self):
        result = await service.update_cart_item("red", SimpleNamespace(quantity=4), {"_id": self.user_id}, chat_edit=True)
        self.assertEqual(result, [{"itemsDetailed": []}])
        self.assertEqual(self.events, ["lock", "invalidate", "write", "unlock"])
        self.save.assert_awaited_once_with(self.conversation, self.context)
        self.assertEqual([line["quantity"] for line in self.db.carts.update_one.await_args.args[1]["$set"]["items"]], [4, 1])
        self.db.conversations.find_one.assert_awaited_once_with({"tenantId": self.tenant_id, "customerUserId": self.user_id, "channel": "customer_portal", "status": "open"})

    async def test_remove_only_selected_variant_under_lease(self):
        await service.remove_cart_item("blue", {"_id": self.user_id}, chat_edit=True)
        self.assertEqual(self.events, ["lock", "invalidate", "write", "unlock"])
        update = self.db.carts.update_one.await_args.args[1]
        self.assertEqual([line["lineId"] for line in update["$set"]["items"]], ["red"])

    async def test_normal_cart_edit_invalidates_chat_too(self):
        await service.update_cart_item("red", SimpleNamespace(quantity=3), {"_id": self.user_id})
        self.assertEqual(self.events, ["lock", "invalidate", "write", "unlock"])
        self.db.conversations.find_one.assert_awaited_once()

    async def test_missing_line_does_not_invalidate_or_write(self):
        with self.assertRaises(HTTPException) as caught:
            await service.remove_cart_item("not-owned", {"_id": self.user_id}, chat_edit=True)
        self.assertEqual(caught.exception.status_code, 404)
        self.assertEqual(self.events, [])

    async def test_no_pending_proposal_does_not_change_revision(self):
        self.conversation["pendingOrderDraft"] = {}
        self.conversation["pendingBasketConfirmation"] = {"awaitingDetails": ["city"]}
        await service.update_cart_item("red", SimpleNamespace(quantity=3), {"_id": self.user_id}, chat_edit=True)
        self.assertEqual(self.events, ["lock", "write", "unlock"])
        self.save.assert_not_awaited()

    async def test_cart_deleted_while_acquiring_lease_rejects_edit(self):
        self.db.carts.find_one.return_value = None
        with self.assertRaises(HTTPException) as caught:
            await service.remove_cart_item("red", {"_id": self.user_id}, chat_edit=True)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.events, ["lock", "unlock"])
        self.save.assert_not_awaited()
