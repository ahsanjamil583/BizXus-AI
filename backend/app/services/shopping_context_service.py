from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from bson import ObjectId
from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.item_views import customer_item_view
from app.core.module_guard import ensure_tenant_module_enabled
from app.core.object_ids import parse_object_id, serialize_document
from app.core.public_views import public_business_view
from app.db.mongodb import get_database
from app.services.customer_portal_common_service import (
    MARKETPLACE_ITEM_QUERY,
    get_marketplace_item_or_404,
    get_marketplace_tenant_or_404,
)

CUSTOMER_CHAT_CHANNEL = "customer_portal"
RECENT_PRODUCT_LIMIT = 8


@dataclass(frozen=True)
class ShoppingContext:
    conversation_id: ObjectId
    customer_id: ObjectId
    revision: int
    tenant: dict | None = None
    focused_item: dict | None = None
    recent_item_ids: tuple[str, ...] = ()
    comparison_item_ids: tuple[str, ...] = ()
    comparison_items: tuple[dict, ...] = ()

    @property
    def mode(self) -> str:
        if self.tenant is None:
            return "marketplace"
        return "product" if self.focused_item else "business"

    @property
    def tools(self) -> tuple[str, ...]:
        if self.tenant is None:
            return ("marketplace_catalog",)
        return ("business_catalog", "business_knowledge", "basket", "order_draft") + (
            ("focused_product",) if self.focused_item else ()
        )

    def require(self, tool: str) -> None:
        if tool not in self.tools:
            raise HTTPException(status_code=409, detail="Select a business before using this shopping operation.")

    def public_view(self) -> dict:
        focused = None
        if self.focused_item:
            item = customer_item_view(self.focused_item)
            fields = ("id", "name", "description", "itemType", "price", "currency", "stock", "isSellable", "isBookable")
            focused = {key: item[key] for key in fields if key in item}
            variant_fields = ("name", "sku", "price", "optionValues", "stockStatus")
            focused["variants"] = [
                {"index": index, **{key: variant[key] for key in variant_fields if key in variant}}
                for index, variant in enumerate(item.get("variants", [])) if variant.get("isActive", True)
            ]
        return {
            "mode": self.mode,
            "channel": CUSTOMER_CHAT_CHANNEL,
            "conversationId": str(self.conversation_id),
            "revision": self.revision,
            "businessSlug": self.tenant.get("slug") if self.tenant else None,
            "focusedProduct": focused,
            "recentItemIds": list(self.recent_item_ids),
            "comparisonItemIds": list(self.comparison_item_ids),
            "comparisonProducts": [{"id": str(item["_id"]), "name": item.get("name", "Item")} for item in self.comparison_items],
            "tools": list(self.tools),
        }


def shopping_business_view(tenant: dict) -> dict:
    view = public_business_view(tenant)
    fields = ("id", "name", "slug", "description", "businessCategoryId", "enabledModuleCodes", "settings", "fulfillmentRules")
    result = {key: view[key] for key in fields if key in view}
    for field, allowed in (
        ("contact", ("phone", "email", "whatsapp")),
        ("address", ("line1", "city", "province", "country")),
        ("businessDetails", ("openingHours", "website", "fulfillmentTypes")),
    ):
        source = view.get(field) or {}
        result[field] = {key: source[key] for key in allowed if key in source}
    return result


async def get_shopping_business(slug: str) -> dict:
    tenant = await get_marketplace_tenant_or_404(slug)
    await ensure_tenant_module_enabled(tenant["_id"], "ai_chat")
    return tenant


def _owned_chat_query(customer_id: ObjectId) -> dict:
    return {"customerUserId": customer_id, "channel": CUSTOMER_CHAT_CHANNEL, "status": "open"}


async def get_owned_shopping_conversation(conversation_id: str, customer_id: ObjectId) -> dict:
    conversation = await get_database().conversations.find_one({
        **_owned_chat_query(customer_id), "_id": parse_object_id(conversation_id, "conversationId"),
    })
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return conversation


async def get_or_create_shopping_conversation(tenant: dict | None, customer_id: ObjectId) -> dict:
    conversations = get_database().conversations
    query = {**_owned_chat_query(customer_id), "tenantId": tenant["_id"] if tenant else None}
    now = datetime.now(UTC)
    try:
        return await conversations.find_one_and_update(query, {"$setOnInsert": {
            **query,
            "branchId": None, "customerId": None, "languageDetected": "english", "pendingOrderDraft": {},
            "summary": "", "lastIntent": "", "lastIntentConfidence": 0.0, "lastAssistantSource": "",
            "lastKnowledgeCount": 0, "lastMessageAt": now, "createdAt": now, "updatedAt": now,
            **({"shoppingContext": {"mode": "marketplace", "revision": 0}} if tenant is None else {}),
        }}, upsert=True, return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:
        existing = await conversations.find_one(query)
        if existing is None:
            raise
        return existing


def unlocked_shopping_conversation(now: datetime) -> dict:
    return {"$or": [{"shoppingLease": {"$exists": False}}, {"shoppingLease.expiresAt": {"$lte": now}}]}


@asynccontextmanager
async def shopping_conversation_lock(conversation: dict):
    conversations = get_database().conversations
    now = datetime.now(UTC)
    token = ObjectId()
    if conversation.get("channel") == "website":
        query = {"channel": "website", "tenantId": conversation["tenantId"], "customerUserId": None,
                 "publicSessionToken": conversation["publicSessionToken"], "_id": conversation["_id"]}
    else:
        query = {**_owned_chat_query(conversation["customerUserId"]), "_id": conversation["_id"]}
    locked = await conversations.find_one_and_update(
        {**query, **unlocked_shopping_conversation(now)},
        {"$set": {"shoppingLease": {"token": token, "expiresAt": now + timedelta(minutes=5)}}},
        return_document=ReturnDocument.AFTER,
    )
    if not locked:
        raise HTTPException(status_code=409, detail="A chat update is already in progress. Try again shortly.")
    try:
        yield locked
    finally:
        await conversations.update_one({**query, "shoppingLease.token": token}, {"$unset": {"shoppingLease": ""}})


def check_shopping_revision(conversation: dict, revision: int | None) -> None:
    current = (conversation.get("shoppingContext") or {}).get("revision", 0)
    if (revision is None and current != 0) or (revision is not None and revision != current):
        raise HTTPException(status_code=409, detail="The chat context changed. Refresh and review your request again.")


async def load_shopping_context(conversation: dict, tenant: dict | None) -> ShoppingContext:
    stored = conversation.get("shoppingContext") or {}
    if conversation.get("tenantId") != (tenant["_id"] if tenant else None):
        raise HTTPException(status_code=404, detail="Conversation not found.")
    fields = {"conversation_id": conversation["_id"], "customer_id": conversation["customerUserId"],
              "revision": stored.get("revision", 0), "tenant": tenant}
    if tenant is None:
        return ShoppingContext(**fields)

    focused_id = stored.get("focusedItemId")
    recent = (stored.get("recentItemIds") or [])[:RECENT_PRODUCT_LIMIT]
    comparisons = (stored.get("comparisonItemIds") or [])[:5]
    ids = {ObjectId(item_id) for item_id in [focused_id, *recent, *comparisons] if ObjectId.is_valid(item_id)}
    items = {}
    if ids:
        cursor = get_database().items.find({**MARKETPLACE_ITEM_QUERY, "tenantId": tenant["_id"], "_id": {"$in": list(ids)}})
        items = {str(item["_id"]): item async for item in cursor}
    return ShoppingContext(**fields, focused_item=items.get(focused_id),
                           recent_item_ids=tuple(item_id for item_id in recent if item_id in items),
                           comparison_item_ids=tuple(item_id for item_id in comparisons if item_id in items),
                           comparison_items=tuple(items[item_id] for item_id in comparisons if item_id in items))


async def save_shopping_context(conversation: dict, context: dict) -> dict:
    stored = conversation.get("shoppingContext") or {}
    saved = {**context, "revision": stored.get("revision", 0) + 1}
    updated = await get_database().conversations.find_one_and_update(
        {"_id": conversation["_id"], "shoppingLease.token": conversation["shoppingLease"]["token"]},
        {"$set": {"shoppingContext": saved, "pendingOrderDraft": {}, "pendingBasketConfirmation": {}, "updatedAt": datetime.now(UTC)}, "$unset": {"chatCheckoutReview": ""}},
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        raise HTTPException(status_code=409, detail="The chat context changed. Try again.")
    return updated


async def change_shopping_context(request, customer_id: ObjectId) -> tuple[dict, ShoppingContext]:
    source = None
    if request.fromConversationId:
        source = await get_owned_shopping_conversation(request.fromConversationId, customer_id)
        check_shopping_revision(source, request.fromRevision)

    tenant = await get_shopping_business(request.businessSlug) if request.businessSlug else None
    focused_id = None
    if request.itemId:
        item = await get_marketplace_item_or_404(tenant["_id"], request.itemId)
        focused_id = str(item["_id"])
    comparisons = None
    if request.comparisonItemIds is not None:
        comparisons = []
        for item_id in dict.fromkeys(request.comparisonItemIds):
            item = await get_marketplace_item_or_404(tenant["_id"], item_id)
            comparisons.append(str(item["_id"]))

    target = await get_or_create_shopping_conversation(tenant, customer_id)
    cross_conversation = bool(source and source["_id"] != target["_id"])
    records = [source, target] if cross_conversation else [target]
    async with AsyncExitStack() as stack:
        locked = {}
        for row in sorted(records, key=lambda data: data["_id"]):
            locked[row["_id"]] = await stack.enter_async_context(shopping_conversation_lock(row))
        if source:
            check_shopping_revision(locked[source["_id"]], request.fromRevision)

        target = locked[target["_id"]]
        stored = target.get("shoppingContext") or {}
        restored = await load_shopping_context(target, tenant)
        recent = list(restored.recent_item_ids)
        if focused_id and (focused_id != stored.get("focusedItemId") or focused_id not in recent):
            recent = [focused_id, *(item_id for item_id in recent if item_id != focused_id)][:RECENT_PRODUCT_LIMIT]
        desired = {
            "mode": request.mode, "focusedItemId": focused_id, "recentItemIds": recent,
            "comparisonItemIds": comparisons if comparisons is not None else list(restored.comparison_item_ids),
        }
        if cross_conversation:
            source = locked[source["_id"]]
            source_scope = {key: value for key, value in (source.get("shoppingContext") or {}).items() if key != "revision"}
            await save_shopping_context(source, source_scope or {"mode": "business"})
        if cross_conversation or stored.get("mode", restored.mode) != request.mode or any(
            stored.get(key, [] if key.endswith("Ids") else None) != desired[key]
            for key in ("focusedItemId", "recentItemIds", "comparisonItemIds")
        ):
            target = await save_shopping_context(target, desired)
        return target, await load_shopping_context(target, tenant)


def shopping_conversation_view(conversation: dict) -> dict:
    fields = ("_id", "tenantId", "channel", "status", "languageDetected", "summary", "lastMessageAt", "createdAt", "updatedAt")
    return serialize_document({key: conversation[key] for key in fields if key in conversation})
