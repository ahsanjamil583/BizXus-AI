"""Publication readiness and owner setup over real HTTP routes and disposable MongoDB."""
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from bson import ObjectId
from fastapi import FastAPI
from motor.motor_asyncio import AsyncIOMotorClient

from app.api.v1.router import api_router
from app.core import security
from app.db import mongodb
from tests.local_mongo import local_test_mongo_uri


@unittest.skipUnless(os.getenv("RUN_MONGO_TESTS") == "1", "Requires disposable local MongoDB")
class BusinessSetupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mongo = AsyncIOMotorClient(local_test_mongo_uri(), serverSelectionTimeoutMS=3000)
        self.name = "bizxus_setup_test_" + uuid4().hex
        self.db = self.mongo[self.name]
        self.addCleanup(self.mongo.close)
        self.addAsyncCleanup(self.mongo.drop_database, self.name)
        self.enterContext(patch.object(mongodb, "database", self.db))
        self.enterContext(patch("app.services.tenant_service.index_tenant_profile_for_rag", new_callable=AsyncMock))
        self.enterContext(patch("app.services.auth_service.verify_email_otp", new=AsyncMock(return_value={})))
        self.enterContext(patch("app.services.item_service.index_item_for_rag", new_callable=AsyncMock))
        self.category = {}
        for name, template in (("Retail", "catalog"), ("Salon", "service"), ("Mixed", "default")):
            category = {"_id": ObjectId(), "name": name, "slug": name.lower(), "isActive": True,
                        "websiteHints": {"recommendedTemplate": template}}
            self.category[name] = category["_id"]
            await self.db.business_categories.insert_one(category)
        await self.db.modules.insert_many([{"code": code, "name": code, "isActive": True, "availability": {"includedPlans": ["starter"]}, "dependencies": []}
                                           for code in ("items", "website_builder")])
        self.owner = await self.register("owner")
        self.other = await self.register("other")
        admin = {"_id": ObjectId(), "fullName": "Test admin", "email": "admin@example.com",
                 "accountType": "business_owner", "status": "active", "globalRole": "platform_admin",
                 "createdAt": datetime.now(timezone.utc)}
        await self.db.users.insert_one(admin)
        self.admin = {"Authorization": "Bearer " + security.create_access_token(admin)}

    def client(self):
        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver/api/v1")

    async def register(self, name):
        async with self.client() as client:
            response = await client.post("auth/register/email", json={"email": f"{name}@example.com", "code": "517290",
                "fullName": f"Test {name}", "password": "Violet!4836Sun", "businessName": "Setup store"})
        self.assertEqual(response.status_code, 200, response.text)
        return {"Authorization": "Bearer " + response.json()["data"]["accessToken"]}

    async def request(self, method, path, *, headers=None, expected=200, **kwargs):
        async with self.client() as client:
            response = await client.request(method, path, headers=self.owner if headers is None else headers, **kwargs)
        self.assertEqual(response.status_code, expected, response.text)
        return response

    async def create_business(self, category, **fields):
        response = await self.request("POST", "tenants", json={"name": f"{category} store",
            "businessCategoryId": str(self.category[category]), **fields})
        data = response.json()["data"]
        return "tenants/" + data["id"], ObjectId(data["id"])

    async def setup(self, url):
        response = await self.request("GET", url + "/setup-status")
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()["data"]

    async def profile(self, url):
        await self.request("PUT", url, json={"description": "Book appointments and browse our services online.",
            "address": {"city": "Attock", "province": "Punjab"}})

    async def add_item(self, url, *, service=False, status="active"):
        response = await self.request("POST", url + "/items", json={"name": "Consultation" if service else f"Test product {status}",
            "itemType": "service" if service else "product", "status": status, "price": 300,
            "isSellable": not service, "isBookable": service, "isStockTracked": False,
            **({"serviceDetails": {"durationMinutes": 30}} if service else {})})
        return response.json()["data"]["id"]

    async def test_progress_persists_and_catalog_mutations_are_tenant_scoped(self):
        retail, _ = await self.create_business("Retail", description="Short")
        salon, _ = await self.create_business("Salon")
        initial = await self.setup(retail)
        self.assertEqual((initial["nextStep"], initial["offeringType"], initial["progress"]), ("business", "product", 50))
        self.assertEqual({entry["key"] for entry in initial["steps"][0]["missing"]}, {"business_description", "location"})
        await self.request("GET", retail + "/setup-status", headers=self.other, expected=404)
        await self.request("GET", retail + "/setup-status", headers={}, expected=401)
        await self.profile(retail)
        await self.profile(salon)
        self.assertEqual((await self.setup(retail))["nextStep"], "catalog")
        await self.add_item(retail, status="inactive")
        self.assertEqual((await self.setup(retail))["progress"], 75)
        product = await self.add_item(retail)
        self.assertEqual((await self.setup(retail))["progress"], 100)
        self.assertEqual((await self.setup(salon))["nextStep"], "catalog")
        self.assertEqual((await self.setup(salon))["offeringType"], "service")
        await self.add_item(salon, service=True)
        self.assertTrue((await self.setup(salon))["readyForReview"])
        await self.request("DELETE", retail + "/items/" + product)
        self.assertEqual((await self.setup(retail))["nextStep"], "catalog")
        self.assertEqual((await self.setup(salon))["progress"], 100)

    async def test_publication_and_admin_review_use_same_live_checks(self):
        url, oid = await self.create_business("Retail")
        await self.profile(url)
        item = await self.add_item(url)
        await self.db.tenants.update_one({"_id": oid}, {"$set": {"websiteSettings.templateCode": "invalid"}})
        self.assertEqual((await self.setup(url))["nextStep"], "storefront")
        await self.request("POST", url + "/publish", expected=422)
        await self.request("PUT", "admin/" + url, headers=self.admin, json={"websiteStatus": "published"}, expected=422)
        await self.request("PUT", url, json={"websiteSettings": {"templateCode": "catalog"}})
        decision = "admin/" + url + "/website-request/decision"
        self.assertTrue((await self.setup(url))["readyForReview"])
        self.assertNotEqual((await self.setup(url))["websiteStatus"], "published")
        await self.request("POST", url + "/publish")
        self.assertEqual((await self.setup(url))["websiteStatus"], "pending_review")
        await self.request("POST", decision, json={"status": "approved"}, expected=403)
        await self.request("PUT", url + "/items/" + item, json={"status": "inactive"})
        await self.request("POST", decision, headers=self.admin, json={"status": "approved"}, expected=409)
        await self.request("POST", decision, headers=self.admin, json={"status": "rejected", "note": "Restore your catalog."})
        self.assertEqual((await self.setup(url))["approvalStatus"], "rejected")
        await self.request("PUT", url + "/items/" + item, json={"status": "active"})
        await self.request("POST", url + "/publish")
        await self.request("POST", decision, headers=self.admin, json={"status": "approved"})
        status = await self.setup(url)
        self.assertEqual((status["progress"], status["approvalStatus"], status["websiteStatus"], status["businessStatus"]),
                         (100, "approved", "published", "active"))

    async def test_informational_store_uses_existing_sections_and_module_state(self):
        url, oid = await self.create_business("Mixed")
        await self.profile(url)
        self.assertEqual((await self.setup(url))["nextStep"], "catalog")
        await self.request("PUT", url, json={"websiteSettings": {"templateCode": "default", "sections": [
            {"type": "hero"}, {"type": "catalog", "visible": False}, {"type": "contact"}]}})
        state = await self.setup(url)
        self.assertFalse(state["steps"][1]["applicable"])
        self.assertEqual((state["totalSteps"], state["progress"]), (3, 100))
        # The mirrored tenant code still says enabled, but the authoritative module record has changed.
        await self.db.tenant_modules.update_one({"tenantId": oid, "moduleCode": "website_builder"},
                                               {"$set": {"status": "disabled"}})
        self.assertEqual((await self.setup(url))["nextStep"], "launch")
        await self.request("POST", url + "/publish", expected=403)
        await self.db.tenant_modules.update_one({"tenantId": oid, "moduleCode": "website_builder"},
                                               {"$set": {"status": "enabled"}})
        await self.request("POST", url + "/publish")
        self.assertEqual((await self.setup(url))["websiteStatus"], "pending_review")
