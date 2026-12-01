from __future__ import annotations

import base64
import hmac
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError

from app.core.config import settings
from app.db.mongodb import get_database

PROVIDERS = ("groq", "nvidia")
SETTINGS_ID = "chat_models"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelCredentials:
    model: str
    api_key: str = field(repr=False)
    source: str = "none"


def _key_cipher():
    dedicated_key = settings.ai_settings_encryption_key.strip()
    if dedicated_key:
        try:
            return Fernet(dedicated_key.encode("ascii"))
        except (ValueError, UnicodeError):
            return None
    if not settings.jwt_secret_is_public:
        # Derive a purpose-specific key from an already persistent server secret.
        key = hmac.digest(settings.jwt_secret_key.encode(), b"BizXusAI chat model keys v1", "sha256")
        return Fernet(base64.urlsafe_b64encode(key))
    return None


def _environment_credentials(provider):
    secret = getattr(settings, f"{provider}_api_key").strip()
    return ModelCredentials(getattr(settings, f"{provider}_model"), secret, "environment" if secret else "none")


def resolve_model_settings(document):
    document = document or {}
    cipher = _key_cipher() if document else None
    credentials = {}
    for provider in PROVIDERS:
        stored = (document.get("providers") or {}).get(provider, {})
        env = _environment_credentials(provider)
        model = stored.get("model") or env.model
        if "encryptedKey" not in stored:
            credentials[provider] = ModelCredentials(model, env.api_key, env.source)
        elif stored["encryptedKey"] is None:
            credentials[provider] = ModelCredentials(model, "")
        else:
            try:
                if cipher is None:
                    raise InvalidToken
                secret = cipher.decrypt(stored["encryptedKey"].encode("ascii")).decode()
            except (InvalidToken, UnicodeError):
                logger.error("The saved %s model key cannot be decrypted.", provider)
                credentials[provider] = ModelCredentials(model, "", "unavailable")
            else:
                credentials[provider] = ModelCredentials(model, secret, "saved")
    preferred = document.get("preferredProvider")
    return preferred if preferred in PROVIDERS else "groq", credentials


def configured_provider_order(preferred, credentials):
    other = "nvidia" if preferred == "groq" else "groq"
    return tuple(provider for provider in (preferred, other) if credentials[provider].api_key)


async def load_model_settings(*, for_admin=False):
    try:
        document = await get_database().platform_settings.find_one({"_id": SETTINGS_ID})
    except RuntimeError as exc:
        if for_admin:
            raise HTTPException(503, "AI model settings are temporarily unavailable.") from exc
        return resolve_model_settings(None)
    except PyMongoError as exc:
        if for_admin:
            raise HTTPException(503, "AI model settings are temporarily unavailable.") from exc
        # Keep the bot's rules-based response available during a settings outage.
        # An environment key may have been explicitly removed by an admin.
        return "groq", {provider: ModelCredentials("", "", "unavailable") for provider in PROVIDERS}
    return resolve_model_settings(document)


def _public_view(preferred, credentials):
    order = configured_provider_order(preferred, credentials)
    return {
        "preferredProvider": preferred,
        "activeProvider": order[0] if order else None,
        "fallbackProvider": order[1] if len(order) > 1 else None,
        "legacyOpenAiAvailable": bool(settings.openai_api_key),
        "canSaveKeys": _key_cipher() is not None,
        "providers": {
            name: {"model": item.model, "hasKey": bool(item.api_key), "keySource": item.source}
            for name, item in credentials.items()
        },
    }


async def get_admin_model_settings():
    return _public_view(*await load_model_settings(for_admin=True))


async def update_admin_model_settings(payload, user):
    changes = {}
    if payload.preferredProvider:
        changes["preferredProvider"] = payload.preferredProvider
    for provider in PROVIDERS:
        update = getattr(payload, provider)
        if update is None:
            continue
        prefix = f"providers.{provider}"
        if update.model is not None:
            changes[f"{prefix}.model"] = update.model
        if update.apiKey is not None:
            cipher = _key_cipher()
            if cipher is None:
                raise HTTPException(503, "Configure a stable backend encryption key before saving API keys.")
            changes[f"{prefix}.encryptedKey"] = cipher.encrypt(update.apiKey.get_secret_value().encode()).decode("ascii")
        if update.removeKey:
            changes[f"{prefix}.encryptedKey"] = None
    if not changes:
        return await get_admin_model_settings()
    changes.update(updatedAt=datetime.now(UTC), updatedBy=user["_id"])
    try:
        document = await get_database().platform_settings.find_one_and_update(
            {"_id": SETTINGS_ID}, {"$set": changes}, upsert=True, return_document=ReturnDocument.AFTER,
        )
    except (RuntimeError, PyMongoError) as exc:
        raise HTTPException(503, "Unable to save AI model settings. Try again.") from exc
    return _public_view(*resolve_model_settings(document))
