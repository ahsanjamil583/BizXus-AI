"""Regression tests for Correction Phase 2: Knowledge Privacy & Visibility (BXA-02, BXA-09)."""

import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import chromadb
import httpx
from bson import ObjectId
from fastapi import FastAPI
from motor.motor_asyncio import AsyncIOMotorClient

from app.ai.rag import chroma_client as chroma_module
from app.api.v1.router import api_router
from app.core import security
from app.core.config import Settings
from app.db import mongodb
from app.db.indexes import create_indexes
from app.services.knowledge_visibility import (
    RESTRICTED_KNOWLEDGE_NOTICE,
    UNVERIFIED_PROVENANCE_NOTICE,
    is_document_customer_visible,
    knowledge_visibility_status,
    project_public_messages,
    sanitize_customer_messages,
)
from app.services.rag_vector_service import hybrid_retrieve_knowledge, upsert_knowledge_document_vectors
from app.services.whatsapp_service import process_whatsapp_inbound
from tests.local_mongo import local_test_mongo_uri
from tests.preview_fixtures import seed_preview_records


class KnowledgeVisibilityUnitTests(unittest.IsolatedAsyncioTestCase):
    def test_visibility_status_and_customer_eligibility(self):
        tenant_id = ObjectId()
        other_tenant = ObjectId()
        public_doc = {
            "_id": ObjectId(),
            "tenantId": tenant_id,
            "sourceType": "owner_text",
            "sourceId": ObjectId(),
            "isActive": True,
            "audience": "customer",
        }
        private_doc = {**public_doc, "_id": ObjectId(), "audience": "private"}
        unclassified_doc = {"_id": ObjectId(), "tenantId": tenant_id, "sourceType": "owner_upload", "sourceId": ObjectId(), "isActive": True}
        inactive_doc = {**public_doc, "_id": ObjectId(), "isActive": False}
        archived_doc = {**public_doc, "_id": ObjectId(), "status": "archived"}
        foreign_doc = {**public_doc, "_id": ObjectId(), "tenantId": other_tenant}
        catalog_doc = {"_id": ObjectId(), "tenantId": tenant_id, "sourceType": "item", "sourceId": ObjectId(), "isActive": True}
        profile_doc = {"_id": ObjectId(), "tenantId": tenant_id, "sourceType": "tenant_profile", "sourceId": tenant_id, "isActive": True}

        self.assertEqual(knowledge_visibility_status(public_doc), "customer")
        self.assertEqual(knowledge_visibility_status(private_doc), "private")
        self.assertEqual(knowledge_visibility_status(unclassified_doc), "unclassified")
        self.assertEqual(knowledge_visibility_status(catalog_doc), "catalog")

        self.assertTrue(is_document_customer_visible(public_doc, tenant_id))
        self.assertTrue(is_document_customer_visible(profile_doc, tenant_id))
        self.assertFalse(is_document_customer_visible(private_doc, tenant_id))
        self.assertFalse(is_document_customer_visible(unclassified_doc, tenant_id))
        self.assertFalse(is_document_customer_visible(inactive_doc, tenant_id))
        self.assertFalse(is_document_customer_visible(archived_doc, tenant_id))
        self.assertFalse(is_document_customer_visible(foreign_doc, tenant_id))
        self.assertFalse(is_document_customer_visible(catalog_doc, tenant_id))

    async def test_legacy_missing_and_incomplete_provenance_are_not_assumed_public(self):
        tenant_id = ObjectId()
        legacy_ai = {
            "id": str(ObjectId()),
            "sender": "ai",
            "messageText": "Secret legacy supplier discount is 40%.",
            "intent": "general_info",
            "ragSources": [],
        }
        incomplete_ai = {
            "id": str(ObjectId()),
            "sender": "ai",
            "messageText": "Incomplete provenance response.",
            "ragSources": [{"title": "Policy without id"}],
        }
        safe_deterministic = {
            "id": str(ObjectId()),
            "sender": "ai",
            "messageText": "Hello! Welcome to Preview Shop.",
            "responseSource": "basket_agent",
            "knowledgeProvenance": "none_used",
            "ragSources": [],
        }
        customer_msg = {
            "id": str(ObjectId()),
            "sender": "customer",
            "messageText": "What is your discount?",
        }

        transcript, llm_safe, latest_restricted = await sanitize_customer_messages(
            [customer_msg, legacy_ai, incomplete_ai, safe_deterministic],
            tenant_id,
        )
        self.assertEqual(transcript[0]["messageText"], "What is your discount?")
        self.assertEqual(transcript[1]["messageText"], UNVERIFIED_PROVENANCE_NOTICE)
        self.assertEqual(transcript[2]["messageText"], UNVERIFIED_PROVENANCE_NOTICE)
        self.assertEqual(transcript[3]["messageText"], "Hello! Welcome to Preview Shop.")
        self.assertFalse(latest_restricted)

        # LLM context excludes both unverified AI turns, retains customer + verified safe AI turn.
        self.assertEqual([m["messageText"] for m in llm_safe], ["What is your discount?", "Hello! Welcome to Preview Shop."])

        projected = project_public_messages(transcript)
        for msg in projected:
            self.assertEqual(set(msg.keys()), {"id", "sender", "messageText"})


@unittest.skipUnless(os.environ.get("RUN_MONGO_TESTS") == "1", "Requires a disposable local MongoDB database")
class KnowledgePrivacyIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.name = "bizxus_preview_test_kb_" + uuid4().hex[:12]
        self.mongo = AsyncIOMotorClient(local_test_mongo_uri(), serverSelectionTimeoutMS=3000)
        self.addAsyncCleanup(self.drop_database)
        self.db = self.mongo[self.name]
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp_dir.cleanup)
        self.real_chroma = chroma_module.ChromaClient()
        self.real_chroma._path = self.temp_dir.name
        self.real_chroma._client = chromadb.PersistentClient(path=self.temp_dir.name)
        self.addCleanup(self.real_chroma.close)

        self.enterContext(patch.object(mongodb, "database", self.db))
        self.enterContext(patch("app.db.indexes.get_mongo_status", new=AsyncMock(return_value={"connected": True})))
        self.enterContext(patch.object(security, "settings", Settings(
            _env_file=None,
            mongodb_uri="mongodb://127.0.0.1:27017",
            multi_instance_mode=False,
            jwt_secret_key="phase2-kb-test-key-" * 3,
        )))
        self.enterContext(patch("app.services.rag_vector_service.chroma_client", self.real_chroma))
        self.enterContext(patch("app.ai.agents.tools.index_tenant_profile_for_rag", new_callable=AsyncMock))
        self.enterContext(patch("app.ai.agents.tools.generate_openai_response", new=AsyncMock(return_value=None)))
        self.enterContext(patch("app.ai.agents.tools.generate_groq_response", new=AsyncMock(return_value=None)))

        await create_indexes()
        await self.db.modules.insert_one({"code": "ai_chat", "name": "AI Chat", "isActive": True})
        self.fixtures = await seed_preview_records(self.db)
        await self.db.tenants.update_many(
            {},
            {"$set": {"status": "active", "websiteStatus": "published", "settings.publicVisibility": True}},
        )
        self.tenant = await self.db.tenants.find_one({"_id": self.fixtures["tenant"]["_id"]})
        self.other_tenant = await self.db.tenants.find_one({"_id": self.fixtures["otherTenant"]["_id"]})
        self.owner = self.fixtures["users"]["owner"]
        self.other_owner = self.fixtures["users"]["other"]
        self.customer = self.fixtures["users"]["customer"]
        await self.db.customer_profiles.insert_one({"userId": str(self.customer["_id"])})

        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")
        self.http = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        )

    async def drop_database(self):
        assert self.name.startswith("bizxus_preview_test_kb_") and self.name != "bizxus_ai"
        await self.mongo.drop_database(self.name)
        self.mongo.close()

    def auth_headers(self, user):
        return {"Authorization": f"Bearer {security.create_access_token(user)}"}

    async def test_real_chroma_retrieval_and_visibility_transitions(self):
        public_id = ObjectId()
        private_id = ObjectId()
        inactive_id = ObjectId()
        unclassified_id = ObjectId()
        now = datetime.now(timezone.utc)

        docs = [
            {
                "_id": public_id,
                "tenantId": self.tenant["_id"],
                "sourceType": "owner_text",
                "sourceId": public_id,
                "chromaDocumentId": f"owner_text_{public_id}",
                "title": "Public Delivery FAQ",
                "content": "Standard delivery takes 45 minutes across Lahore and Bahria Town.",
                "isActive": True,
                "audience": "customer",
                "createdAt": now,
                "updatedAt": now,
            },
            {
                "_id": private_id,
                "tenantId": self.tenant["_id"],
                "sourceType": "owner_text",
                "sourceId": private_id,
                "chromaDocumentId": f"owner_text_{private_id}",
                "title": "Internal Delivery Margin",
                "content": "Internal courier cost is PKR 90 per delivery.",
                "isActive": True,
                "audience": "private",
                "createdAt": now,
                "updatedAt": now,
            },
            {
                "_id": inactive_id,
                "tenantId": self.tenant["_id"],
                "sourceType": "owner_text",
                "sourceId": inactive_id,
                "chromaDocumentId": f"owner_text_{inactive_id}",
                "title": "Withdrawn Holiday Notice",
                "content": "Holiday delivery surcharge is PKR 500.",
                "isActive": False,
                "audience": "customer",
                "createdAt": now,
                "updatedAt": now,
            },
            {
                "_id": unclassified_id,
                "tenantId": self.tenant["_id"],
                "sourceType": "owner_upload",
                "sourceId": unclassified_id,
                "chromaDocumentId": f"owner_upload_{unclassified_id}",
                "title": "Legacy Delivery FAQ",
                "content": "Legacy delivery schedule runs daily until 11pm.",
                "isActive": True,
                "createdAt": now,
                "updatedAt": now,
            },
        ]
        await self.db.knowledge_documents.insert_many(docs)
        for doc in docs:
            await upsert_knowledge_document_vectors(doc)

        # Customer retrieval: only active + audience=customer appears via real Chroma + Mongo.
        customer_hits = await hybrid_retrieve_knowledge(self.tenant, "delivery", customer_visible=True)
        self.assertEqual([d["id"] for d in customer_hits], [str(public_id)])

        # Owner retrieval: private and active unclassified remain accessible to owner.
        owner_hits = await hybrid_retrieve_knowledge(self.tenant, "delivery", customer_visible=False)
        owner_ids = {d["id"] for d in owner_hits}
        self.assertIn(str(public_id), owner_ids)
        self.assertIn(str(private_id), owner_ids)
        self.assertNotIn(str(inactive_id), owner_ids)

        # Owner classifies legacy doc as customer-visible -> becomes retrievable via API & Chroma.
        classify_resp = await self.http.post(
            f"/api/v1/tenants/{self.tenant['_id']}/knowledge-base/classify",
            headers=self.auth_headers(self.owner),
            json={"classifications": [{"documentId": str(unclassified_id), "audience": "customer"}]},
        )
        self.assertEqual(classify_resp.status_code, 200, classify_resp.text)
        self.assertEqual(classify_resp.json()["data"]["documents"][0]["visibilityStatus"], "customer")

        after_classify = await hybrid_retrieve_knowledge(self.tenant, "delivery schedule daily", customer_visible=True)
        self.assertIn(str(unclassified_id), {d["id"] for d in after_classify})

        # Toggle public_id -> private via PUT -> immediately rejected in customer retrieval.
        toggle_resp = await self.http.put(
            f"/api/v1/tenants/{self.tenant['_id']}/knowledge-base/{public_id}",
            headers=self.auth_headers(self.owner),
            json={"audience": "private"},
        )
        self.assertEqual(toggle_resp.status_code, 200, toggle_resp.text)
        after_private = await hybrid_retrieve_knowledge(self.tenant, "Lahore Bahria Town", customer_visible=True)
        self.assertNotIn(str(public_id), {d["id"] for d in after_private})

    async def test_historical_guest_and_customer_transcript_sanitization_and_llm_context_isolation(self):
        faq_id = ObjectId()
        now = datetime.now(timezone.utc)
        await self.db.knowledge_documents.insert_one(
            {
                "_id": faq_id,
                "tenantId": self.tenant["_id"],
                "sourceType": "owner_text",
                "sourceId": faq_id,
                "chromaDocumentId": f"owner_text_{faq_id}",
                "title": "Return Policy",
                "content": "Returns accepted within 14 days with secret VIP code RETURN-VIP-99.",
                "isActive": True,
                "audience": "customer",
                "createdAt": now,
                "updatedAt": now,
            }
        )
        doc = await self.db.knowledge_documents.find_one({"_id": faq_id})
        await upsert_knowledge_document_vectors(doc)

        # 1. Guest chat receives answer with provenance stored in DB, stripped from public response.
        guest_init = (await self.http.get("/api/v1/public/businesses/preview-shop/chat")).json()["data"]
        guest_token = guest_init["conversation"]["id"]
        guest_reply = await self.http.post(
            "/api/v1/public/businesses/preview-shop/chat/messages",
            json={"messageText": "What is your return policy?", "conversationId": guest_token},
        )
        self.assertEqual(guest_reply.status_code, 200, guest_reply.text)
        guest_data = guest_reply.json()["data"]
        self.assertIn("RETURN-VIP-99", guest_data["messages"][-1]["messageText"])
        for msg in guest_data["messages"]:
            self.assertNotIn("ragSources", msg)
            self.assertNotIn("toolCalls", msg)
            self.assertNotIn("tenantId", msg)
            self.assertNotIn("conversationId", msg)

        # 2. Authenticated customer chat also receives answer.
        cust_reply = await self.http.post(
            "/api/v1/customer/businesses/preview-shop/chat/messages",
            headers=self.auth_headers(self.customer),
            json={"messageText": "What is your return policy?"},
        )
        self.assertEqual(cust_reply.status_code, 200, cust_reply.text)
        cust_data = cust_reply.json()["data"]
        self.assertIn("RETURN-VIP-99", cust_data["messages"][-1]["messageText"])

        # 3. Owner withdraws/makes the knowledge doc private.
        put_resp = await self.http.put(
            f"/api/v1/tenants/{self.tenant['_id']}/knowledge-base/{faq_id}",
            headers=self.auth_headers(self.owner),
            json={"audience": "private"},
        )
        self.assertEqual(put_resp.status_code, 200, put_resp.text)

        # 4. Restoring guest chat MUST NOT disclose old knowledge text or summary!
        restored_guest = (
            await self.http.get(f"/api/v1/public/businesses/preview-shop/chat?conversationId={guest_token}")
        ).json()["data"]
        self.assertNotIn("RETURN-VIP-99", str(restored_guest))
        self.assertEqual(restored_guest["messages"][0]["messageText"], "What is your return policy?")
        self.assertEqual(restored_guest["messages"][1]["messageText"], RESTRICTED_KNOWLEDGE_NOTICE)
        self.assertEqual(restored_guest["conversation"]["summary"], "")

        # 5. Restoring authenticated customer chat MUST NOT disclose old knowledge text or summary!
        restored_cust = (
            await self.http.get("/api/v1/customer/businesses/preview-shop/chat", headers=self.auth_headers(self.customer))
        ).json()["data"]
        self.assertNotIn("RETURN-VIP-99", str(restored_cust))
        self.assertEqual(restored_cust["messages"][-1]["messageText"], RESTRICTED_KNOWLEDGE_NOTICE)
        self.assertEqual(restored_cust["conversation"]["summary"], "")

        # 6. Next guest turn MUST NOT pass restricted historical text into LLM recent_messages.
        captured_recent: list[list[dict]] = []

        async def capture_llm(system_prompt, user_message, recent_messages):
            captured_recent.append(list(recent_messages))
            return "Safe fresh reply."

        with patch("app.ai.agents.tools.generate_openai_response", side_effect=capture_llm):
            next_guest = await self.http.post(
                "/api/v1/public/businesses/preview-shop/chat/messages",
                json={"messageText": "Tell me again please", "conversationId": guest_token},
            )
        self.assertEqual(next_guest.status_code, 200)
        self.assertTrue(captured_recent)
        self.assertNotIn("RETURN-VIP-99", str(captured_recent[0]))

        # 7. Owner conversation detail and owner preview still retain authorized access!
        owner_convs = (
            await self.http.get(
                f"/api/v1/tenants/{self.tenant['_id']}/ai/conversations",
                headers=self.auth_headers(self.owner),
            )
        ).json()["data"]["items"]
        self.assertTrue(owner_convs)
        owner_detail = (
            await self.http.get(
                f"/api/v1/tenants/{self.tenant['_id']}/ai/conversations/{owner_convs[0]['id']}",
                headers=self.auth_headers(self.owner),
            )
        ).json()["data"]
        self.assertTrue(any("RETURN-VIP-99" in m.get("messageText", "") for m in owner_detail["messages"]))

        owner_test = (
            await self.http.post(
                f"/api/v1/tenants/{self.tenant['_id']}/knowledge-base/test-question",
                headers=self.auth_headers(self.owner),
                json={"question": "What is the return policy?", "channel": "owner_preview"},
            )
        ).json()["data"]
        self.assertIn("RETURN-VIP-99", owner_test["reply"])

    async def test_whatsapp_excludes_restricted_historical_knowledge_from_llm_context(self):
        doc_id = ObjectId()
        now = datetime.now(timezone.utc)
        await self.db.knowledge_documents.insert_one(
            {
                "_id": doc_id,
                "tenantId": self.tenant["_id"],
                "sourceType": "owner_text",
                "sourceId": doc_id,
                "chromaDocumentId": f"owner_text_{doc_id}",
                "title": "Warranty Policy",
                "content": "Secret warranty code WRT-881 applies only this week.",
                "isActive": True,
                "audience": "customer",
                "createdAt": now,
                "updatedAt": now,
            }
        )
        await self.db.whatsapp_integrations.insert_one(
            {
                "tenantId": self.tenant["_id"],
                "provider": "mock",
                "isConnected": True,
                "agentEnabled": True,
                "autoReplyEnabled": True,
                "handoffEnabled": False,
                "businessWhatsAppNumber": "+923001112233",
            }
        )
        integration = await self.db.whatsapp_integrations.find_one({"tenantId": self.tenant["_id"]})
        first = await process_whatsapp_inbound(
            integration=integration,
            tenant=self.tenant,
            customer_phone="+923009998877",
            customer_name="Ali",
            message_text="What is the warranty policy?",
            provider_message_id="wa-1",
        )
        self.assertIn("WRT-881", first["reply"])

        # Withdraw document (deleted).
        await self.db.knowledge_documents.delete_one({"_id": doc_id})

        captured_recent: list[list[dict]] = []

        async def capture_llm(system_prompt, user_message, recent_messages):
            captured_recent.append(list(recent_messages))
            return "Updated safe WhatsApp answer."

        with patch("app.ai.agents.tools.generate_openai_response", side_effect=capture_llm):
            second = await process_whatsapp_inbound(
                integration=integration,
                tenant=self.tenant,
                customer_phone="+923009998877",
                customer_name="Ali",
                message_text="Can you repeat that warranty detail?",
                provider_message_id="wa-2",
            )
        self.assertTrue(captured_recent)
        self.assertNotIn("WRT-881", str(captured_recent[0]))
        self.assertNotIn("WRT-881", str(second["messages"]))

    async def test_legacy_classification_list_and_cross_tenant_protection(self):
        legacy_id = ObjectId()
        foreign_id = ObjectId()
        now = datetime.now(timezone.utc)
        await self.db.knowledge_documents.insert_many(
            [
                {
                    "_id": legacy_id,
                    "tenantId": self.tenant["_id"],
                    "sourceType": "owner_text",
                    "sourceId": legacy_id,
                    "title": "Legacy Store Hours",
                    "content": "Open 9am to 9pm daily.",
                    "isActive": True,
                    "createdAt": now,
                    "updatedAt": now,
                },
                {
                    "_id": foreign_id,
                    "tenantId": self.other_tenant["_id"],
                    "sourceType": "owner_text",
                    "sourceId": foreign_id,
                    "title": "Other Tenant Doc",
                    "content": "Other tenant secret.",
                    "isActive": True,
                    "createdAt": now,
                    "updatedAt": now,
                },
            ]
        )

        # List unclassified documents for owner.
        listed = await self.http.get(
            f"/api/v1/tenants/{self.tenant['_id']}/knowledge-base?visibility=unclassified",
            headers=self.auth_headers(self.owner),
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        body = listed.json()
        self.assertEqual(len(body["data"]), 1)
        self.assertEqual(body["data"][0]["visibilityStatus"], "unclassified")
        self.assertEqual(body["meta"]["summary"]["unclassifiedCount"], 1)

        # Cross-tenant owner cannot classify tenant's legacy doc.
        cross_resp = await self.http.post(
            f"/api/v1/tenants/{self.tenant['_id']}/knowledge-base/classify",
            headers=self.auth_headers(self.other_owner),
            json={"classifications": [{"documentId": str(legacy_id), "audience": "customer"}]},
        )
        self.assertIn(cross_resp.status_code, (403, 404))

        # Owner cannot classify foreign tenant's doc under own tenant route.
        foreign_resp = await self.http.post(
            f"/api/v1/tenants/{self.tenant['_id']}/knowledge-base/classify",
            headers=self.auth_headers(self.owner),
            json={"classifications": [{"documentId": str(foreign_id), "audience": "customer"}]},
        )
        self.assertEqual(foreign_resp.status_code, 404)

        # Default-deny: unclassified doc is not returned to customer retrieval.
        self.assertEqual(await hybrid_retrieve_knowledge(self.tenant, "Open 9am", customer_visible=True), [])

        # Owner marks it private -> stays excluded from customer, accessible to owner.
        priv_resp = await self.http.post(
            f"/api/v1/tenants/{self.tenant['_id']}/knowledge-base/classify",
            headers=self.auth_headers(self.owner),
            json={"classifications": [{"documentId": str(legacy_id), "audience": "private"}]},
        )
        self.assertEqual(priv_resp.status_code, 200)
        self.assertEqual(await hybrid_retrieve_knowledge(self.tenant, "Open 9am", customer_visible=True), [])
        owner_hits = await hybrid_retrieve_knowledge(self.tenant, "Open 9am", customer_visible=False)
        self.assertEqual([d["id"] for d in owner_hits], [str(legacy_id)])
