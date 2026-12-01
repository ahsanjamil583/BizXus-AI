"""Order retries and rollback against an isolated loopback replica set."""

import asyncio
import os
import unittest
from io import BytesIO
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from bson import ObjectId
from fastapi import HTTPException, UploadFile
from motor.motor_asyncio import AsyncIOMotorClient

from app.db import mongodb
from app.schemas.cashier_schema import CashierOrderCreateRequest, OrderImportConfirmRequest
from app.schemas.public_website_schema import PublicOrderRequest
from app.schemas.transaction_schema import TransactionUpdateRequest
from app.services import cashier_order_service, order_import_service, public_website_service, transaction_service
from tests.local_mongo import local_test_mongo_uri


@unittest.skipUnless(os.environ.get("RUN_ATOMIC_CHECKOUT_TESTS") == "1", "Requires a disposable loopback MongoDB replica set")
class OrderCommitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mongo = AsyncIOMotorClient(local_test_mongo_uri(), serverSelectionTimeoutMS=2000)
        self.name = "bizxus_order_commit_test_" + uuid4().hex
        self.db = self.mongo[self.name]
        self.addCleanup(self.mongo.close)
        self.addAsyncCleanup(self.mongo.drop_database, self.name)
        database = patch.object(mongodb, "database", self.db)
        database.start()
        self.addCleanup(database.stop)
        self.account = {"_id": ObjectId()}
        self.cashier = {"_id": ObjectId(), "fullName": "Test Cashier"}
        self.tenant = {"_id": ObjectId(), "name": "Test Shop"}
        self.item_id = ObjectId()
        await self.db.items.insert_one({
            "_id": self.item_id, "tenantId": self.tenant["_id"], "name": "Test shirt",
            "itemType": "product", "status": "active", "isSellable": True, "isStockTracked": True,
            "price": 250, "currency": "PKR", "variants": [], "stock": {"quantity": 10, "reservedQuantity": 0},
        })

    async def sell(self, *, attempt, method="cash"):
        payload = CashierOrderCreateRequest(
            attemptId=str(attempt), paymentMethod=method, items=[{"itemId": str(self.item_id), "quantity": 2}],
        )
        with (
            patch.object(cashier_order_service, "get_cashier_context", AsyncMock(return_value=(self.cashier, self.tenant))),
            patch.object(cashier_order_service, "_after_cashier_sale", AsyncMock()),
        ):
            return await cashier_order_service.create_cashier_order(self.account, payload)

    async def update(self, order, **changes):
        with (
            patch.object(transaction_service, "_ensure_transaction_access", AsyncMock(return_value=(self.tenant["_id"], self.tenant))),
            patch.object(transaction_service, "_after_transaction_update", AsyncMock()),
            patch.object(transaction_service, "notify_transaction_low_stock", AsyncMock()),
        ):
            return await transaction_service.update_transaction(
                str(self.tenant["_id"]), str(order["_id"]), TransactionUpdateRequest(**changes), self.account,
            )

    async def stock(self):
        return (await self.db.items.find_one({"_id": self.item_id}))["stock"]

    async def test_cashier_retry_returns_original_receipt_and_allows_a_separate_identical_sale(self):
        attempt = ObjectId()
        first = await self.sell(attempt=attempt)
        retry = await self.sell(attempt=attempt)
        self.assertEqual(retry["order"]["receiptToken"], first["order"]["receiptToken"])
        self.assertEqual(await self.db.transactions.count_documents({}), 1)
        self.assertEqual(await self.db.payment_records.count_documents({}), 1)
        self.assertEqual((await self.stock())["quantity"], 8)
        another = await self.sell(attempt=ObjectId())
        self.assertNotEqual(another["order"]["receiptToken"], first["order"]["receiptToken"])
        self.assertEqual((await self.stock())["quantity"], 6)

    async def test_cashier_payment_failure_rolls_back_sale_and_stock(self):
        collection_type = type(self.db.payment_records)
        original = collection_type.insert_one

        async def insert(target, *args, **kwargs):
            if target.database.name == self.name and target.name == "payment_records":
                raise RuntimeError("Synthetic payment insert failure")
            return await original(target, *args, **kwargs)

        attempt = ObjectId()
        with patch.object(collection_type, "insert_one", new=insert), self.assertRaises(RuntimeError):
            await self.sell(attempt=attempt)
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        self.assertEqual(await self.db.inventory_movements.count_documents({}), 0)
        self.assertEqual((await self.stock())["quantity"], 10)
        await self.sell(attempt=attempt)
        self.assertEqual(await self.db.transactions.count_documents({}), 1)
        self.assertEqual(await self.db.payment_records.count_documents({}), 1)
        self.assertEqual((await self.stock())["quantity"], 8)

    async def test_owner_payment_ledger_failure_rolls_back_completion_and_can_retry(self):
        await self.sell(attempt=ObjectId(), method="unpaid")
        order = await self.db.transactions.find_one({})
        with (
            patch.object(transaction_service, "write_reconciling_payment_record", AsyncMock(side_effect=RuntimeError("Synthetic ledger write failure"))),
            self.assertRaises(RuntimeError),
        ):
            await self.update(order, status="completed", paymentStatus="paid")
        fresh = await self.db.transactions.find_one({})
        self.assertEqual(fresh["status"], "pending")
        self.assertEqual(fresh["paymentStatus"], "unpaid")
        self.assertEqual(fresh["inventoryStatus"], "reserved")
        self.assertNotIn("workflowOperation", fresh)
        self.assertNotIn("inventoryOperation", fresh)
        self.assertEqual((await self.stock())["quantity"], 10)
        self.assertEqual((await self.stock())["reservedQuantity"], 2)
        updated = await self.update(fresh, status="completed", paymentStatus="paid")
        self.assertEqual(updated["paymentStatus"], "paid")
        self.assertEqual(updated["paymentSummary"]["balance"], 0)
        self.assertEqual(await self.db.payment_records.count_documents({}), 1)
        self.assertEqual((await self.stock())["quantity"], 8)
        with self.assertRaises(HTTPException) as error:
            await self.update(order, status="pending")
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual((await self.stock())["quantity"], 8)

    async def test_public_retry_keeps_the_original_variant_and_distinct_requests_are_allowed(self):
        await self.db.items.update_one({"_id": self.item_id}, {"$set": {"variants": [
            {"name": "Red", "sku": "SHIRT-RED", "price": 250, "stockQuantity": 5, "optionValues": {"Color": "Red"}},
            {"name": "Blue", "sku": "SHIRT-BLUE", "price": 250, "stockQuantity": 5, "optionValues": {"Color": "Blue"}},
        ]}})
        tenant = {**self.tenant, "settings": {"categoryHints": {"fulfillment": {"allowedTypes": ["pickup"]}}}}
        payload = {
            "attemptId": str(ObjectId()), "customerName": "Test Buyer", "customerPhone": "03001112222",
            "paymentMethod": "cod", "fulfillment": {"type": "pickup"},
            "items": [{
                "itemId": str(self.item_id), "quantity": 1, "selectedVariantIndex": 0,
                "selectedVariantName": "Red", "variantSku": "SHIRT-RED", "selectedOptions": {"Color": "Red"},
            }],
        }
        options = {"methods": [{"code": "cod"}]}

        async def submit(request):
            return await public_website_service.create_public_transaction("test-shop", PublicOrderRequest(**request))

        with (
            patch.object(public_website_service, "_get_published_tenant", AsyncMock(return_value=tenant)),
            patch.object(public_website_service, "ensure_tenant_module_enabled", AsyncMock()),
            patch.object(public_website_service, "get_customer_payment_options_for_tenant", AsyncMock(return_value=options)),
            patch.object(public_website_service, "after_public_transaction", AsyncMock()),
        ):
            first = await submit(payload)
            retry = await submit(payload)
            self.assertEqual(first["id"], retry["id"])
            self.assertTrue(retry["paymentAccessToken"])
            blue = {**payload["items"][0], "selectedVariantName": "Blue", "variantSku": "SHIRT-BLUE", "selectedOptions": {"Color": "Blue"}}
            with self.assertRaises(HTTPException) as error:
                await submit({**payload, "attemptId": str(ObjectId()), "items": [blue]})
            self.assertEqual(error.exception.status_code, 409)
            blue["selectedVariantIndex"] = 1
            second = await submit({**payload, "attemptId": str(ObjectId()), "items": [blue]})
            self.assertNotEqual(first["id"], second["id"])
            self.assertEqual(await self.db.transactions.count_documents({}), 2)
            item = await self.db.items.find_one({"_id": self.item_id})
            self.assertEqual([variant["reservedQuantity"] for variant in item["variants"]], [1, 1])

    async def test_owner_cannot_cancel_while_payment_is_pending(self):
        await self.sell(attempt=ObjectId(), method="unpaid")
        order = await self.db.transactions.find_one({})
        payment_id = (await self.db.payment_records.insert_one({
            "tenantId": self.tenant["_id"], "transactionId": order["_id"],
            "provider": "stripe", "status": "pending_verification",
        })).inserted_id
        with self.assertRaises(HTTPException) as error:
            await self.update(order, status="cancelled")
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual((await self.stock())["reservedQuantity"], 2)
        await self.db.payment_records.update_one({"_id": payment_id}, {"$set": {"status": "expired"}})
        updated = await self.update(order, status="cancelled")
        self.assertEqual(updated["inventoryStatus"], "released")
        self.assertEqual((await self.stock())["reservedQuantity"], 0)

    async def test_concurrent_sheet_import_preserves_identical_unnumbered_sales(self):
        sheet = (
            "Receipt number,Order date,Item name,Quantity,Unit price,Payment status\n"
            ",2025-03-18,Shirt,1,500,paid\n"
            ",2025-03-18,Shirt,1,500,paid\n"
            "INV-001,2025-03-18,Book,1,500,paid\n"
        )
        tenant_id = str(self.tenant["_id"])
        await self.db.transactions.create_index([("tenantId", 1), ("transactionNumber", 1)], unique=True)

        async def preview(file_name, data=sheet):
            with BytesIO(data.encode()) as buffer:
                return await order_import_service.preview_order_sheet(
                    tenant_id, UploadFile(buffer, filename=file_name), self.account,
                )

        async def confirm(data, *, skip_duplicates=True):
            request = OrderImportConfirmRequest(
                fileName=data["fileName"], rows=data["orders"], skipDuplicates=skip_duplicates,
            )
            return (await order_import_service.confirm_order_import(tenant_id, request, self.account))["import"]

        with patch.object(order_import_service, "_ensure_import_access", AsyncMock(return_value=(self.tenant["_id"], self.tenant))):
            original = await preview("sales.csv")
            copied = await preview("renamed.csv")
            self.assertEqual(original["summary"]["readyRows"], 3)
            runs = await asyncio.gather(confirm(original), confirm(copied))
            self.assertEqual(sum(run["successCount"] for run in runs), 3)
            self.assertEqual(sum(run["skippedCount"] for run in runs), 3)
            self.assertTrue(all(run["errorCount"] == 0 for run in runs))
            self.assertEqual(await self.db.payment_records.count_documents({}), 3)
            self.assertEqual((await preview("renamed.csv"))["summary"]["duplicateRows"], 3)

            second = await preview("another.csv", (
                "Receipt number,Item name,Unit price\n"
                "inv-001,Book,500\n"
                "INV-002,Shirt,500\n"
                ",Shirt,500\n"
            ))
            self.assertEqual(second["summary"]["duplicateRows"], 1)
            result = await confirm(second, skip_duplicates=False)
            self.assertEqual((result["successCount"], result["skippedCount"]), (2, 1))
            self.assertEqual(await self.db.transactions.count_documents({}), 5)
            self.assertEqual(await self.db.inventory_movements.count_documents({}), 0)

    async def test_legacy_number_is_recognized_and_failed_payment_can_be_retried(self):
        tenant_id = self.tenant["_id"]
        await self.db.transactions.insert_one({
            "tenantId": tenant_id, "source": "imported",
            "transactionNumber": "OLD-007-IMP123", "importSignature": {"orderNumber": "old-007"},
        })
        request = OrderImportConfirmRequest(rows=[
            {"orderNumber": "OLD-007", "items": [{"name": "Pen", "unitPrice": 25}]},
            {"orderNumber": "NEW-008", "paymentStatus": "paid", "items": [{"name": "Pen", "unitPrice": 25}]},
        ])
        with patch.object(order_import_service, "_ensure_import_access", AsyncMock(return_value=(tenant_id, self.tenant))):
            with patch.object(order_import_service, "write_reconciling_payment_record", AsyncMock(side_effect=RuntimeError("fixture failure"))):
                result = (await order_import_service.confirm_order_import(str(tenant_id), request, self.account))["import"]
            self.assertEqual((result["successCount"], result["skippedCount"], result["errorCount"]), (0, 1, 1))
            self.assertEqual(await self.db.transactions.count_documents({}), 1)
            result = (await order_import_service.confirm_order_import(str(tenant_id), request, self.account))["import"]
            self.assertEqual((result["successCount"], result["skippedCount"], result["errorCount"]), (1, 1, 0))
            self.assertEqual(await self.db.payment_records.count_documents({}), 1)
