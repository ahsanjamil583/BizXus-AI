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
