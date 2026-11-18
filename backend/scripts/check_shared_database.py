"""Read-only connectivity check. Never logs a URI, credential, or business record."""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pymongo import MongoClient

from app.core.config import settings


def main() -> int:
    # Exclude userinfo and query options before fingerprinting. This is a deployment
    # comparison aid, not a credential fingerprint or a cluster topology discovery.
    authority = settings.mongodb_uri.split("://", 1)[-1].split("/", 1)[0].rsplit("@", 1)[-1].lower()
    target = hashlib.sha256(f"{authority}/{settings.mongodb_db_name}".encode()).hexdigest()[:16]
    connections = []
    try:
        for _ in range(2):
            client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=settings.mongodb_server_selection_timeout_ms)
            connections.append(client)
            client.admin.command("ping")
        print(json.dumps({
            "connected": True, "connectionsChecked": 2,
            "database": settings.mongodb_db_name, "databaseTarget": target,
            "remoteDatabase": settings.mongodb_is_remote,
            "multiInstanceMode": settings.multi_instance_mode,
            "sharedSigningConfigured": not settings.jwt_secret_is_public,
            "uploadStorage": settings.effective_upload_storage_provider,
            "vectorMode": settings.chroma_mode,
        }, indent=2))
        return 0
    except Exception:
        print("Configured MongoDB connection failed. Check Atlas access, DNS/TLS and database-user permissions. No fallback was used.", file=sys.stderr)
        return 1
    finally:
        for client in connections:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
