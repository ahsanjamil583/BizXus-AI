"""Persistence/security tests against a uniquely named LOCAL database; never Atlas."""
import io
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from bson import ObjectId
from fastapi import FastAPI, HTTPException
from motor.motor_asyncio import AsyncIOMotorClient
from PIL import Image

from app.api.v1.router import api_router
from app.core import security
from app.core.config import Settings
from app.core.public_views import public_business_view
from app.db import mongodb


@unittest.skipUnless(os.environ.get("RUN_PROFILE_MONGO_TESTS") == "1", "Explicit opt-in required for disposable local Mongo tests")
class ProfileSettingsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.name = "bizxus_profile_test_" + uuid4().hex
        self.mongo = AsyncIOMotorClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=2000)
        self.db = self.mongo[self.name]
        await self.db.users.create_index("email", unique=True, sparse=True)
        await self.db.users.create_index("phone", unique=True, sparse=True)
        self.config = Settings(_env_file=None, mongodb_uri="mongodb://127.0.0.1:27017", multi_instance_mode=False,
                               otp_demo_mode=False, otp_resend_cooldown_seconds=1, otp_max_attempts=3,
                               jwt_secret_key="disposable-profile-test-signing-key-" * 3, bcrypt_rounds=4,
                               upload_storage_provider="gridfs")
        self.patches = [patch.object(mongodb, "database", self.db), patch.object(security, "settings", self.config),
                        patch("app.services.profile_service.settings", self.config),
                        patch("app.services.profile_service.should_use_email_demo_delivery", return_value=False),
                        patch("app.services.tenant_service.index_tenant_profile_for_rag", AsyncMock()),
                        patch("app.services.customer_auth_service.sync_registered_customer_records", AsyncMock()),
                        patch("app.services.upload_store.settings", self.config)]
        for item in self.patches:
            item.start()
        self.addAsyncCleanup(self.cleanup)
        self.password = "Distinct!4829Strong"
        self.users = {}
        now = datetime.now(timezone.utc)
        for role in ("owner", "other", "admin", "customer", "cashier"):
            user = {"_id": ObjectId(), "fullName": f"Test {role}", "email": f"{role}@example.com",
                    "accountType": "customer" if role == "customer" else "cashier" if role == "cashier" else "business_owner",
                    "globalRole": "platform_admin" if role == "admin" else "user", "status": "active",
                    "passwordHash": security.hash_password(self.password), "createdAt": now, "updatedAt": now}
            await self.db.users.insert_one(user)
            self.users[role] = user
        await self.db.customer_profiles.insert_one({"userId": str(self.users["customer"]["_id"]), "phone": "", "defaultAddress": {},
                                                  "savedAddresses": [], "preferences": {}, "createdAt": now, "updatedAt": now})
        self.category = {"_id": ObjectId(), "name": "Retail", "slug": "profile-retail", "isActive": True}
        await self.db.business_categories.insert_one(self.category)
        self.tenant = {"_id": ObjectId(), "ownerUserId": self.users["owner"]["_id"], "name": "Approved Store", "slug": "approved-store",
                       "status": "active", "websiteStatus": "published", "websiteApprovalStatus": "approved",
                       "settings": {"planCode": "starter", "publicVisibility": True, "categoryHints": {"fulfillment": {"allowedTypes": ["none", "delivery", "pickup"]}}},
                       "websiteSettings": {}, "createdAt": now, "updatedAt": now}
        await self.db.tenants.insert_one(self.tenant)
        self.tenant_url = f"/api/v1/tenants/{self.tenant['_id']}"
        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")

    async def cleanup(self):
        if hasattr(self, "http"):
            await self.http.aclose()
        for item in reversed(self.patches):
            item.stop()
        assert self.name.startswith("bizxus_profile_test_") and self.name != "bizxus_ai"
        await self.mongo.drop_database(self.name)
        self.mongo.close()

    def headers(self, role):
        return {"Authorization": "Bearer " + security.create_access_token(self.users[role])}

    def profile_url(self, role):
        return "/api/v1/customer/auth/personal-profile" if role == "customer" else "/api/v1/auth/profile"

    async def test_all_roles_save_only_their_own_personal_profile(self):
        for role in ("owner", "admin", "customer"):
            result = await self.http.put(self.profile_url(role), headers=self.headers(role), json={"fullName": "Updated " + role, "phone": ""})
            self.assertEqual(result.status_code, 200, result.text)
            saved = await self.db.users.find_one({"_id": self.users[role]["_id"]})
            self.assertEqual(saved["fullName"], "Updated " + role)
            self.assertEqual(saved["globalRole"], self.users[role]["globalRole"])
        self.assertEqual((await self.db.users.find_one({"_id": self.users["other"]["_id"]}))["fullName"], "Test other")

    async def test_protected_fields_and_cross_role_namespaces_rejected(self):
        for protected in ("globalRole", "status", "tenantId", "email", "isPhoneVerified", "passwordHash", "profilePhoto", "userId"):
            result = await self.http.put(self.profile_url("owner"), headers=self.headers("owner"), json={"fullName": "Valid Name", protected: "injected"})
            self.assertEqual(result.status_code, 422)
        for role, url in (("customer", self.profile_url("owner")), ("owner", self.profile_url("customer")), ("cashier", self.profile_url("owner"))):
            self.assertEqual((await self.http.put(url, headers=self.headers(role), json={"fullName": "Valid Name"})).status_code, 403)
        self.assertEqual((await self.http.put(self.profile_url("owner"), json={"fullName": "Valid Name"})).status_code, 401)

    async def test_phone_uniqueness_verification_and_clear(self):
        await self.db.users.update_one({"_id": self.users["owner"]["_id"]}, {"$set": {"phone": "03001234567", "isPhoneVerified": True}})
        payload = {"fullName": "Customer Updated", "phone": "03001234567"}
        self.assertEqual((await self.http.put(self.profile_url("customer"), headers=self.headers("customer"), json=payload)).status_code, 409)
        payload["phone"] = "03007654321"
        result = await self.http.put(self.profile_url("owner"), headers=self.headers("owner"), json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.json()["data"]["isPhoneVerified"])
        payload["phone"] = ""
        self.assertEqual((await self.http.put(self.profile_url("owner"), headers=self.headers("owner"), json=payload)).status_code, 200)
        self.assertNotIn("phone", await self.db.users.find_one({"_id": self.users["owner"]["_id"]}))

    async def start_email(self, role="owner", email="new@example.com"):
        sent = {}
        def send(**kwargs):
            sent.update(kwargs)
        with patch("app.services.profile_service.send_otp_email", side_effect=send):
            result = await self.http.post(self.profile_url(role) + "/email/request", headers=self.headers(role), json={"email": email, "currentPassword": self.password})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertNotIn("code", result.json()["data"])
        return result.json()["data"]["challengeId"], sent["code"]

    async def test_verified_email_keeps_old_until_confirmation_and_rotates_sessions(self):
        challenge, code = await self.start_email(email="NEW@example.com")
        stored = await self.db.users.find_one({"_id": self.users["owner"]["_id"]})
        self.assertEqual(stored["email"], "owner@example.com")
        self.assertNotIn(code, str(stored["pendingEmailChange"]))
        body = {"challengeId": challenge, "code": code}
        url = self.profile_url("owner") + "/email/confirm"
        self.assertEqual((await self.http.post(url, headers=self.headers("other"), json=body)).status_code, 400)
        result = await self.http.post(url, headers=self.headers("owner"), json=body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["data"]["user"]["email"], "new@example.com")
        self.assertTrue(result.json()["data"]["user"]["isEmailVerified"])
        new_headers = {"Authorization": "Bearer " + result.json()["data"]["accessToken"]}
        self.assertEqual((await self.http.get("/api/v1/auth/me", headers=self.headers("owner"))).status_code, 401)
        self.assertEqual((await self.http.get("/api/v1/auth/me", headers=new_headers)).status_code, 200)
        self.assertEqual((await self.http.post(url, headers=new_headers, json=body)).status_code, 400)

    async def test_email_attempt_limit_expiry_and_resend_cooldown(self):
        challenge, code = await self.start_email()
        repeat = await self.http.post(self.profile_url("owner") + "/email/request", headers=self.headers("owner"), json={"email": "new@example.com", "currentPassword": self.password})
        self.assertEqual(repeat.status_code, 429)
        for _ in range(3):
            result = await self.http.post(self.profile_url("owner") + "/email/confirm", headers=self.headers("owner"), json={"challengeId": challenge, "code": "000000" if code != "000000" else "111111"})
            self.assertEqual(result.status_code, 400)
        self.assertEqual((await self.http.post(self.profile_url("owner") + "/email/confirm", headers=self.headers("owner"), json={"challengeId": challenge, "code": code})).status_code, 429)
        await self.db.users.update_one({"_id": self.users["owner"]["_id"]}, {"$set": {"pendingEmailChange.expiresAt": datetime.now(timezone.utc) - timedelta(seconds=1)}})
        self.assertEqual((await self.http.post(self.profile_url("owner") + "/email/confirm", headers=self.headers("owner"), json={"challengeId": challenge, "code": code})).status_code, 400)

    async def test_email_duplicates_password_and_delivery_failure_leave_email_intact(self):
        url = self.profile_url("owner") + "/email/request"
        for body, expected in (({"email": "customer@example.com", "currentPassword": self.password}, 409), ({"email": "new@example.com", "currentPassword": "wrong"}, 400)):
            self.assertEqual((await self.http.post(url, headers=self.headers("owner"), json=body)).status_code, expected)
        with patch("app.services.profile_service.send_otp_email", side_effect=HTTPException(502, "Email unavailable")):
            self.assertEqual((await self.http.post(url, headers=self.headers("owner"), json={"email": "new@example.com", "currentPassword": self.password})).status_code, 502)
        stored = await self.db.users.find_one({"_id": self.users["owner"]["_id"]})
        self.assertEqual(stored["email"], "owner@example.com")
        self.assertNotIn("pendingEmailChange", stored)
        with patch("app.services.profile_service.should_use_email_demo_delivery", return_value=True):
            self.assertEqual((await self.http.post(url, headers=self.headers("owner"), json={"email": "new@example.com", "currentPassword": self.password})).status_code, 503)

    async def test_customer_addresses_persist_and_reject_nested_protected_fields(self):
        url = "/api/v1/customer/auth/profile"
        payload = {"defaultAddress": {"line1": "Street 1", "city": "Lahore"}, "savedAddresses": [{"label": "Home", "line1": "Street 2", "city": "Karachi"}]}
        result = await self.http.put(url, headers=self.headers("customer"), json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        me = await self.http.get("/api/v1/customer/auth/me", headers=self.headers("customer"))
        self.assertEqual(me.json()["data"]["profile"]["savedAddresses"][0]["city"], "Karachi")
        payload["savedAddresses"][0]["userId"] = "other"
        self.assertEqual((await self.http.put(url, headers=self.headers("customer"), json=payload)).status_code, 422)

    async def test_password_changes_enforce_policy_and_current_password(self):
        for role in ("owner", "admin", "customer"):
            url = "/api/v1/customer/auth/password/change" if role == "customer" else "/api/v1/auth/password/change"
            for current, new, expected in (("wrong", "Strong!9462Unique", 401), (self.password, "weak", 422), (self.password, "Strong!9462Unique", 200)):
                result = await self.http.post(url, headers=self.headers(role), json={"currentPassword": current, "newPassword": new})
                self.assertEqual(result.status_code, expected, result.text)
            stored = await self.db.users.find_one({"_id": self.users[role]["_id"]})
            self.assertTrue(security.verify_password("Strong!9462Unique", stored["passwordHash"]))

    async def test_published_identity_queued_routine_changes_immediate_and_public_safe(self):
        result = await self.http.put(self.tenant_url, headers=self.headers("owner"), json={"name": "Proposed Store", "businessCategoryId": str(self.category["_id"]), "description": "New public description"})
        self.assertEqual(result.status_code, 200, result.text)
        data = result.json()["data"]
        self.assertEqual(data["name"], "Approved Store")
        self.assertEqual(data["description"], "New public description")
        self.assertEqual(data["identityReview"]["status"], "pending")
        stored = await self.db.tenants.find_one({"_id": self.tenant["_id"]})
        public = public_business_view(stored)
        self.assertNotIn("identityReview", public)
        self.assertEqual(public["name"], "Approved Store")
        self.assertEqual(public["websiteStatus"], "published")
        # Ordinary saves must not clear pending requests.
        await self.http.put(self.tenant_url, headers=self.headers("owner"), json={"description": "Routine save"})
        self.assertEqual((await self.db.tenants.find_one({"_id": self.tenant["_id"]}))["identityReview"]["requestId"], data["identityReview"]["requestId"])

    async def queue_identity(self):
        result = await self.http.put(self.tenant_url, headers=self.headers("owner"), json={"name": "Proposed Store"})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["data"]["identityReview"]["requestId"]

    async def test_identity_admin_only_review_approval_and_stale_decisions(self):
        queued = await self.http.put(self.tenant_url, headers=self.headers("owner"), json={"name": "Proposed Store", "businessCategoryId": str(self.category["_id"])})
        self.assertEqual(queued.status_code, 200, queued.text)
        request_id = queued.json()["data"]["identityReview"]["requestId"]
        url = f"/api/v1/admin/tenants/{self.tenant['_id']}/identity-request/decision"
        body = {"requestId": request_id, "status": "approved", "note": "Reviewed"}
        self.assertEqual((await self.http.post(url, headers=self.headers("owner"), json=body)).status_code, 403)
        body["requestId"] = "0" * 32
        self.assertEqual((await self.http.post(url, headers=self.headers("admin"), json=body)).status_code, 409)
        body["requestId"] = request_id
        result = await self.http.post(url, headers=self.headers("admin"), json=body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["data"]["name"], "Proposed Store")
        self.assertEqual(result.json()["data"]["slug"], "approved-store")
        self.assertEqual(result.json()["data"]["websiteStatus"], "published")
        self.assertEqual(result.json()["data"]["businessCategoryId"], str(self.category["_id"]))
        self.assertEqual(result.json()["data"]["settings"]["categoryHints"]["categoryName"], "Retail")
        self.assertEqual((await self.http.post(url, headers=self.headers("admin"), json=body)).status_code, 409)

    async def test_identity_rejection_and_unpublished_bypass_prevented(self):
        request_id = await self.queue_identity()
        result = await self.http.post(f"/api/v1/admin/tenants/{self.tenant['_id']}/identity-request/decision", headers=self.headers("admin"), json={"requestId": request_id, "status": "rejected", "note": "Please clarify"})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["data"]["name"], "Approved Store")
        await self.db.tenants.update_one({"_id": self.tenant["_id"]}, {"$set": {"websiteStatus": "unpublished"}})
        await self.queue_identity()
        self.assertEqual((await self.db.tenants.find_one({"_id": self.tenant["_id"]}))["name"], "Approved Store")

    async def test_tenant_isolation_protected_fields_and_preferences(self):
        for role in ("other", "customer", "cashier"):
            self.assertIn((await self.http.put(self.tenant_url, headers=self.headers(role), json={"description": "intrusion"})).status_code, (403, 404))
        for body, expected in (({"status": "active"}, 422), ({"identityReview": {}}, 422), ({"settings": {"planCode": "scale"}}, 403), ({"settings": {"categoryHints": {"fulfillment": {"allowedTypes": ["delivery"]}}}}, 403)):
            self.assertEqual((await self.http.put(self.tenant_url, headers=self.headers("owner"), json=body)).status_code, expected)
        result = await self.http.put(self.tenant_url, headers=self.headers("owner"), json={"businessDetails": {"openingHours": "Mon–Fri 9–5", "website": "https://example.com", "fulfillmentTypes": ["pickup"]}})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["data"]["businessDetails"]["fulfillmentTypes"], ["pickup"])
        invalid = await self.http.put(self.tenant_url, headers=self.headers("owner"), json={"businessDetails": {"website": "javascript:alert(1)"}})
        self.assertEqual(invalid.status_code, 422)
        from app.services.category_config_service import validate_tenant_fulfillment
        saved = await self.db.tenants.find_one({"_id": self.tenant["_id"]})
        with self.assertRaises(HTTPException):
            validate_tenant_fulfillment(saved, {"type": "delivery"})

    async def test_image_validation_storage_and_logo_tenant_permissions(self):
        output = io.BytesIO()
        Image.new("RGB", (16, 16), "blue").save(output, "PNG")
        with patch("app.services.storage_service.settings", self.config):
            for role in ("owner", "admin", "customer"):
                result = await self.http.post(self.profile_url(role) + "/photo", headers=self.headers(role), files={"file": ("avatar.png", output.getvalue(), "image/png")})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertTrue(result.json()["data"]["profilePhoto"]["url"].startswith("/uploads/profiles/"))
            result = await self.http.post(self.profile_url("owner") + "/photo", headers=self.headers("owner"), files={"file": ("fake.png", b"<script>bad</script>", "image/png")})
            self.assertEqual(result.status_code, 422)
            self.assertEqual((await self.http.post(self.tenant_url + "/logo", headers=self.headers("other"), files={"file": ("logo.png", output.getvalue(), "image/png")})).status_code, 404)
            result = await self.http.post(self.tenant_url + "/logo", headers=self.headers("owner"), files={"file": ("logo.png", output.getvalue(), "image/png")})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertTrue(result.json()["data"]["logo"]["url"].startswith("/uploads/business-logos/"))

    async def test_admin_new_email_does_not_recreate_bootstrap_account(self):
        from app.db.seeders.seed_admin import seed_default_admin
        challenge, code = await self.start_email("admin", "changed-admin@example.com")
        result = await self.http.post(self.profile_url("admin") + "/email/confirm", headers=self.headers("admin"),
                                      json={"challengeId": challenge, "code": code})
        self.assertEqual(result.status_code, 200, result.text)
        with (patch("app.db.seeders.seed_admin.settings", self.config),
              patch("app.db.seeders.seed_admin.get_mongo_status", AsyncMock(return_value={"connected": True})),
              patch.multiple(self.config, default_admin_full_name="Bootstrap Admin", default_admin_email="admin@example.com",
                             default_admin_phone="03001112233", default_admin_password=self.password)):
            await seed_default_admin()
        self.assertEqual(await self.db.users.count_documents({}), 5)
        self.assertIsNone(await self.db.users.find_one({"email": "admin@example.com"}))
