import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bson import ObjectId
from fastapi import HTTPException

from app.core.cart_lines import cart_checkout_quote
from app.services import customer_portal_service as portal
from app.services.smart_order_service import build_transaction_line


class SignedCartQuoteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.item = {
            "_id": ObjectId(), "name": "Shirt", "status": "active", "isSellable": True,
            "currency": "PKR", "isStockTracked": False, "variants": [
                {"name": "Blue", "sku": "BLUE", "price": 450},
                {"name": "Red", "sku": "RED", "price": 550},
            ],
        }
        self.saved = {
            "itemId": self.item["_id"], "quantity": 1, "selectedVariantIndex": 0,
            "selectedVariantName": "Blue", "variantSku": "BLUE",
        }
        self.version = f"{ObjectId()}:initial"

    def test_saved_variant_cannot_silently_become_the_variant_at_its_old_index(self):
        reviewed, issue = portal._review_cart_line(self.item, self.saved)
        self.assertEqual(issue, "")
        self.assertEqual(reviewed["variantSku"], "BLUE")
        self.assertEqual(reviewed["unitPrice"], 450)
        changed = {**self.item, "variants": list(reversed(self.item["variants"]))}
        reviewed, issue = portal._review_cart_line(changed, self.saved)
        self.assertIsNone(reviewed)
        self.assertIn("variant changed", issue)

    def test_legacy_index_only_line_can_still_be_reviewed(self):
        legacy = {key: self.saved[key] for key in ("itemId", "quantity", "selectedVariantIndex")}
        reviewed, issue = portal._review_cart_line(self.item, legacy)
        self.assertEqual(issue, "")
        self.assertEqual(reviewed["selectedVariantName"], "Blue")

    def test_quote_checks_each_line_even_when_the_total_is_unchanged(self):
        blue, _ = build_transaction_line(self.item, self.saved)
        red, _ = build_transaction_line(self.item, {**self.saved, "selectedVariantIndex": 1})
        review = cart_checkout_quote(self.version, [blue, red])
        revised = [
            {**blue, "unitPrice": 475, "subtotal": 475},
            {**red, "unitPrice": 525, "subtotal": 525},
        ]
        self.assertNotEqual(review, cart_checkout_quote(self.version, revised))
        self.assertEqual(review, cart_checkout_quote(self.version, [{**blue, "stockSnapshot": {}}, red]))

    async def test_checkout_requires_a_review_before_claiming_the_cart(self):
        db = Mock()
        db.tenants.find_one = AsyncMock(return_value={"_id": self.item["_id"]})
        payload = SimpleNamespace(tenantId=str(self.item["_id"]), cartVersion=self.version)
        with (
            patch.object(portal, "get_database", return_value=db),
            patch.object(portal, "_get_customer_profile_and_user", AsyncMock(return_value=({}, str(ObjectId())))),
            patch.object(portal, "atomic_checkout", AsyncMock()) as checkout,
            self.assertRaises(HTTPException) as rejected,
        ):
            await portal.create_customer_transaction(payload, {"_id": ObjectId()})
        self.assertEqual(rejected.exception.status_code, 409)
        checkout.assert_not_awaited()

    async def test_stale_quote_is_rejected_before_writing_an_order(self):
        reviewed, _ = build_transaction_line(self.item, self.saved)
        quote = cart_checkout_quote(self.version, [reviewed])
        repriced = {**self.item, "variants": [{**self.item["variants"][0], "price": 550}, self.item["variants"][1]]}
        swapped = {**self.item, "variants": [{**self.item["variants"][1], "price": 450}, self.item["variants"][0]]}
        for changed in (repriced, swapped):
            with self.subTest(changed=changed["variants"]):
                line, _ = build_transaction_line(changed, self.saved)
                db = Mock()
                db.transactions.insert_one = AsyncMock()
                with (
                    patch.object(portal, "get_database", return_value=db),
                    patch.object(portal, "validate_tenant_fulfillment"),
                    patch.object(portal, "validate_custom_values_for_tenant_oid", AsyncMock(return_value={"valid": True})),
                    patch.object(portal, "resolve_requested_order_items",
                                 AsyncMock(return_value=([changed], [line], line["subtotal"]))),
                    self.assertRaises(HTTPException) as rejected,
                ):
                    await portal._build_transaction_from_items(
                        {"_id": ObjectId()}, [self.saved], {}, "", {}, {}, {}, "customer_portal",
                        _expected_checkout_quote=quote, _checkout_marker={"version": self.version}, _session=object(),
                    )
                self.assertEqual(rejected.exception.status_code, 409)
                db.transactions.insert_one.assert_not_awaited()
