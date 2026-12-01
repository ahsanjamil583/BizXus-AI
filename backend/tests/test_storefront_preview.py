"""Real database/API preview checks, restricted to a new disposable database."""
import os
import unittest
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import FastAPI
from motor.motor_asyncio import AsyncIOMotorClient

from app.api.v1.router import api_router
from app.core import security
from app.core.config import Settings
from app.core.middleware import SecurityHeadersMiddleware
from app.db import mongodb
from tests.preview_fixtures import seed_preview_records


@unittest.skipUnless(os.environ.get("RUN_MONGO_TESTS") == "1", "Set RUN_MONGO_TESTS=1 for isolated preview integration tests")
class StorefrontPreviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.name = "bizxus_preview_test_" + uuid4().hex[:16]
        self.mongo = AsyncIOMotorClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=3000)
        self.db = self.mongo[self.name]
        self.db_patch = patch.object(mongodb, "database", self.db)
        self.db_patch.start()
        self.key_patch = patch.object(security, "settings", Settings(_env_file=None, mongodb_uri="mongodb://127.0.0.1:27017", multi_instance_mode=False, jwt_secret_key="preview-unit-test-private-key-" * 3))
        self.key_patch.start()
        self.fixtures = await seed_preview_records(self.db)
        self.users = self.fixtures["users"]
        self.tenant = self.fixtures["tenant"]
        self.base = "/api/v1/storefront-preview/businesses/preview-shop"
        self.public = "/api/v1/public/businesses/preview-shop"
        app = FastAPI()
        app.add_middleware(SecurityHeadersMiddleware)
        app.include_router(api_router, prefix="/api/v1")
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")

    async def asyncTearDown(self):
        await self.http.aclose()
        self.key_patch.stop()
        self.db_patch.stop()
        assert self.name.startswith("bizxus_preview_test_") and self.name != "bizxus_ai"
        await self.mongo.drop_database(self.name)
        self.mongo.close()

    def headers(self, name):
        return {"Authorization": f"Bearer {security.create_access_token(self.users[name])}"}

    async def test_owner_and_admin_can_preview_all_saved_states(self):
        for state in ("not_generated", "draft", "pending_review", "rejected", "unpublished", "published"):
            await self.db.tenants.update_one({"_id": self.tenant["_id"]}, {"$set": {"websiteStatus": state}})
            for role in ("owner", "admin"):
                with self.subTest(state=state, role=role):
                    result = await self.http.get(self.base, headers=self.headers(role))
                    self.assertEqual(result.status_code, 200, result.text)
                    data = result.json()["data"]
                    self.assertTrue(data["previewMode"])
                    self.assertEqual(data["websiteStatus"], state)
                    self.assertEqual(data["websiteSettings"]["hero"]["headline"], "Saved storefront headline")
                    self.assertNotIn("must-not-leak", result.text)
                    for field in ("ownerUserId", "ownerNotes", "paymentOptions", "apiSecret", "whatsappAgent"):
                        self.assertNotIn(field, data)
                    self.assertEqual(result.headers["cache-control"], "private, no-store")
                    self.assertIn("noindex", result.headers["x-robots-tag"])

    async def test_authentication_and_tenant_ownership_enforced_on_every_endpoint(self):
        paths = (self.base, self.base + "/items", self.base + f"/items/{self.fixtures['items'][0]['_id']}")
        for path in paths:
            self.assertEqual((await self.http.get(path)).status_code, 401)
            for role, status in (("other", 404), ("customer", 403), ("cashier", 403)):
                with self.subTest(path=path, role=role):
                    self.assertEqual((await self.http.get(path, headers=self.headers(role))).status_code, status)

    async def test_catalog_matches_saved_sellable_items_without_internal_data(self):
        response = await self.http.get(self.base + "/items", headers=self.headers("owner"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual({row["name"] for row in response.json()["data"]}, {"Preview Widget", "Preview Consultation"})
        self.assertNotIn("must-not-leak", response.text)
        self.assertNotIn("costPrice", response.text)
        self.assertNotIn("reservedQuantity", response.text)
        filtered = await self.http.get(self.base + "/items", headers=self.headers("owner"), params={"search": "consultation", "itemType": "service"})
        self.assertEqual([row["name"] for row in filtered.json()["data"]], ["Preview Consultation"])
        item = self.fixtures["items"][0]
        detail = await self.http.get(self.base + f"/items/{item['_id']}", headers=self.headers("owner"))
        self.assertEqual(detail.json()["data"]["stock"]["status"], "in_stock")
        for inaccessible in self.fixtures["items"][2:]:
            self.assertEqual((await self.http.get(self.base + f"/items/{inaccessible['_id']}", headers=self.headers("admin"))).status_code, 404)

    async def test_product_custom_fields_survive_disabling_and_respect_public_visibility(self):
        tenant_id = self.tenant["_id"]
        item_id = self.fixtures["items"][0]["_id"]
        await self.db.tenants.update_one({"_id": tenant_id}, {"$set": {"status": "active", "websiteStatus": "published"}})
        headers = self.headers("owner")
        fields_url = f"/api/v1/tenants/{tenant_id}/custom-fields"
        item_url = f"/api/v1/tenants/{tenant_id}/items/{item_id}"
        fields = {"moduleCode": "items", "entityType": "item"}
        public_field = await self.http.post(fields_url, headers=headers, json={
            **fields, "key": "recyclable", "label": "Recyclable", "type": "boolean", "required": True, "isPublic": True,
        })
        self.assertEqual(public_field.status_code, 200, public_field.text)
        field_url = f"{fields_url}/{public_field.json()['data']['id']}"
        private_field = await self.http.post(fields_url, headers=headers, json={
            **fields, "key": "warehouse", "label": "Warehouse", "type": "text", "showInTable": True,
        })
        self.assertEqual(private_field.status_code, 200, private_field.text)
        wrong_scope = await self.http.post(fields_url, headers=headers, json={
            **fields, "entityType": "transaction", "key": "wrong_scope", "label": "Wrong scope", "type": "text",
        })
        self.assertEqual(wrong_scope.status_code, 422)
        await self.db.custom_field_definitions.insert_one({
            "tenantId": self.fixtures["otherTenant"]["_id"], **fields, "key": "warehouse", "label": "Public elsewhere",
            "type": "text", "isActive": True, "isPublic": True,
        })
        with patch("app.services.item_service.index_item_for_rag"):
            saved = await self.http.put(item_url, headers=headers, json={
                "customFields": {"recyclable": False, "warehouse": "Private bin 9"},
            })
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertIs(saved.json()["data"]["customFields"]["recyclable"], False)
            self.assertEqual((await self.http.delete(field_url, headers=headers)).status_code, 200)
            response = await self.http.put(item_url, headers=headers, json={"customFields": {"warehouse": "Private bin 12"}})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIs(response.json()["data"]["customFields"]["recyclable"], False)
        public_detail = f"{self.public}/items/{item_id}"
        disabled = await self.http.get(public_detail)
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertFalse(disabled.json()["data"].get("customFieldDetails"))
        self.assertNotIn("Private bin", disabled.text)
        denied = await self.http.put(field_url, headers=self.headers("other"), json={"isActive": True})
        self.assertIn(denied.status_code, (403, 404), denied.text)
        enabled = await self.http.put(field_url, headers=headers, json={"isActive": True})
        self.assertEqual(enabled.status_code, 200, enabled.text)
        self.assertTrue(enabled.json()["data"]["isActive"])
        for path, auth in (
            (public_detail, {}),
            (f"{self.base}/items/{item_id}", headers),
            (f"/api/v1/customer/businesses/preview-shop/items/{item_id}", self.headers("customer")),
        ):
            response = await self.http.get(path, headers=auth)
            self.assertEqual(response.status_code, 200, response.text)
            item = response.json()["data"]
            self.assertEqual(item["customFieldDetails"], [{"key": "recyclable", "label": "Recyclable", "value": False}])
            self.assertNotIn("customFields", item)
            self.assertNotIn("Private bin", response.text)

    async def test_customer_product_detail_projects_saved_catalog_information_without_private_fields(self):
        tenant_id = self.tenant["_id"]
        product_id, component_id, archived_id, foreign_id = (row["_id"] for row in self.fixtures["items"])
        await self.db.tenants.update_one({"_id": tenant_id}, {"$set": {"status": "active", "websiteStatus": "published"}})
        category = (await self.db.item_categories.insert_one({
            "tenantId": tenant_id, "name": "Starter Kits", "isActive": True,
        })).inserted_id
        await self.db.items.update_one({"_id": product_id}, {"$set": {
            "categoryId": str(category), "itemType": "package", "sku": "KIT-001", "unit": "piece",
            "tags": ["starter"], "images": [{"url": "/uploads/kit.jpg", "fileId": "internal-file-id"}],
            "variants": [{"name": "Small", "sku": "KIT-S", "price": 100, "compareAtPrice": 125,
                          "optionValues": {"Size": "Small"}, "stockQuantity": 4, "reservedQuantity": 1,
                          "costPrice": 12, "isActive": True}],
            "bundleComponents": [
                {"itemId": component_id, "quantity": 2, "itemName": "Old name", "notes": "Private notes"},
                {"itemId": archived_id, "quantity": 1, "itemName": "Archived item"},
                {"itemId": foreign_id, "quantity": 1, "itemName": "Foreign item"},
            ],
        }})
        response = await self.http.get(
            f"/api/v1/customer/businesses/preview-shop/items/{product_id}", headers=self.headers("customer"),
        )
        self.assertEqual(response.status_code, 200, response.text)
        product = response.json()["data"]
        self.assertEqual(product["categoryName"], "Starter Kits")
        self.assertEqual(product["sku"], "KIT-001")
        self.assertEqual(product["unit"], "piece")
        self.assertEqual(product["tags"], ["starter"])
        self.assertEqual(product["images"], [{"url": "/uploads/kit.jpg"}])
        self.assertEqual(product["variants"], [{"name": "Small", "sku": "KIT-S", "price": 100, "compareAtPrice": 125,
                                               "optionValues": {"Size": "Small"}, "isActive": True, "stockStatus": "low_stock"}])
        self.assertEqual(product["bundleComponents"], [{
            "itemId": str(component_id), "itemName": "Preview Consultation", "quantity": 2, "isOptional": False,
        }])
        for private in ("costPrice", "supplierNotes", "Private notes", "Archived item", "Foreign item", "reservedQuantity"):
            self.assertNotIn(private, response.text)

    async def test_storefront_counts_all_visible_offers_and_keeps_services_and_bundles_distinct(self):
        tenant_id = self.tenant["_id"]
        await self.db.tenants.update_one({"_id": tenant_id}, {"$set": {"status": "active", "websiteStatus": "published"}})
        await self.db.items.insert_many([
            {"tenantId": tenant_id, "name": f"Public product {i}", "itemType": "product", "status": "active", "isSellable": True}
            for i in range(10)
        ] + [
            {"tenantId": tenant_id, "name": "Public package", "itemType": "package", "status": "active",
             "isSellable": True, "isBookable": True, "bundleComponents": []},
            {"tenantId": tenant_id, "name": "Internal service", "itemType": "service", "status": "active",
             "isBookable": False, "isSellable": False},
            {"tenantId": tenant_id, "name": "Archived package", "itemType": "package", "status": "archived", "isSellable": True},
        ])
        for url, headers in ((self.public, {}), (self.base, self.headers("owner"))):
            with self.subTest(url=url):
                response = await self.http.get(url, headers=headers)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["data"]["catalogCounts"], {
                    "total": 13, "services": 1, "bundles": 1, "products": 11, "bookable": 2,
                })
                services = await self.http.get(url + "/items", headers=headers, params={"group": "services", "limit": 1})
                self.assertEqual(services.status_code, 200, services.text)
                self.assertEqual([item["name"] for item in services.json()["data"]], ["Preview Consultation"])
                merchandise = await self.http.get(url + "/items", headers=headers, params={"group": "merchandise", "limit": 1})
                self.assertEqual(merchandise.status_code, 200, merchandise.text)
                self.assertEqual(merchandise.json()["meta"]["total"], 12)
                self.assertEqual(len(merchandise.json()["data"]), 1)

    async def test_customer_can_browse_marketplace_catalog_and_a_business_catalog(self):
        tenant_id = self.tenant["_id"]
        product_id = self.fixtures["items"][0]["_id"]
        await self.db.tenants.update_one({"_id": tenant_id}, {"$set": {"status": "active", "websiteStatus": "published"}})
        await self.db.custom_field_definitions.insert_many([
            {"tenantId": tenant_id, "moduleCode": "items", "entityType": "item", "key": "finish",
             "label": "Finish", "type": "text", "isActive": True, "isPublic": True},
            {"tenantId": tenant_id, "moduleCode": "items", "entityType": "item", "key": "internal_bin",
             "label": "Bin", "type": "text", "isActive": True},
        ])
        await self.db.items.update_one({"_id": product_id}, {"$set": {
            "customFields": {"finish": "Matte", "internal_bin": "Private storage location"},
        }})
        headers = self.headers("customer")

        marketplace = await self.http.get("/api/v1/customer/marketplace/items", headers=headers)
        self.assertEqual(marketplace.status_code, 200, marketplace.text)
        catalog = marketplace.json()["data"]
        self.assertEqual(catalog["pagination"]["total"], 2)
        self.assertEqual({item["name"] for item in catalog["items"]}, {"Preview Widget", "Preview Consultation"})
        self.assertEqual(set(catalog["facets"]["itemTypes"]), {"product", "service"})
        self.assertNotIn("Private storage location", marketplace.text)

        business = await self.http.get("/api/v1/customer/businesses/preview-shop/items", headers=headers, params={
            "itemType": "product", "search": "Widget",
        })
        self.assertEqual(business.status_code, 200, business.text)
        products = business.json()["data"]
        self.assertEqual([item["id"] for item in products], [str(product_id)])
        self.assertEqual(products[0]["customFieldDetails"], [{"key": "finish", "label": "Finish", "value": "Matte"}])
        self.assertNotIn("Private storage location", business.text)

    async def test_service_booking_displays_validates_and_stores_customer_answers(self):
        tenant_id = self.tenant["_id"]
        await self.db.tenants.update_one({"_id": tenant_id}, {"$set": {"status": "active", "websiteStatus": "published"}})
        headers = self.headers("owner")
        fields_url = f"/api/v1/tenants/{tenant_id}/custom-fields"
        scope = {"moduleCode": "transactions", "entityType": "transaction", "required": True}
        for field in (
            {"key": "visit_type", "label": "Visit type", "type": "select", "options": ["Consultation", "Follow-up"]},
            {"key": "first_visit", "label": "First visit", "type": "boolean"},
            {"key": "room", "label": "Internal room", "type": "text", "showInForm": False},
            {"key": "archived", "label": "Archived setting", "type": "text", "isActive": False},
        ):
            created = await self.http.post(fields_url, headers=headers, json={**scope, **field})
            self.assertEqual(created.status_code, 200, created.text)
        public = await self.http.get(self.public)
        self.assertEqual(public.status_code, 200, public.text)
        fields = public.json()["data"]["transactionCustomFields"]
        self.assertEqual([field["key"] for field in fields], ["visit_type", "first_visit"])
        self.assertEqual(fields[0]["options"], ["Consultation", "Follow-up"])
        payload = {
            "customerName": "Test Booker", "customerPhone": "+923001234567",
            "transactionType": "booking_request",
            "items": [{"itemId": str(self.fixtures["items"][1]["_id"])}], "fulfillment": {"type": "none"},
        }
        route = self.public + "/transactions"
        missing = await self.http.post(route, json=payload)
        self.assertEqual(missing.status_code, 422, missing.text)
        self.assertEqual({entry["key"] for entry in missing.json()["detail"]}, {"visit_type", "first_visit"})
        invalid = await self.http.post(route, json={**payload, "customFields": {"visit_type": "Unknown", "first_visit": False}})
        self.assertEqual(invalid.status_code, 422, invalid.text)
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        with patch("app.services.public_website_service.notify_order_placed"):
            response = await self.http.post(route, json={**payload, "customFields": {
                "visit_type": "Follow-up", "first_visit": False, "room": "Injected", "archived": "Injected",
            }})
        self.assertEqual(response.status_code, 200, response.text)
        stored = await self.db.transactions.find_one({"tenantId": tenant_id})
        self.assertEqual(stored["transactionType"], "booking_request")
        self.assertEqual(stored["customFields"], {"visit_type": "Follow-up", "first_visit": False})

    async def snapshot(self):
        return {name: await self.db[name].find({}).sort("_id", 1).to_list(length=None) for name in await self.db.list_collection_names()}

    async def test_preview_reads_and_unsupported_actions_never_mutate_records(self):
        before = await self.snapshot()
        for suffix in ("", "/items", f"/items/{self.fixtures['items'][0]['_id']}"):
            self.assertEqual((await self.http.get(self.base + suffix, headers=self.headers("admin"))).status_code, 200)
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                self.assertEqual((await self.http.request(method, self.base + suffix, headers=self.headers("owner"), json={})).status_code, 405)
        for suffix in ("/orders", "/transactions", "/chat", "/chat/messages", "/transactions/test/stripe-checkout"):
            self.assertEqual((await self.http.post(self.base + suffix, headers=self.headers("admin"), json={})).status_code, 404)
        self.assertEqual(await self.snapshot(), before)

    async def test_preview_does_not_bypass_unpublished_public_reads_or_writes(self):
        headers = self.headers("admin")
        self.assertEqual((await self.http.get(self.public, params={"preview": "true"}, headers=headers)).status_code, 404)
        self.assertEqual((await self.http.get(self.public + "/chat", headers=headers)).status_code, 404)
        payload = {"customerName": "Test Shopper", "customerPhone": "+923001234567", "items": [{"itemId": str(self.fixtures["items"][0]["_id"]), "quantity": 1}]}
        for suffix in ("/orders", "/transactions"):
            self.assertEqual((await self.http.post(self.public + suffix, headers=headers, json=payload)).status_code, 404)
        self.assertEqual(await self.db.transactions.count_documents({}), 0)

    async def test_approval_still_controls_public_access(self):
        self.assertEqual((await self.http.get(self.public)).status_code, 404)
        endpoint = f"/api/v1/admin/tenants/{self.tenant['_id']}/website-request/decision"
        denied = await self.http.post(endpoint, headers=self.headers("owner"), json={"status": "approved"})
        self.assertEqual(denied.status_code, 403)
        approved = await self.http.post(endpoint, headers=self.headers("admin"), json={"status": "approved"})
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual((await self.http.get(self.public)).status_code, 200)
        before = await self.db.tenants.find_one({"_id": self.tenant["_id"]})
        self.assertEqual((await self.http.get(self.base, headers=self.headers("owner"))).status_code, 200)
        self.assertEqual(await self.db.tenants.find_one({"_id": self.tenant["_id"]}), before)

    async def test_saved_updates_are_fresh_without_publishing(self):
        await self.http.get(self.base, headers=self.headers("owner"))
        await self.db.tenants.update_one({"_id": self.tenant["_id"]}, {"$set": {"websiteSettings.hero.headline": "Updated saved design"}})
        await self.db.items.update_one({"_id": self.fixtures["items"][0]["_id"]}, {"$set": {"price": 250}})
        self.assertEqual((await self.http.get(self.base, headers=self.headers("owner"))).json()["data"]["websiteSettings"]["hero"]["headline"], "Updated saved design")
        self.assertEqual((await self.http.get(self.base + f"/items/{self.fixtures['items'][0]['_id']}", headers=self.headers("owner"))).json()["data"]["price"], 250)
        self.assertEqual((await self.http.get(self.public)).status_code, 404)

    async def test_saved_visibility_and_empty_homepage_reach_preview_and_live_store(self):
        await self.db.tenants.update_one({"_id": self.tenant["_id"]}, {"$set": {"status": "active", "websiteStatus": "published"}})
        update_url = f"/api/v1/tenants/{self.tenant['_id']}"
        owner = self.headers("owner")
        sections = [
            {"type": "catalog", "label": "Products", "order": 2, "visible": False, "content": {}},
            {"type": "hero", "label": "Welcome", "order": 1, "visible": True, "content": {}},
        ]
        with patch("app.services.tenant_service.index_tenant_profile_for_rag"):
            for submitted, expected in ((sections, sections[::-1]), ([], [])):
                saved = await self.http.put(update_url, headers=owner, json={"websiteSettings": {"sections": submitted}})
                self.assertEqual(saved.status_code, 200, saved.text)
                self.assertEqual(saved.json()["data"]["websiteSettings"]["sections"], expected)
                for path, headers in ((self.base, owner), (self.public, {})):
                    response = await self.http.get(path, headers=headers)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["data"]["websiteSettings"]["sections"], expected)

    async def test_expired_sessions_and_deleted_businesses_are_rejected(self):
        token = security.create_token(str(self.users["owner"]["_id"]), "access", timedelta(minutes=-1))
        self.assertEqual((await self.http.get(self.base, headers={"Authorization": f"Bearer {token}"})).status_code, 401)
        await self.db.users.update_one({"_id": self.users["owner"]["_id"]}, {"$set": {"mustResetPassword": True}})
        self.assertEqual((await self.http.get(self.base, headers=self.headers("owner"))).status_code, 403)
        await self.db.tenants.update_one({"_id": self.tenant["_id"]}, {"$set": {"status": "deleted"}})
        self.assertEqual((await self.http.get(self.base, headers=self.headers("admin"))).status_code, 404)
        await self.db.tenants.delete_one({"_id": self.tenant["_id"]})
        self.assertEqual((await self.http.get(self.base, headers=self.headers("admin"))).status_code, 404)
