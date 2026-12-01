"""Opt-in real HTTP tests: two backend processes, one disposable Mongo database.

Defaults to local MongoDB. An Atlas test needs an explicit CROSS_INSTANCE_TEST_URI
with permission to create/drop a NEW test database. Never uses settings.mongodb_uri.
"""
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import bcrypt
import httpx
from bson import ObjectId
from pymongo import MongoClient


@unittest.skipUnless(os.environ.get("RUN_CROSS_INSTANCE_TESTS") == "1", "Set RUN_CROSS_INSTANCE_TESTS=1 for two-process integration tests")
class CrossInstanceMongoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Atlas free/shared tiers limit database names to 38 bytes.
        cls.database_name = "bizxus_xinst_test_" + uuid4().hex[:16]
        cls.mongo = MongoClient(os.environ.get("CROSS_INSTANCE_TEST_URI", "mongodb://127.0.0.1:27017"), serverSelectionTimeoutMS=5000)
        cls.processes = []
        cls.logs = []
        cls.temp = tempfile.TemporaryDirectory(prefix="bizxus_cross_instance_")
        cls.addClassCleanup(cls.cleanup)
        cls.mongo.admin.command("ping")
        cls.db = cls.mongo[cls.database_name]
        cls.http = httpx.Client(timeout=60, trust_env=False)
        cls.password = "Shared!" + secrets.token_hex(12)
        cls.sequence = 0
        key = secrets.token_urlsafe(48)
        cls.urls = []
        backend = Path(__file__).resolve().parents[1]
        for name in ("a", "b"):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            env = dict(os.environ)
            env.update({
                "MONGODB_URI": os.environ.get("CROSS_INSTANCE_TEST_URI", "mongodb://127.0.0.1:27017"),
                "MONGODB_DB_NAME": cls.database_name,
                "MULTI_INSTANCE_MODE": "true" if os.environ.get("CROSS_INSTANCE_TEST_URI", "").startswith("mongodb+srv://") else "false",
                "JWT_SECRET_KEY": key, "JWT_ALGORITHM": "HS256", "APP_ENV": "test",
                "DEFAULT_ADMIN_FULL_NAME": "", "DEFAULT_ADMIN_EMAIL": "",
                "DEFAULT_ADMIN_PHONE": "", "DEFAULT_ADMIN_PASSWORD": "",
                "OPENAI_API_KEY": "", "GROQ_API_KEY": "", "SMTP_HOST": "",
                "SMTP_USERNAME": "", "SMTP_PASSWORD": "", "WHATSAPP_PROVIDER": "mock",
                "STRIPE_SECRET_KEY": "", "REPORT_SCHEDULER_ENABLED": "false",
                "RATE_LIMIT_ENABLED": "false", "UPLOAD_STORAGE_PROVIDER": "gridfs",
                "BCRYPT_ROUNDS": "4", "CHROMA_MODE": "persistent",
                "CHROMA_PERSIST_DIRECTORY": str(Path(cls.temp.name) / f"vectors-{name}"),
                "LOCAL_UPLOAD_DIR": str(Path(cls.temp.name) / f"uploads-{name}"),
                "LOG_DIR": str(Path(cls.temp.name) / f"logs-{name}"),
            })
            log = (Path(cls.temp.name) / f"backend-{name}.log").open("w+", encoding="utf-8")
            cls.logs.append(log)
            process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                cwd=backend, env=env, stdout=log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            cls.processes.append(process)
            url = f"http://127.0.0.1:{port}"
            cls.urls.append(url)
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                try:
                    result = cls.http.get(f"{url}/api/v1/health", timeout=3)
                    if result.status_code == 200 and result.json()["data"]["mongodb"]["connected"]:
                        if result.json()["data"]["mongodb"].get("database") != cls.database_name:
                            raise AssertionError("Backend selected a database other than the disposable test database")
                        break
                except (httpx.HTTPError, KeyError, ValueError):
                    pass
                if process.poll() is not None:
                    log.flush()
                    log.seek(0)
                    raise AssertionError(f"Test backend {name} exited: {log.read()[-4000:]}")
                time.sleep(0.25)
            else:
                raise AssertionError(f"Test backend {name} did not become ready")

    @classmethod
    def cleanup(cls):
        for process in cls.processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        for log in cls.logs:
            log.close()
        if hasattr(cls, "http"):
            cls.http.close()
        assert cls.database_name.startswith("bizxus_xinst_test_") and cls.database_name != "bizxus_ai"
        try:
            cls.mongo.drop_database(cls.database_name)
        finally:
            cls.mongo.close()
            cls.temp.cleanup()

    def request(self, server, method, path, token=None, expected=200, **kwargs):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = self.http.request(method, self.urls[server] + "/api/v1" + path, headers=headers, **kwargs)
        self.assertEqual(response.status_code, expected, response.text[:1000])
        return response

    def owner_and_tenant(self, server, label):
        type(self).sequence += 1
        email = f"{label}-{uuid4().hex[:10]}@example.com"
        session = self.request(server, "POST", "/auth/register", json={
            "fullName": f"Test Owner {label}", "phone": f"0300{self.sequence:07d}",
            "email": email, "password": self.password,
        }).json()["data"]
        tenant = self.request(server, "POST", "/tenants", session["accessToken"], json={
            "name": f"Shared Business {label} {uuid4().hex[:8]}",
            "description": "Isolated cross-instance test business with a public catalog.",
            "address": {"city": "Lahore", "province": "Punjab"},
        }).json()["data"]
        return session, tenant, email

    def customer(self):
        # Fixture only; no email OTP or external delivery is used by this test.
        user_id = ObjectId()
        email = f"customer-{uuid4().hex[:10]}@example.com"
        self.db.users.insert_one({
            "_id": user_id, "fullName": "Isolated Shopper", "email": email,
            "passwordHash": bcrypt.hashpw(self.password.encode(), bcrypt.gensalt(rounds=4)).decode(),
            "accountType": "customer", "globalRole": "user", "status": "active",
            "isEmailVerified": True, "isPhoneVerified": False, "createdAt": datetime.now(UTC),
        })
        self.db.customer_profiles.insert_one({"userId": str(user_id), "phone": "+923001234567", "defaultAddress": {}, "savedAddresses": [], "preferences": {}})
        return self.request(0, "POST", "/customer/auth/login", json={"email": email, "password": self.password}).json()["data"]["accessToken"]

    def publish_fixture(self, tenant):
        # Simulates approved publication only inside this disposable test database.
        self.db.tenants.update_one({"_id": ObjectId(tenant["id"])}, {"$set": {"status": "active", "websiteStatus": "published"}})

    def test_bidirectional_business_marketplace_auth_products_and_orders(self):
        owner_a, business_a, email_a = self.owner_and_tenant(0, "alpha")
        owner_b, business_b, email_b = self.owner_and_tenant(1, "beta")
        a, b = owner_a["accessToken"], owner_b["accessToken"]
        # Tokens minted by one process and accounts created there work on the other.
        self.assertEqual(self.request(1, "GET", f"/tenants/{business_a['id']}", a).json()["data"]["name"], business_a["name"])
        self.assertEqual(self.request(0, "GET", f"/tenants/{business_b['id']}", b).json()["data"]["name"], business_b["name"])
        for server, email in ((1, email_a), (0, email_b)):
            self.request(server, "POST", "/auth/login", json={"email": email, "password": self.password})
        self.request(1, "POST", "/auth/refresh", json={"refreshToken": owner_a["refreshToken"]})

        shopper = self.customer()
        names = {business_a["name"], business_b["name"]}
        self.assertFalse(names.intersection(row["name"] for row in self.request(0, "GET", "/customer/marketplace", shopper).json()["data"]))
        self.publish_fixture(business_a)
        self.publish_fixture(business_b)
        for server in (0, 1):
            response = self.request(server, "GET", "/customer/marketplace", shopper)
            self.assertTrue(names.issubset({row["name"] for row in response.json()["data"]}))
            self.assertEqual(response.headers["cache-control"], "no-store")
        filtered = self.request(1, "GET", "/customer/marketplace", shopper, params={"search": business_a["name"], "city": "lahore"}).json()["data"]
        self.assertEqual([row["id"] for row in filtered], [business_a["id"]])
        self.request(0, "PUT", f"/tenants/{business_a['id']}", a, json={"description": "Updated through Backend A; visible through Backend B."})
        updated = self.request(1, "GET", f"/customer/businesses/{business_a['slug']}", shopper).json()["data"]
        self.assertIn("Updated through Backend A", updated["description"])

        self.request(0, "GET", f"/tenants/{business_b['id']}", a, expected=404)
        self.request(1, "PUT", f"/tenants/{business_a['id']}", b, expected=404, json={"description": "unauthorized"})
        self.request(1, "GET", f"/tenants/{business_a['id']}/items", b, expected=404)
        item = self.request(0, "POST", f"/tenants/{business_a['id']}/items", a, json={"name": "Shared Test Product", "price": 125, "isStockTracked": False}).json()["data"]
        self.assertEqual(self.request(1, "GET", f"/customer/businesses/{business_a['slug']}/items/{item['id']}", shopper).json()["data"]["price"], 125)
        self.request(0, "PUT", f"/tenants/{business_a['id']}/items/{item['id']}", a, json={"price": 150})
        self.assertEqual(self.request(1, "GET", f"/customer/businesses/{business_a['slug']}/items/{item['id']}", shopper).json()["data"]["price"], 150)

        cart = self.request(0, "POST", "/customer/cart/items", shopper, json={"tenantId": business_a["id"], "itemId": item["id"], "quantity": 2}).json()["data"][0]
        order = self.request(1, "POST", "/customer/transactions", shopper, json={
            "tenantId": business_a["id"], "cartVersion": cart["cartVersion"], "checkoutQuote": cart["checkoutQuote"],
            "paymentMethod": "cod", "fulfillment": {"type": "none"},
        }).json()["data"]
        self.assertEqual(order["pricing"]["total"], 300)
        self.assertEqual(self.request(0, "GET", f"/customer/transactions/{order['id']}", shopper).json()["data"]["id"], order["id"])
        transactions = self.request(0, "GET", f"/tenants/{business_a['id']}/transactions", a).json()["data"]
        self.assertIn(order["id"], [row["id"] for row in transactions])
        self.request(1, "GET", f"/tenants/{business_a['id']}/transactions", b, expected=404)

        # Visibility and availability changes propagate without restarting either API.
        for changes in ({"status": "inactive"}, {"status": "active", "websiteStatus": "not_generated"}, {"websiteStatus": "published", "settings.publicVisibility": False}):
            self.db.tenants.update_one({"_id": ObjectId(business_b["id"])}, {"$set": changes})
            visible = self.request(0, "GET", "/customer/marketplace", shopper).json()["data"]
            self.assertNotIn(business_b["id"], [row["id"] for row in visible])
        self.request(0, "PUT", f"/tenants/{business_a['id']}/items/{item['id']}", a, json={"status": "inactive"})
        self.request(1, "GET", f"/customer/businesses/{business_a['slug']}/items/{item['id']}", shopper, expected=404)

    def test_uploads_are_shared_and_private_documents_require_scoped_grants(self):
        owner, tenant, _ = self.owner_and_tenant(0, "files")
        token = owner["accessToken"]
        item = self.request(0, "POST", f"/tenants/{tenant['id']}/items", token, json={"name": "Image Test", "price": 10, "isStockTracked": False}).json()["data"]
        image = b"\x89PNG\r\n\x1a\nisolated-image-bytes"
        updated = self.request(0, "POST", f"/tenants/{tenant['id']}/items/{item['id']}/images", token, files={"file": ("test.png", image, "image/png")}).json()["data"]
        path = updated["images"][-1]["url"]
        self.assertEqual(self.http.get(self.urls[1] + path).content, image)
        self.assertFalse((Path(self.temp.name) / "uploads-b" / path.removeprefix("/uploads/")).exists())

        contents = b"Returns are accepted within thirty days with a receipt."
        document = self.request(0, "POST", f"/tenants/{tenant['id']}/knowledge-base/upload", token, files={"file": ("returns.txt", contents, "text/plain")}).json()["data"]["document"]
        signed = document["metadata"]["storage"]["url"]
        self.assertEqual(document["metadata"]["storage"]["provider"], "gridfs")
        self.assertEqual(self.http.get(self.urls[1] + signed).content, contents)
        self.assertEqual(self.http.get(self.urls[1] + signed.split("?")[0]).status_code, 403)
        self.assertEqual(self.http.get(self.urls[1] + signed.replace(tenant["id"], str(ObjectId()), 1)).status_code, 403)
        outsider, _, _ = self.owner_and_tenant(1, "outsider")
        self.request(1, "GET", f"/tenants/{tenant['id']}/knowledge-base/{document['id']}", outsider["accessToken"], expected=404)
        # Backend B has a separate empty vector directory; Mongo knowledge still answers.
        answer = self.request(1, "POST", f"/tenants/{tenant['id']}/knowledge-base/test-question", token, json={"question": "returns receipt"}).json()["data"]
        self.assertTrue(any(row.get("title") == "returns" for row in answer["ragSources"]), answer["ragSources"])
        self.request(1, "POST", f"/tenants/{tenant['id']}/knowledge-base/reindex", token)
        self.request(0, "PUT", f"/tenants/{tenant['id']}/knowledge-base/{document['id']}", token, json={
            "content": "Returns are accepted within seven days with a receipt.",
            "metadata": {"storage": {"fileId": "knowledge-base/another-tenant/private.txt"}},
        })
        latest = self.request(1, "GET", f"/tenants/{tenant['id']}/knowledge-base/{document['id']}", token).json()["data"]["document"]
        self.assertEqual(latest["metadata"]["storage"]["fileId"], document["metadata"]["storage"]["fileId"])
        answer = self.request(1, "POST", f"/tenants/{tenant['id']}/knowledge-base/test-question", token, json={"question": "returns receipt"}).json()["data"]
        self.assertIn("seven", str(answer["ragSources"]))
        self.assertNotIn("thirty", str(answer["ragSources"]))
        self.request(1, "DELETE", f"/tenants/{tenant['id']}/knowledge-base/{document['id']}", token)
        self.assertEqual(self.http.get(self.urls[0] + signed).status_code, 404)
