import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi import HTTPException

from app.ai.agents import tools
from app.core.config import NVIDIA_NANO_OMNI_CHAT_MODEL, Settings
from app.schemas.admin_schema import AdminAiModelsUpdate
from app.services import model_settings_service as models


class ModelSettingsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = SimpleNamespace(
            ai_settings_encryption_key="", jwt_secret_is_public=False,
            jwt_secret_key="private-fixture-signing-key-" * 3,
            groq_api_key="", groq_model="groq-default",
            nvidia_api_key="", nvidia_model="nvidia-default", openai_api_key="",
        )
        self.enter_patch = patch.object(models, "settings", self.config)
        self.enter_patch.start()
        self.addCleanup(self.enter_patch.stop)

    def test_key_presence_and_preference_determine_provider_order(self):
        for groq, nvidia, preferred, expected in (
            ("", "", "groq", ()),
            ("test-groq", "", "nvidia", ("groq",)),
            ("", "test-nvidia", "groq", ("nvidia",)),
            ("test-groq", "test-nvidia", "groq", ("groq", "nvidia")),
            ("test-groq", "test-nvidia", "nvidia", ("nvidia", "groq")),
        ):
            with self.subTest(preferred=preferred, expected=expected):
                self.config.groq_api_key, self.config.nvidia_api_key = groq, nvidia
                choice, providers = models.resolve_model_settings({"preferredProvider": preferred})
                self.assertEqual(models.configured_provider_order(choice, providers), expected)
        self.assertEqual(models.resolve_model_settings(None)[0], "groq")

    async def test_save_encrypts_key_and_returns_status_before_and_after_removal(self):
        document = {"_id": models.SETTINGS_ID, "providers": {}}
        raw_key = "fake-key-for-encryption-test"

        async def persist(_, update, **options):
            self.assertTrue(options["upsert"])
            for path, value in update["$set"].items():
                parts = path.split(".")
                target = document
                for step in parts[:-1]:
                    target = target.setdefault(step, {})
                target[parts[-1]] = value
            return document

        db = Mock()
        db.platform_settings.find_one_and_update = AsyncMock(side_effect=persist)
        self.config.nvidia_api_key = "fake-environment-key"
        with patch.object(models, "get_database", return_value=db):
            view = await models.update_admin_model_settings(
                AdminAiModelsUpdate(nvidia={"apiKey": raw_key, "model": "example/nvidia-model"}), {"_id": "admin"},
            )
            self.assertNotIn(raw_key, repr(document))
            self.assertNotIn(raw_key, repr(view))
            self.assertEqual(view["activeProvider"], "nvidia")
            self.assertEqual(view["providers"]["nvidia"], {"model": "example/nvidia-model", "hasKey": True, "keySource": "saved"})
            self.assertEqual(models.resolve_model_settings(document)[1]["nvidia"].api_key, raw_key)
            self.config.groq_api_key = "fake-groq-environment-key"
            view = await models.update_admin_model_settings(
                AdminAiModelsUpdate(preferredProvider="nvidia", nvidia={"removeKey": True}), {"_id": "admin"},
            )
        self.assertEqual(view["activeProvider"], "groq")
        self.assertFalse(view["providers"]["nvidia"]["hasKey"])
        self.assertIsNone(document["providers"]["nvidia"]["encryptedKey"])

    async def test_key_save_requires_persistent_encryption(self):
        self.config.jwt_secret_is_public = True
        with self.assertRaises(HTTPException) as error:
            await models.update_admin_model_settings(
                AdminAiModelsUpdate(groq={"apiKey": "fake-key"}), {"_id": "admin"},
            )
        self.assertEqual(error.exception.status_code, 503)

    async def test_configured_default_is_tried_first_and_other_provider_can_take_over(self):
        groq = AsyncMock(return_value="Groq answer")
        nvidia = AsyncMock(return_value=None)
        openai = AsyncMock()
        entries = {
            "groq": models.ModelCredentials("custom-groq", "fake-groq"),
            "nvidia": models.ModelCredentials("custom-nvidia", "fake-nvidia"),
        }
        with patch.object(tools, "load_model_settings", AsyncMock(return_value=("nvidia", entries))):
            result = [entry async for entry in tools.chat_responses(
                "system", "question", [], openai=openai, groq=groq, nvidia=nvidia,
            )]
        self.assertEqual(result, [("Groq answer", "groq")])
        nvidia.assert_awaited_once_with("system", "question", [], credentials=entries["nvidia"])
        groq.assert_awaited_once_with("system", "question", [], credentials=entries["groq"])
        openai.assert_not_awaited()

    async def test_nvidia_request_uses_only_its_saved_key_and_model(self):
        credential = models.ModelCredentials("example/nvidia-model", "fake-nvidia-key")
        client = AsyncMock()
        client.post.return_value = httpx.Response(
            200, json={"choices": [{"message": {"content": "NVIDIA answer"}}]},
            request=httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions"),
        )
        with patch.object(tools.httpx, "AsyncClient") as factory:
            factory.return_value.__aenter__.return_value = client
            reply = await tools.generate_nvidia_response("system", "question", [], credentials=credential)
        self.assertEqual(reply, "NVIDIA answer")
        self.assertEqual(client.post.await_args.args, ("https://integrate.api.nvidia.com/v1/chat/completions",))
        self.assertEqual(client.post.await_args.kwargs["headers"]["Authorization"], "Bearer fake-nvidia-key")
        self.assertEqual(client.post.await_args.kwargs["json"]["model"], "example/nvidia-model")

    async def test_default_nvidia_model_requests_a_customer_reply_without_reasoning(self):
        self.assertEqual(Settings.model_fields["nvidia_model"].default, NVIDIA_NANO_OMNI_CHAT_MODEL)
        credential = models.ModelCredentials(NVIDIA_NANO_OMNI_CHAT_MODEL, "fixture-key")
        client = AsyncMock()
        client.post.return_value = httpx.Response(
            200, json={"choices": [{"message": {"content": "Customer reply"}}]},
            request=httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions"),
        )
        with patch.object(tools.httpx, "AsyncClient") as factory:
            factory.return_value.__aenter__.return_value = client
            reply = await tools.generate_nvidia_response("system", "question", [], credentials=credential)
        self.assertEqual(reply, "Customer reply")
        payload = client.post.await_args.kwargs["json"]
        self.assertIs(payload["stream"], False)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
