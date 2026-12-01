"""Persistent checkout and shared cart regressions with real MongoDB and HTTP processes."""

import asyncio
import contextlib
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import httpx
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError

from scripts.reconcile_active_carts import merge_active_carts
from tests.local_mongo import local_test_mongo_uri
from tests.preview_fixtures import PASSWORD, seed_preview_records


@unittest.skipUnless(os.environ.get("RUN_ATOMIC_CHECKOUT_TESTS") == "1", "Set RUN_ATOMIC_CHECKOUT_TESTS=1 with a loopback MongoDB replica set")
class AtomicCheckoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.uri = local_test_mongo_uri()
        cls.mongo = MongoClient(cls.uri, serverSelectionTimeoutMS=4000)
        cls.addClassCleanup(cls.mongo.close)
        if not cls.mongo.admin.command("hello").get("setName"):
            raise AssertionError("These tests require a loopback MongoDB replica set.")
        cls.database_name = "bizxus_preview_test_" + uuid4().hex[:16]
        cls.addClassCleanup(cls.mongo.drop_database, cls.database_name)
        cls.db = cls.mongo[cls.database_name]
        cls.temp = tempfile.TemporaryDirectory(prefix="bizxus_checkout_")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.key = secrets.token_urlsafe(48)
        cls.url, _ = cls.launch()
        cls.second_url, _ = cls.launch()
        cls.fixture = asyncio.run(cls.seed())

    @classmethod
    async def seed(cls):
        client = AsyncIOMotorClient(cls.uri)
        try:
            db = client[cls.database_name]
            data = await seed_preview_records(db)
            await db.tenants.update_many({}, {"$set": {"status": "active", "websiteStatus": "published"}})
            user = data["users"]["customer"]
            await db.customer_profiles.insert_one({"userId": str(user["_id"]), "phone": user["phone"]})
            return data
        finally:
            client.close()

    @classmethod
    def launch(cls, fault=""):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        run = Path(cls.temp.name) / str(port)
        run.mkdir()
        log = (run / "server.log").open("w+", encoding="utf8")
        cls.addClassCleanup(log.close)
        env = {**os.environ, "MONGODB_URI": cls.uri, "MONGODB_DB_NAME": cls.database_name,
               "APP_ENV": "test", "MULTI_INSTANCE_MODE": "false", "JWT_SECRET_KEY": cls.key,
               "BIZXUS_CHECKOUT_FAULT_TEST": "1", "BIZXUS_CHECKOUT_INTERRUPT": fault,
               "BCRYPT_ROUNDS": "4", "OPENAI_API_KEY": "", "GROQ_API_KEY": "", "STRIPE_SECRET_KEY": "",
               "STRIPE_WEBHOOK_SECRET": "", "SMTP_HOST": "", "WHATSAPP_PROVIDER": "mock",
               "DEFAULT_ADMIN_EMAIL": "", "DEFAULT_ADMIN_PASSWORD": "", "DEFAULT_ADMIN_PHONE": "",
               "RATE_LIMIT_ENABLED": "false", "REPORT_SCHEDULER_ENABLED": "false", "LOG_DIR": str(run / "logs"),
               "LOCAL_UPLOAD_DIR": str(run / "uploads"), "CHROMA_PERSIST_DIRECTORY": str(run / "vectors")}
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "tests.checkout_fault_app:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=Path(__file__).resolve().parents[1], env=env, stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        cls.addClassCleanup(cls.stop, process)
        url = f"http://127.0.0.1:{port}/api/v1"
        with httpx.Client(timeout=3, trust_env=False) as client:
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                try:
                    response = client.get(url + "/health")
                    if response.is_success and response.json()["data"]["mongodb"]["database"] == cls.database_name:
                        return url, process
                except httpx.HTTPError:
                    pass
                if process.poll() is not None:
                    break
                time.sleep(.2)
        log.seek(0)
        raise AssertionError(log.read()[-5000:])

    @staticmethod
    def stop(process):
        if process.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=10)
            else:
                process.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=15)
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    def setUp(self):
        assert self.database_name.startswith("bizxus_preview_test_")
        for name in ("carts", "conversations", "messages", "transactions", "inventory_movements"):
            self.db[name].delete_many({})
        self.db.items.update_many({}, {"$set": {"stock.reservedQuantity": 2}})
        self.shop = self.fixture["tenant"]["_id"]
        self.widget = self.fixture["items"][0]["_id"]
        self.customer = self.fixture["users"]["customer"]["_id"]
        self.http = httpx.Client(timeout=95, trust_env=False)
        self.addCleanup(self.http.close)
        response = self.http.post(self.url + "/customer/auth/login", json={
            "email": self.fixture["users"]["customer"]["email"], "password": PASSWORD})
        self.assertEqual(response.status_code, 200, response.text)
        tokens = response.json()["data"]
        self.headers = {"Authorization": "Bearer " + (tokens.get("accessToken") or tokens["access_token"])}
        self.chat = "/customer/businesses/preview-shop/chat"
        self.cart_scope = {"tenantId": self.shop, "customerUserId": self.customer}

    def request(self, method, path, *, url=None, body=None, expected=200):
        response = self.http.request(method, (url or self.url) + path, headers=self.headers, json=body)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json().get("data")

    def add(self, url=None, *, quantity=1, tenant=None, item=None):
        return self.request("POST", "/customer/cart/items", url=url, body={
            "tenantId": str(tenant or self.shop), "itemId": str(item or self.widget), "quantity": quantity,
        })

    def review(self):
        context = self.request("GET", self.chat)["context"]
        seed = {"conversationId": context["conversationId"], "contextRevision": context["revision"]}
        review = self.request("POST", self.chat + "/checkout/review", body={
            **seed, "paymentMethod": "cod", "fulfillment": {"type": "none"}})
        return {**seed, "reviewId": review["reviewId"]}

    def confirm(self, payload, url=None, expected=200):
        return self.request("POST", self.chat + "/checkout/confirm", url=url, body=payload, expected=expected)

    def check_stock(self, reserved, movements, orders):
        self.assertEqual(self.db.items.find_one({"_id": self.widget})["stock"]["reservedQuantity"], reserved)
        self.assertEqual(self.db.inventory_movements.count_documents({"tenantId": self.shop}), movements)
        self.assertEqual(self.db.transactions.count_documents(self.cart_scope), orders)

    def test_first_cart_additions_share_one_cart_across_processes(self):
        with ThreadPoolExecutor(max_workers=2) as workers:
            calls = [workers.submit(self.add, url, quantity=quantity)
                     for url, quantity in ((self.url, 2), (self.second_url, 3))]
            for call in calls:
                call.result()
        active = list(self.db.carts.find({**self.cart_scope, "status": "active"}))
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["items"][0]["quantity"], 5)
        with self.assertRaises(DuplicateKeyError):
            self.db.carts.insert_one({**self.cart_scope, "status": "active", "items": []})

    def test_cross_instance_confirm_and_retry_leave_second_business_cart(self):
        self.add(quantity=2)
        other = self.fixture["otherTenant"]["_id"]
        self.add(tenant=other, item=self.fixture["items"][3]["_id"])
        review = self.review()
        with ThreadPoolExecutor(max_workers=2) as workers:
            a = workers.submit(self.confirm, review, self.url)
            b = workers.submit(self.confirm, review, self.second_url)
            self.assertEqual(a.result()["id"], b.result()["id"])
        self.check_stock(4, 1, 1)
        self.assertEqual(self.db.carts.count_documents({"tenantId": other, "status": "active"}), 1)

    def test_simultaneous_line_quantity_updates_do_not_overwrite_each_other(self):
        self.add()
        cart = self.add(item=self.fixture["items"][1]["_id"])[0]
        first, second = [line["lineId"] for line in cart["items"]]

        def update(url, line, quantity):
            return self.http.put(url + "/customer/cart/items/" + line,
                headers=self.headers, json={"quantity": quantity})

        with ThreadPoolExecutor(max_workers=2) as workers:
            jobs = [workers.submit(update, url, line, quantity) for url, line, quantity
                    in ((self.url, first, 3), (self.second_url, second, 4))]
            results = [job.result() for job in jobs]
        self.assertIn(200, [result.status_code for result in results])
        for result, line, quantity in zip(results, (first, second), (3, 4), strict=True):
            self.assertIn(result.status_code, (200, 409), result.text)
            if result.status_code == 409:
                self.request("PUT", f"/customer/cart/items/{line}", body={"quantity": quantity})
        active = self.db.carts.find_one({**self.cart_scope, "status": "active"})
        self.assertEqual({line["lineId"]: line["quantity"] for line in active["items"]}, {first: 3, second: 4})

    def test_conventional_and_ai_checkout_cannot_both_consume_the_cart(self):
        cart = self.add(quantity=2)[0]
        review = self.review()
        body = {"tenantId": str(self.shop), "cartVersion": cart["cartVersion"], "checkoutQuote": cart["checkoutQuote"], "paymentMethod": "cod",
                "fulfillment": {"type": "none"}}
        with ThreadPoolExecutor(max_workers=2) as workers:
            standard = workers.submit(self.http.post, self.url + "/customer/transactions",
                                      headers=self.headers, json=body)
            chat = workers.submit(self.http.post, self.second_url + self.chat + "/checkout/confirm",
                                  headers=self.headers, json=review)
            self.assertEqual(sorted([standard.result().status_code, chat.result().status_code]), [200, 409])
        self.check_stock(4, 1, 1)

    def test_normal_checkout_token_replays_old_order_after_new_cart_and_blocks_other_checkout(self):
        cart = self.add(quantity=2)[0]
        review = self.review()
        body = {"tenantId": str(self.shop), "cartVersion": cart["cartVersion"], "checkoutQuote": cart["checkoutQuote"], "paymentMethod": "cod",
                "fulfillment": {"type": "none"}}
        result = self.request("POST", "/customer/transactions", body=body)
        self.add(self.second_url)
        replay = self.request("POST", "/customer/transactions", url=self.second_url, body=body)
        self.assertEqual(replay["id"], result["id"])
        self.confirm(review, expected=409)
        self.check_stock(4, 1, 1)
        self.assertEqual(self.db.carts.find_one({**self.cart_scope, "status": "active"})["items"][0]["quantity"], 1)

    def test_conventional_checkout_requires_a_fresh_quote_after_repricing(self):
        cart = self.add(quantity=2)[0]
        item = self.db.items.find_one({"_id": self.widget})
        self.addCleanup(self.db.items.update_one, {"_id": self.widget}, {"$set": {"price": item["price"]}})
        self.db.items.update_one({"_id": self.widget}, {"$inc": {"price": 50}})
        body = {"tenantId": str(self.shop), "cartVersion": cart["cartVersion"], "checkoutQuote": cart["checkoutQuote"],
                "paymentMethod": "cod", "fulfillment": {"type": "none"}}
        self.request("POST", "/customer/transactions", body=body, expected=409)
        self.check_stock(2, 0, 0)
        refreshed = self.request("GET", "/customer/cart")[0]
        self.assertEqual(refreshed["cartVersion"], cart["cartVersion"])
        self.assertNotEqual(refreshed["checkoutQuote"], cart["checkoutQuote"])
        result = self.request("POST", "/customer/transactions", body={**body, "checkoutQuote": refreshed["checkoutQuote"]})
        self.assertEqual(result["pricing"]["total"], refreshed["checkoutSubtotal"])
        self.check_stock(4, 1, 1)

    def test_review_rejects_cart_changed_and_back_to_same_contents(self):
        cart = self.add()[0]
        review = self.review()
        line = cart["items"][0]["lineId"]
        for quantity in (2, 1):
            self.request("PUT", f"/customer/cart/items/{line}", url=self.second_url, body={"quantity": quantity})
        self.confirm(review, expected=409)
        self.check_stock(2, 0, 0)

    def test_ai_proposal_rejects_normal_cart_addition_before_yes(self):
        context = self.request("GET", self.chat)["context"]
        data = {"conversationId": context["conversationId"], "contextRevision": context["revision"]}
        offered = self.request("POST", self.chat + "/messages", body={**data, "messageText": "Add two Preview Widget to my cart"})
        data["contextRevision"] = offered["context"]["revision"]
        conversation = self.db.conversations.find_one({"_id": ObjectId(context["conversationId"])})
        self.assertTrue(conversation["pendingBasketConfirmation"]["actions"])
        self.add(self.second_url)
        latest = self.request("POST", self.chat + "/messages", body={**data, "messageText": "Yes"})
        self.assertIn("cart changed", latest["messages"][-1]["messageText"].lower())
        self.assertEqual(self.db.carts.find_one({**self.cart_scope, "status": "active"})["items"][0]["quantity"], 1)

    def test_confirmed_ai_proposal_only_applies_once(self):
        context = self.request("GET", self.chat)["context"]
        data = {"conversationId": context["conversationId"], "contextRevision": context["revision"]}
        offered = self.request("POST", self.chat + "/messages", body={**data, "messageText": "Add two Preview Widget to my cart"})
        data["contextRevision"] = offered["context"]["revision"]
        self.request("POST", self.chat + "/messages", url=self.second_url, body={**data, "messageText": "Yes"})
        self.request("POST", self.chat + "/messages", body={**data, "messageText": "Yes"})
        self.assertEqual(self.db.carts.find_one({**self.cart_scope, "status": "active"})["items"][0]["quantity"], 2)

    def test_legacy_draft_attempt_replays_same_order(self):
        context = self.request("GET", self.chat)["context"]
        draft_id = str(ObjectId())
        item = {"itemId": str(self.widget), "quantity": 2}
        self.db.conversations.update_one({"_id": ObjectId(context["conversationId"])},
            {"$set": {"pendingOrderDraft": {"items": [item], "attemptId": draft_id, "cartVersion": None}}})
        route = "/customer/businesses/preview-shop/orders/confirm-draft"
        body = {"conversationId": context["conversationId"], "contextRevision": context["revision"],
                "draftAttemptId": draft_id, "items": [item], "paymentMethod": "cod", "fulfillment": {"type": "none"}}
        first = self.request("POST", route, body=body)
        second = self.request("POST", route, url=self.second_url, body=body)
        self.assertEqual(first["id"], second["id"])
        self.check_stock(4, 1, 1)

    def interruption(self, fault, *, committed=False, standard=False):
        cart = self.add(quantity=2)[0]
        if standard:
            route = "/customer/transactions"
            body = {"tenantId": str(self.shop), "cartVersion": cart["cartVersion"], "checkoutQuote": cart["checkoutQuote"], "paymentMethod": "cod",
                    "fulfillment": {"type": "none"}}
        else:
            route = self.chat + "/checkout/confirm"
            body = self.review()
        crash_url, process = self.launch(fault)
        with self.assertRaises((httpx.RemoteProtocolError, httpx.ReadError)):
            self.http.post(crash_url + route, headers=self.headers, json=body)
        self.assertEqual(process.wait(timeout=10), 73)
        self.check_stock(*((4, 1, 1) if committed else (2, 0, 0)))
        expected_status = "checked_out" if committed else "active"
        self.assertEqual(self.db.carts.find_one({"_id": ObjectId(cart["id"])})["status"], expected_status)
        restarted_url, _ = self.launch()
        result = self.request("POST", route, url=restarted_url, body=body)
        again = self.request("POST", route, url=self.second_url, body=body)
        self.assertEqual(result["id"], again["id"])
        self.check_stock(4, 1, 1)
        self.assertEqual(self.db.carts.find_one({"_id": ObjectId(cart["id"])})["checkoutOrderId"], ObjectId(result["id"]))

    def test_restart_after_cart_claim_before_order_insert(self):
        self.interruption("before_insert")

    def test_restart_after_order_insert_before_inventory(self):
        self.interruption("after_insert")

    def test_restart_after_stock_increment_before_inventory_movement(self):
        self.interruption("during_inventory")

    def test_restart_after_commit_and_lost_chat_response(self):
        self.interruption("after_commit", committed=True)

    def test_restart_after_commit_and_lost_normal_cart_response(self):
        self.interruption("after_commit", committed=True, standard=True)

    def test_duplicate_cart_migration_preserves_lines_and_original_donors(self):
        name = "bizxus_preview_test_" + uuid4().hex[:16]
        self.addCleanup(self.mongo.drop_database, name)
        db = self.mongo[name]
        first = {"itemId": self.widget, "quantity": 99, "lineId": "same", "selectedVariantIndex": 0}
        second = {**first, "quantity": 4, "selectedVariantIndex": 1}
        db.carts.insert_many([{**self.cart_scope, "status": "active", "items": [line]} for line in (first, second)])

        async def merge():
            mongo = AsyncIOMotorClient(self.uri)
            try:
                return await merge_active_carts(mongo[name], self.customer, self.shop)
            finally:
                mongo.close()

        self.assertEqual(asyncio.run(merge()), 1)
        self.assertEqual(asyncio.run(merge()), 0)
        canonical = db.carts.find_one({"status": "active"})
        self.assertEqual(sorted((line["selectedVariantIndex"], line["quantity"]) for line in canonical["items"]), [(0, 99), (1, 4)])
        self.assertEqual(len({line["lineId"] for line in canonical["items"]}), 2)
        donor = db.carts.find_one({"status": "merged"})
        self.assertIn(donor["items"][0], (first, second))
        self.assertEqual(donor["mergedIntoCartId"], canonical["_id"])

