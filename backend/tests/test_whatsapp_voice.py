"""Opt-in local Mongo/API voice tests; provider calls and the existing agent are mocked."""

import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from bson import ObjectId
from fastapi import FastAPI
from motor.motor_asyncio import AsyncIOMotorClient

from app.api.v1.router import api_router
from app.core.config import Settings
from app.db import mongodb
from app.services import model_settings_service
from app.services import whatsapp_voice_service as voice


@unittest.skipUnless(os.environ.get("RUN_VOICE_MONGO_TESTS") == "1", "Enable guarded local voice integration tests explicitly")
class WhatsAppVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.name = "bizxus_voice_test_" + uuid4().hex
        self.mongo = AsyncIOMotorClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=2000)
        self.db = self.mongo[self.name]
        self.tid, self.other = ObjectId(), ObjectId()
        self.config = Settings(
            _env_file=None, multi_instance_mode=False, groq_api_key="synthetic-test-key", jwt_secret_key="synthetic-voice-test-signing-key-" * 3
        )
        self.patches = [
            patch.object(mongodb, "database", self.db),
            patch.object(voice, "settings", self.config),
            patch.object(model_settings_service, "settings", self.config),
            patch.object(voice, "check_rate_limit", AsyncMock(return_value=(True, 0))),
        ]
        for p in self.patches:
            p.start()
        self.addAsyncCleanup(self.cleanup)
        await self.db.tenants.insert_one({"_id": self.tid, "name": "Synthetic voice tenant", "status": "active"})
        await self.db.whatsapp_integrations.insert_one(
            {
                "tenantId": self.tid,
                "provider": "baileys",
                "bridgeToken": "synthetic-tenant-token",
                "isConnected": True,
                "agentEnabled": True,
                "autoReplyEnabled": True,
            }
        )
        for code in ("ai_chat", "whatsapp_agent"):
            await self.db.modules.insert_one({"code": code, "isActive": True})
            await self.db.tenant_modules.insert_one({"tenantId": self.tid, "moduleCode": code, "status": "enabled"})
        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        self.headers = {"X-BizXus-Bridge-Token": "synthetic-tenant-token"}
        self.url = "/api/v1/whatsapp/bridge/transcribe"

    async def cleanup(self):
        if hasattr(self, "http"):
            await self.http.aclose()
        for p in reversed(self.patches):
            p.stop()
        assert self.name.startswith("bizxus_voice_test_") and self.name != "bizxus_ai"
        await self.mongo.drop_database(self.name)
        self.mongo.close()

    async def request(self, data=b"OggS-synthetic-audio", tenant=None, headers=None):
        return await self.http.post(
            self.url,
            headers=self.headers if headers is None else headers,
            data={"tenantId": str(tenant or self.tid)},
            files={"file": ("voice.ogg", data, "audio/ogg")},
        )

    def provider(self, status=200, result=None):
        client = AsyncMock()
        client.post.return_value = httpx.Response(
            status, json=result if result is not None else {"text": "How much is a widget?", "language": "english", "duration": 2}
        )
        constructor = patch.object(voice.httpx, "AsyncClient")
        return constructor, client

    async def test_valid_transcript_uses_backend_key_and_retains_no_media(self):
        constructor, client = self.provider()
        with constructor as factory:
            factory.return_value.__aenter__.return_value = client
            result = await self.request()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["data"]["text"], "How much is a widget?")
        self.assertEqual(client.post.await_args.kwargs["headers"]["Authorization"], "Bearer synthetic-test-key")
        self.assertNotIn("synthetic-test-key", result.text)
        self.assertEqual(await self.db.transactions.count_documents({}), 0)
        self.assertEqual(await self.db.whatsapp_message_logs.count_documents({}), 0)

    async def test_missing_wrong_and_cross_tenant_tokens_cannot_transcribe(self):
        for headers, tenant in (({}, self.tid), ({"X-BizXus-Bridge-Token": "wrong"}, self.tid), (self.headers, self.other)):
            self.assertEqual((await self.request(headers=headers, tenant=tenant)).status_code, 401)

    async def test_disabled_agent_autoreply_and_revoked_modules_block_transcription(self):
        for field in ("agentEnabled", "autoReplyEnabled", "isConnected"):
            await self.db.whatsapp_integrations.update_one({"tenantId": self.tid}, {"$set": {field: False}})
            self.assertIn((await self.request()).status_code, (401, 403))
            await self.db.whatsapp_integrations.update_one({"tenantId": self.tid}, {"$set": {field: True}})
        await self.db.tenant_modules.delete_one({"tenantId": self.tid, "moduleCode": "whatsapp_agent"})
        self.assertEqual((await self.request()).status_code, 403)

    async def test_suspended_tenant_and_rate_limit_are_enforced(self):
        await self.db.tenants.update_one({"_id": self.tid}, {"$set": {"status": "suspended"}})
        self.assertEqual((await self.request()).status_code, 403)
        await self.db.tenants.update_one({"_id": self.tid}, {"$set": {"status": "active"}})
        with patch.object(voice, "check_rate_limit", AsyncMock(return_value=(False, 20))):
            result = await self.request()
            self.assertEqual(result.status_code, 429)
            self.assertEqual(result.headers["retry-after"], "20")

    async def test_invalid_and_oversized_audio_is_rejected_before_provider_use(self):
        for data, status in ((b"", 413), (b"<html>not audio</html>", 422), (b"OggS" + bytes(voice.MAX_AUDIO_BYTES), 413)):
            self.assertEqual((await self.request(data=data)).status_code, status)

    async def test_provider_errors_return_generic_messages_without_credentials(self):
        for status, expected in ((429, 429), (401, 502), (500, 502)):
            constructor, client = self.provider(status, {"error": "private-provider-secret"})
            with constructor as factory:
                factory.return_value.__aenter__.return_value = client
                result = await self.request()
            self.assertEqual(result.status_code, expected)
            self.assertNotIn("private-provider-secret", result.text)

    async def test_empty_oversized_transcript_and_excess_duration_are_rejected(self):
        for result in ({"text": "", "duration": 1}, {"text": "x" * 4001}, {"text": "hello", "duration": 121}, ["invalid response"]):
            constructor, client = self.provider(result=result)
            with constructor as factory:
                factory.return_value.__aenter__.return_value = client
                response = await self.request()
            self.assertIn(response.status_code, (422, 502))

    async def test_missing_groq_configuration_does_not_break_other_endpoints(self):
        with patch.object(self.config, "groq_api_key", ""):
            self.assertEqual((await self.request()).status_code, 503)

    async def test_voice_inbound_still_calls_original_business_agent_with_transcript(self):
        brain = AsyncMock(return_value={"reply": "A widget costs PKR 100."})
        with patch("app.services.whatsapp_service.process_whatsapp_inbound", brain):
            response = await self.http.post(
                "/api/v1/whatsapp/bridge/inbound",
                headers=self.headers,
                json={
                    "tenantId": str(self.tid),
                    "customerPhone": "+923001111111",
                    "messageText": "How much is a widget?",
                    "providerMessageId": "voice-test-1",
                    "voiceLanguage": "english",
                },
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["reply"], "A widget costs PKR 100.")
        self.assertEqual(response.json()["data"]["speechText"], "A widget costs PKR 100.")
        self.assertEqual(brain.await_args.kwargs["message_text"], "How much is a widget?")
        self.assertEqual(brain.await_args.kwargs["tenant"]["_id"], self.tid)
        self.assertEqual(brain.await_args.kwargs["provider_message_id"], "voice-test-1")

    async def test_text_inbound_response_is_unchanged(self):
        with patch("app.services.whatsapp_service.process_whatsapp_inbound", AsyncMock(return_value={"reply": "Existing text answer"})):
            response = await self.http.post(
                "/api/v1/whatsapp/bridge/inbound",
                headers=self.headers,
                json={"tenantId": str(self.tid), "customerPhone": "+923001111111", "messageText": "hello"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("speechText", response.json()["data"])

    async def test_speech_rendering_preserves_original_numbers_or_falls_back(self):
        original = "Aap ki price 150 hai."
        with patch("app.ai.agents.tools.generate_groq_response", AsyncMock(return_value="آپ کی قیمت 150 ہے۔")):
            self.assertEqual(await voice.speech_text(original, "urdu"), "آپ کی قیمت 150 ہے۔")
        with patch("app.ai.agents.tools.generate_groq_response", AsyncMock(return_value="آپ کی قیمت 999 ہے۔")):
            self.assertEqual(await voice.speech_text(original, "urdu"), original)
