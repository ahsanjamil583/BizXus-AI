"""Shared knowledge-base visibility and historical provenance enforcement.

Customer-facing channels (authenticated customer chat, public guest website chat,
and WhatsApp) must never expose or reuse AI responses whose referenced knowledge
documents have been withdrawn, archived, deleted, made private, belong to another
tenant, or lack verifiable provenance.
"""

from __future__ import annotations

from typing import Any

from bson import ObjectId

from app.db.mongodb import get_database

OWNER_SOURCE_TYPES = ("owner_text", "owner_upload")
CUSTOMER_VISIBLE_AUDIENCE = "customer"
PRIVATE_AUDIENCE = "private"
ALLOWED_AUDIENCES = frozenset({PRIVATE_AUDIENCE, CUSTOMER_VISIBLE_AUDIENCE})

RESTRICTED_KNOWLEDGE_NOTICE = (
    "This earlier response is no longer available because the referenced business information "
    "is private or has been updated."
)
UNVERIFIED_PROVENANCE_NOTICE = (
    "This earlier response is unavailable because its source visibility could not be verified."
)

# Deterministic / non-knowledge response sources that do not inject knowledge_documents.
DETERMINISTIC_SAFE_SOURCES = frozenset(
    {
        "basket_agent",
        "whatsapp_checkout",
        "shopping_context",
        "live_catalog",
        "customer_guidance",
        "safety_rule",
        "handoff_rule",
        "agent_disabled_rule",
        "manual_review_rule",
        "agent_error_guard",
        "marketplace_discovery",
        "marketplace_clarification",
        "marketplace_cart_guidance",
        "rule_based",
        "none",
    }
)

SAFE_SYSTEM_INTENTS = frozenset(
    {
        "draft_confirmed",
        "chat_cart_add",
        "handoff_requested",
        "agent_disabled",
        "manual_review",
        "agent_error",
    }
)

PUBLIC_MESSAGE_FIELDS = ("id", "sender", "messageText", "createdAt")


def knowledge_visibility_status(document: dict[str, Any] | None) -> str:
    """Return a clear owner-facing visibility status for any knowledge document."""
    if not document:
        return "unclassified"
    source_type = document.get("sourceType")
    if source_type == "tenant_profile":
        return "customer" if document.get("isActive", True) else "inactive"
    if source_type == "item":
        return "catalog"
    audience = document.get("audience")
    if audience == CUSTOMER_VISIBLE_AUDIENCE:
        return "customer"
    if audience == PRIVATE_AUDIENCE:
        return "private"
    return "unclassified"


def is_document_customer_visible(document: dict[str, Any] | None, tenant_id: ObjectId | str | None) -> bool:
    """Verify whether a knowledge_documents row is currently eligible for customer channels."""
    if not document or not tenant_id:
        return False
    if str(document.get("tenantId")) != str(tenant_id):
        return False
    if document.get("isActive") is not True:
        return False
    if str(document.get("status") or "").lower() in {"archived", "deleted", "inactive"}:
        return False
    source_type = document.get("sourceType")
    if source_type == "tenant_profile":
        return str(document.get("sourceId")) == str(tenant_id)
    if source_type in OWNER_SOURCE_TYPES:
        return document.get("audience") == CUSTOMER_VISIBLE_AUDIENCE
    return False


def _is_marketplace_message(message: dict[str, Any]) -> bool:
    intent = str(message.get("intent") or "")
    source = str(message.get("responseSource") or "")
    return intent.startswith("marketplace_") or source.startswith("marketplace_")


def _extract_referenced_doc_ids(rag_sources: Any) -> tuple[list[ObjectId], bool]:
    """Return (valid_object_ids, provenance_complete).

    If `ragSources` is a non-empty list and any entry is malformed or lacks a valid
    MongoDB `documentId`, provenance is incomplete and must not be assumed public.
    """
    if not isinstance(rag_sources, list) or not rag_sources:
        return [], False
    doc_ids: list[ObjectId] = []
    for entry in rag_sources:
        if not isinstance(entry, dict):
            return [], False
        raw_id = entry.get("documentId")
        if not raw_id or not ObjectId.is_valid(str(raw_id)):
            return [], False
        doc_ids.append(ObjectId(str(raw_id)))
    return doc_ids, True


async def sanitize_customer_messages(
    messages: list[dict[str, Any]],
    tenant_id: ObjectId | str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Validate historical messages against current knowledge visibility.

    Returns ``(transcript_messages, llm_safe_messages, latest_ai_restricted)``:
    - ``transcript_messages`` preserves conversation flow while replacing any restricted
      or unverified historical AI message text with a safe notice (without mutating DB).
    - ``llm_safe_messages`` excludes restricted/unverified AI messages completely so
      no withdrawn/private/unverified text re-enters LLM prompt context.
    - ``latest_ai_restricted`` is True if the most recent AI message in ``messages``
      failed visibility verification (used to redact conversation ``summary``).
    """
    if not messages:
        return [], [], False

    referenced_oids: set[ObjectId] = set()
    for message in messages:
        if message.get("sender") in {"ai", "assistant"}:
            doc_ids, complete = _extract_referenced_doc_ids(message.get("ragSources"))
            if complete:
                referenced_oids.update(doc_ids)

    knowledge_map: dict[str, dict[str, Any]] = {}
    if referenced_oids:
        db = get_database()
        cursor = db.knowledge_documents.find({"_id": {"$in": list(referenced_oids)}})
        async for doc in cursor:
            knowledge_map[str(doc["_id"])] = doc

    transcript_messages: list[dict[str, Any]] = []
    llm_safe_messages: list[dict[str, Any]] = []
    latest_ai_restricted = False

    for message in messages:
        sender = message.get("sender")
        if sender in {"customer", "system"}:
            transcript_messages.append(dict(message))
            llm_safe_messages.append(dict(message))
            continue

        if sender not in {"ai", "assistant"}:
            continue

        restriction_reason: str | None = None
        if _is_marketplace_message(message):
            restriction_reason = None
        else:
            rag_sources = message.get("ragSources")
            if isinstance(rag_sources, list) and len(rag_sources) > 0:
                doc_ids, complete = _extract_referenced_doc_ids(rag_sources)
                if not complete:
                    restriction_reason = "unverified"
                else:
                    for oid in doc_ids:
                        doc = knowledge_map.get(str(oid))
                        if not is_document_customer_visible(doc, tenant_id):
                            restriction_reason = "restricted"
                            break
            else:
                provenance = message.get("knowledgeProvenance")
                response_source = str(message.get("responseSource") or "")
                intent = str(message.get("intent") or "")
                if provenance == "none_used":
                    restriction_reason = None
                elif response_source in DETERMINISTIC_SAFE_SOURCES or intent in SAFE_SYSTEM_INTENTS:
                    restriction_reason = None
                else:
                    # Legacy or incomplete message with missing provenance:
                    # never assume a historical AI response is public.
                    restriction_reason = "unverified"

        if restriction_reason is None:
            latest_ai_restricted = False
            transcript_messages.append(dict(message))
            llm_safe_messages.append(dict(message))
        else:
            latest_ai_restricted = True
            notice = (
                RESTRICTED_KNOWLEDGE_NOTICE
                if restriction_reason == "restricted"
                else UNVERIFIED_PROVENANCE_NOTICE
            )
            sanitized = dict(message)
            sanitized["messageText"] = notice
            sanitized["redacted"] = True
            transcript_messages.append(sanitized)

    return transcript_messages, llm_safe_messages, latest_ai_restricted


def project_public_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip internal provenance, tool calls, and identifiers from guest chat messages."""
    return [
        {key: message[key] for key in PUBLIC_MESSAGE_FIELDS if key in message}
        for message in messages
    ]
