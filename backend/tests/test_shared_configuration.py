"""Shared deployment policy and failure behavior; no external connections."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from bson import ObjectId
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.private_uploads import ProtectedUploads, signed_upload_url


class SharedSettingsTests(unittest.TestCase):
    def config(self, **values):
        return Settings(_env_file=None, **values)

    def test_shared_mode_requires_private_stable_key(self):
        with self.assertRaisesRegex(ValueError, "JWT_SECRET_KEY"):
            self.config(multi_instance_mode=True, mongodb_uri="mongodb+srv://example.invalid", jwt_secret_key="secret")

    def test_shared_mode_rejects_local_database(self):
        for uri in ("mongodb://localhost:27017", "mongodb://mongo:27017", "mongodb://[::1]:27017"):
            with self.subTest(uri=uri), self.assertRaisesRegex(ValueError, "remote MONGODB_URI"):
                self.config(multi_instance_mode=True, mongodb_uri=uri, jwt_secret_key="test-key-" * 8)

    def test_atlas_and_local_storage_selection(self):
        shared = self.config(multi_instance_mode=True, mongodb_uri="mongodb+srv://example.invalid", jwt_secret_key="test-key-" * 8)
        self.assertEqual(shared.mongodb_db_name, "bizxus_ai")
        self.assertEqual(shared.effective_upload_storage_provider, "gridfs")
        local = self.config(mongodb_uri="mongodb://localhost:27017", multi_instance_mode=False)
        self.assertEqual(local.effective_upload_storage_provider, "local")
        self.assertEqual(self.config(mongodb_uri="mongodb+srv://example.invalid").effective_upload_storage_provider, "gridfs")

    def test_explicit_shared_filesystem_remains_supported(self):
        self.assertEqual(self.config(upload_storage_provider="local").effective_upload_storage_provider, "local")

    def test_invalid_uri_error_does_not_display_credentials(self):
        with self.assertRaises(ValueError) as error:
            self.config(mongodb_uri="invalid://private-user:private-password@host")
        self.assertNotIn("private-password", str(error.exception))

    def test_tokens_verify_across_independent_settings(self):
        from app.core import security
        first = self.config(jwt_secret_key="shared-unit-test-key-" * 4)
        second = self.config(jwt_secret_key="shared-unit-test-key-" * 4)
        user = {"_id": ObjectId(), "accountType": "business_owner", "globalRole": "user"}
        with patch.object(security, "settings", first):
            token = security.create_access_token(user)
        with patch.object(security, "settings", second):
            self.assertEqual(security.decode_token(token)["sub"], str(user["_id"]))
        with patch.object(security, "settings", self.config(jwt_secret_key="different-unit-key-" * 4)):
            with self.assertRaises(HTTPException):
                security.decode_token(token)


class MongoFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_connection_stops_startup_without_local_fallback_or_uri_leak(self):
        from app.db import mongodb
        fake = Mock()
        fake.admin.command = AsyncMock(side_effect=RuntimeError("mongodb+srv://private:password@host"))
        cfg = Settings(_env_file=None, mongodb_uri="mongodb+srv://example.invalid")
        with patch.object(mongodb, "settings", cfg), patch.object(mongodb, "client", None), patch.object(mongodb, "database", None), patch.object(mongodb, "AsyncIOMotorClient", return_value=fake) as factory:
            with self.assertLogs(mongodb.logger, level="ERROR") as logs:
                with self.assertRaisesRegex(RuntimeError, "No fallback database") as error:
                    await mongodb.connect_to_mongo()
            self.assertNotIn("password", str(error.exception) + " ".join(logs.output))
            factory.assert_called_once_with(cfg.mongodb_uri, serverSelectionTimeoutMS=10000)
            fake.close.assert_called_once()
            self.assertIsNone(mongodb.database)


class SharedVectorTests(unittest.TestCase):
    def test_http_client_is_configurable_without_opening_local_store(self):
        from app.ai.rag import chroma_client as module
        cfg = Settings(_env_file=None, chroma_mode="http", chroma_host="vectors.internal", chroma_port=443, chroma_ssl=True, chroma_auth_token="test-token")
        with patch.object(module, "settings", cfg), patch.object(module.chromadb, "HttpClient") as http, patch.object(module.chromadb, "PersistentClient") as disk:
            client = module.ChromaClient()
            client.get_or_create_collection("tenant_unit")
            http.assert_called_once_with(host="vectors.internal", port=443, ssl=True, headers={"Authorization": "Bearer test-token"})
            disk.assert_not_called()


class PrivateSharedUploadTests(unittest.TestCase):
    def test_grants_protect_shared_proofs_and_knowledge_before_storage_lookup(self):
        from app.core import private_uploads as module
        with tempfile.TemporaryDirectory() as directory:
            cfg = Settings(_env_file=None, local_upload_dir=directory, jwt_secret_key="shared-file-unit-key-" * 4)
            with patch.object(module, "settings", cfg), patch.object(module, "read_shared_upload", AsyncMock(return_value=(b"unit contents", "text/plain"))) as reader:
                app = FastAPI()
                app.mount("/uploads", ProtectedUploads(directory=directory))
                with TestClient(app) as client:
                    for kind in ("payment-proofs", "knowledge-base"):
                        path = f"/uploads/{kind}/tenant/document/file.txt"
                        reader.reset_mock()
                        self.assertEqual(client.get(path).status_code, 403)
                        reader.assert_not_awaited()
                        result = client.get(signed_upload_url(path))
                        self.assertEqual(result.status_code, 200)
                        self.assertEqual(result.content, b"unit contents")
                        self.assertEqual(result.headers["cache-control"], "private, no-store")
                        self.assertEqual(client.get(signed_upload_url(path).replace("/tenant/", "/other/", 1)).status_code, 403)

    def test_existing_local_image_remains_readable(self):
        from app.core import private_uploads as module
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "items" / "old.png"
            path.parent.mkdir()
            path.write_bytes(b"old image")
            with patch.object(module, "read_shared_upload", AsyncMock(return_value=None)):
                app = FastAPI()
                app.mount("/uploads", ProtectedUploads(directory=directory))
                with TestClient(app) as client:
                    self.assertEqual(client.get("/uploads/items/old.png").content, b"old image")


class MongoKnowledgeFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_unavailable_vectors_preserve_mongo_document_write(self):
        from app.services import rag_vector_service as vectors
        with patch.object(vectors.chroma_client, "get_or_create_collection", side_effect=RuntimeError("offline")):
            result = await vectors.upsert_knowledge_document_vectors({"tenantId": ObjectId()})
        self.assertEqual(result, {"chunkCount": 0, "embeddingProvider": "keyword-only"})

    async def test_upload_path_traversal_is_blocked(self):
        from app.services.upload_store import local_upload_path
        for path in ("../secret", "/absolute", "items/../../secret", "items\\secret"):
            with self.subTest(path=path), self.assertRaises(HTTPException):
                local_upload_path(path)
