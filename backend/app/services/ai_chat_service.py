import logging
import secrets
from datetime import UTC, datetime

from bson import ObjectId
from fastapi import HTTPException, status
from pymongo import ReturnDocument

from app.ai.agents.actions import checkout_readiness
from app.ai.agents.basket import CartBasket, resolve_basket
from app.ai.agents.orchestrator_agent import run_customer_agent
from app.ai.agents.tools import detect_language_mode, normalize_message_text, run_safety_guard
from app.core.module_guard import ensure_tenant_ai_budget, ensure_tenant_module_enabled, is_tenant_module_enabled
from app.core.object_ids import parse_object_id, serialize_document
from app.core.permissions import get_owned_tenant_or_403
from app.db.mongodb import get_database
from app.services.category_config_service import tenant_fulfillment_rules
from app.services.custom_field_service import list_customer_transaction_fields
from app.services.customer_cart_store import active_cart_scope, cart_version
from app.services.customer_guidance_service import SOURCE as GUIDANCE_SOURCE
from app.services.customer_guidance_service import guidance_catalog_query, guidance_reply
from app.services.customer_portal_common_service import get_customer_profile_and_user, get_marketplace_tenant_or_404
from app.services.knowledge_visibility import project_public_messages, sanitize_customer_messages
from app.services.marketplace_ai_service import (
    OVERVIEW_MORE,
    build_catalog_overview,
    catalog_overview_request,
    catalog_overview_uses_roman_urdu,
    marketplace_cart_guidance,
    run_marketplace_discovery,
)
from app.services.payment_service import get_customer_payment_options_for_tenant
from app.services.public_chat_checkout import build_guest_review, guest_review_for_basket
from app.services.shopping_context_service import (
    RECENT_PRODUCT_LIMIT,
    ShoppingContext,
    change_shopping_context,
    check_shopping_revision,
    get_or_create_shopping_conversation,
    get_owned_shopping_conversation,
    get_shopping_business,
    load_shopping_context,
    save_shopping_context,
    shopping_business_view,
    shopping_conversation_lock,
    shopping_conversation_view,
    unlocked_shopping_conversation,
)
from app.services.shopping_presentation_service import business_chat_results, get_shopping_presentation, visible_result_snapshots

logger = logging.getLogger(__name__)

__all__ = ["detect_language_mode", "save_message", "load_conversation_messages", "build_ai_reply", "build_ai_turn", "get_customer_chat_state", "send_customer_chat_message", "clear_customer_conversation_draft", "get_public_chat_state", "send_public_chat_message", "list_owner_conversations", "get_owner_conversation_detail"]


async def _serialize_chat_tenant(tenant: dict, *, include_catalog_counts: bool = False) -> dict:
    serialized = shopping_business_view(tenant)
    if include_catalog_counts:
        from app.services.public_website_service import get_storefront_catalog_counts
        serialized["catalogCounts"] = await get_storefront_catalog_counts(tenant["_id"])
    # This serializer also answers anonymous website chat, so it advertises the
    # guest-safe set. A signed-in customer still sees the code flow on the order page,
    # where the account behind the checkout is known.
    serialized["paymentOptions"] = await get_customer_payment_options_for_tenant(tenant["_id"], allow_otp=False)
    try:
        serialized["transactionCustomFields"] = await list_customer_transaction_fields(tenant["_id"])
    except Exception:
        serialized["transactionCustomFields"] = []
    return serialized


async def save_message(
    conversation: dict,
    tenant_id: ObjectId | None,
    sender: str,
    message_text: str,
    intent: str = "",
    confidence: float = 0.0,
    rag_sources: list | None = None,
    tool_calls: list | None = None,
    context_revision: int | None = None,
    marketplace_results: dict | None = None,
    shopping_results: dict | None = None,
    response_source: str | None = None,
    knowledge_provenance: str | None = None,
) -> dict:
    db = get_database()
    message = {
        "tenantId": tenant_id,
        "conversationId": conversation["_id"],
        "sender": sender,
        "messageText": message_text,
        "intent": intent,
        "confidence": confidence,
        "ragSources": rag_sources or [],
        "toolCalls": tool_calls or [],
        "createdAt": datetime.now(UTC),
    }
    if response_source is not None:
        message["responseSource"] = response_source
    if knowledge_provenance is not None:
        message["knowledgeProvenance"] = knowledge_provenance
    if context_revision is not None:
        message["contextRevision"] = context_revision
    if marketplace_results is not None:
        message["marketplaceResults"] = marketplace_results
    if shopping_results is not None:
        message["shoppingResults"] = shopping_results
    message["_id"] = (await db.messages.insert_one(message)).inserted_id
    return message


async def load_conversation_messages(conversation_id: ObjectId) -> list[dict]:
    db = get_database()
    # Fetch the newest window, then present it chronologically. Ascending + limit
    # kept the FIRST 50 messages forever, replaying stale drafts in long WhatsApp chats.
    cursor = db.messages.find({"conversationId": conversation_id}).sort([("createdAt", -1), ("_id", -1)]).limit(50)
    return list(reversed([serialize_document(message) async for message in cursor]))


async def get_or_create_customer_conversation(tenant: dict, current_user: dict) -> dict:
    return await get_or_create_shopping_conversation(tenant, current_user["_id"])


async def resolve_public_conversation(tenant: dict, session_token: str | None) -> dict | None:
    """Look up a website conversation by its opaque session token.

    Website chat is unauthenticated, so whatever the browser sends back is the only
    credential. A MongoDB ObjectId is a timestamp plus a counter and can be walked,
    which would expose other visitors' transcripts; the token is random instead.
    """
    token = str(session_token or "").strip()
    if not token:
        return None
    return await get_database().conversations.find_one(
        {"publicSessionToken": token, "tenantId": tenant["_id"], "channel": "website"}
    )


def public_conversation_view(conversation: dict | None, *, hide_summary: bool = False) -> dict:
    """Serialize a website conversation with its token in place of internal ids."""
    data = serialize_document(conversation) or {}
    if not data:
        return data
    data["id"] = data.pop("publicSessionToken", "")
    for internal_field in (
        "tenantId",
        "customerUserId",
        "customerId",
        "lastAssistantSource",
        "lastKnowledgeCount",
        "lastIntent",
        "lastIntentConfidence",
        "lastLocalizationScore",
        "guidanceContext",
    ):
        data.pop(internal_field, None)
    if hide_summary:
        data["summary"] = ""
    return data


async def get_or_create_public_conversation(tenant: dict, conversation_id: str | None = None) -> dict:
    db = get_database()
    now = datetime.now(UTC)
    existing = await resolve_public_conversation(tenant, conversation_id)
    if existing:
        return existing

    conversation = {
        "tenantId": tenant["_id"],
        "branchId": None,
        "customerId": None,
        "customerUserId": None,
        "channel": "website",
        "publicSessionToken": secrets.token_urlsafe(24),
        "status": "open",
        "languageDetected": "english",
        "pendingOrderDraft": {},
        "summary": "",
        "lastIntent": "",
        "lastIntentConfidence": 0.0,
        "lastAssistantSource": "",
        "lastKnowledgeCount": 0,
        "lastMessageAt": now,
        "createdAt": now,
        "updatedAt": now,
    }
    conversation["_id"] = (await db.conversations.insert_one(conversation)).inserted_id
    return conversation


async def get_public_chat_tenant_or_404(slug: str) -> dict:
    db = get_database()
    tenant = await db.tenants.find_one(
        {
            "slug": slug,
            "status": "active",
            "websiteStatus": "published",
            "settings.publicVisibility": True,
        }
    )
    if not tenant or not await is_tenant_module_enabled(tenant["_id"], "website_builder"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Published business not found.")
    return tenant


async def build_ai_reply(tenant: dict, user_message: str, recent_messages: list[dict], channel: str = "customer_portal") -> tuple[str, dict, list[dict], list[dict], dict]:
    """Build an AI reply through the agent tool layer.

    The five-value return shape is kept for callers that only want a reply. Anything
    that also needs the basket calls :func:`build_ai_turn` instead.
    """
    result = await build_ai_turn(tenant, user_message, recent_messages, channel=channel)
    return (
        result["reply"],
        result["draftOrder"],
        result["ragSources"],
        result["toolCalls"],
        result["meta"],
    )


async def _claim_pending_basket_confirmation(conversation: dict | None) -> dict:
    """Take the outstanding cart proposal, so that only one turn can act on it.

    Reading it and writing it back at the end of the turn is check-then-act, and this is
    the one piece of conversation state a "yes" turns into a real cart change. Two
    requests arriving together - a double-tap, a client retry, a WhatsApp webhook
    redelivery - both read the same proposal and both applied it, so one "shall I add 2 x
    Zinger Burger?" produced four. A turn that raised after the customer message was
    saved left the proposal armed, and the retry applied it a second time.

    So it is claimed the way `pendingOrderDraft` already is: whoever wins the atomic
    update owns it, everyone else sees nothing outstanding and simply re-reads the
    message. The turn writes the new state back when it finishes, which is also what
    restores a proposal that is being carried rather than answered.
    """
    conversation_id = (conversation or {}).get("_id")
    if not conversation_id:
        return {}
    stored = (conversation or {}).get("pendingBasketConfirmation") or {}
    if not stored.get("actions"):
        # Nothing to race over. `awaitingDetails` is advisory and read-only here.
        return stored
    db = get_database()
    query = {"_id": conversation_id, "pendingBasketConfirmation": stored}
    lease = conversation.get("shoppingLease")
    if lease:
        query["shoppingLease.token"] = lease["token"]
        query["shoppingLease.expiresAt"] = {"$gt": datetime.now(UTC)}
    claimed = await db.conversations.find_one_and_update(
        query,
        {"$set": {"pendingBasketConfirmation": {"awaitingDetails": stored.get("awaitingDetails") or []}}},
        return_document=ReturnDocument.BEFORE,
    )
    if not claimed:
        # Another request got there first.
        return {"awaitingDetails": stored.get("awaitingDetails") or []}
    return claimed.get("pendingBasketConfirmation") or {}


async def _restore_pending_basket_confirmation(conversation: dict | None, pending: dict) -> None:
    """Undo a claim whose turn never finished.

    Only restores what was actually claimed, and only over a slot nothing else has taken
    in the meantime, so a concurrent turn that legitimately stored a new proposal wins.
    """
    conversation_id = (conversation or {}).get("_id")
    if not conversation_id or not (pending or {}).get("actions"):
        return
    try:
        await get_database().conversations.update_one(
            {"_id": conversation_id, "pendingBasketConfirmation.actions.0": {"$exists": False}},
            {"$set": {"pendingBasketConfirmation": pending}},
        )
    except Exception:
        logger.exception("Could not restore the pending basket confirmation after a failed turn.")


async def build_ai_turn(
    tenant: dict | None,
    user_message: str,
    recent_messages: list[dict],
    *,
    channel: str = "customer_portal",
    customer_user: dict | None = None,
    conversation: dict | None = None,
    phone: str = "",
    shopping_context: ShoppingContext | None = None,
    current_message_id: ObjectId | None = None,
) -> dict:
    """Run one turn, with a basket when this conversation can have one.

    Which basket - the customer's real cart or a draft on the conversation - is decided
    by ``resolve_basket`` from the identity available on this channel, never by the
    caller. An owner preview has neither, and simply runs without a basket.
    """
    if shopping_context is not None:
        shopping_context.require("business_catalog")
    if current_message_id is not None:
        # History is serialized by load_conversation_messages; the saved turn is
        # passed separately, so keep older turns even when their text is identical.
        recent_messages = [message for message in recent_messages
                           if message.get("id") != str(current_message_id)]
    if tenant and channel in {"customer_portal", "website"} and run_safety_guard(user_message, tenant)["allowed"]:
        guide_state = (conversation or {}).get("guidanceContext")
        revision = shopping_context.revision if shopping_context else 0
        about_tenant = normalize_message_text(user_message) == "tell me about " + normalize_message_text(tenant.get("name", ""))
        guidance = None if about_tenant else guidance_reply(user_message, guide_state, revision=revision)
        if guidance:
            reply, state = guidance
            return {
                "reply": reply, "guidanceContext": state, "ragSources": [], "toolCalls": [],
                "draftOrder": (conversation or {}).get("pendingOrderDraft") or {},
                **await basket_snapshot(tenant, channel=channel, customer_user=customer_user, conversation=conversation),
                "meta": {"intent": GUIDANCE_SOURCE, "confidence": 1.0, "responseSource": GUIDANCE_SOURCE,
                         "knowledgeCount": 0, "localizationScore": 1.0},
            }
        user_message = guidance_catalog_query(user_message, guide_state, revision=revision)
    basket = await resolve_basket(
        tenant,
        channel=channel,
        customer_user=customer_user,
        conversation_id=(conversation or {}).get("_id"),
        phone=phone,
    )
    if isinstance(basket, CartBasket) and conversation and conversation.get("shoppingLease"):
        basket.confirmation_conversation = conversation
    pending = await _claim_pending_basket_confirmation(conversation)
    outcome: dict = {}
    try:
        return await run_customer_agent(
            tenant,
            user_message,
            recent_messages,
            channel=channel,
            basket=basket,
            pending_confirmation=pending,
            outcome=outcome,
            conversation=conversation,
            **({"shopping_context": shopping_context} if shopping_context is not None else {}),
        )
    except Exception:
        # The claim is a lock, not a consumption. If the turn dies the customer gets no
        # reply, and destroying their outstanding question as well would mean their "yes"
        # vanished with nothing to show for it: the transcript keeps the message, the
        # retry finds nothing to answer, and they are never told. Put it back.
        #
        # UNLESS the cart was already written. The turn does several more things after
        # applying a confirmed proposal, and any of them can raise; restoring the proposal
        # then re-arms an action that has already happened, and the retry applies it a
        # second time. That is the double-apply this claim exists to prevent, so a turn
        # that got as far as the cart keeps its claim consumed.
        if not outcome.get("basketApplied"):
            await _restore_pending_basket_confirmation(conversation, pending)
        raise


async def basket_snapshot(
    tenant: dict,
    *,
    channel: str,
    customer_user: dict | None = None,
    conversation: dict | None = None,
    phone: str = "",
) -> dict:
    """Read the basket without running the agent.

    Used by the GET chat endpoints, which restore a conversation rather than advancing
    it, so the panel shows the current basket on page load.
    """
    basket = await resolve_basket(
        tenant,
        channel=channel,
        customer_user=customer_user,
        conversation_id=(conversation or {}).get("_id"),
        phone=phone,
    )
    if basket is None:
        return {"basket": {}, "checkoutDraft": {}, "checkoutReadiness": {}}

    summary = await basket.summary()
    if channel in {"customer_portal", "website"}:
        return {"basket": summary, "checkoutDraft": {}, "checkoutReadiness": {}}
    draft = await basket.get_checkout_draft()
    allowed_fulfillment = tenant_fulfillment_rules(tenant).get("allowedTypes") or ["none"]
    return {
        "basket": summary,
        "checkoutDraft": draft,
        "checkoutReadiness": checkout_readiness(
            summary,
            draft,
            has_account=bool(basket.identity.customerUserId),
            allowed_fulfillment_types=allowed_fulfillment,
        ),
    }


async def _shopping_chat_payload(context: ShoppingContext, conversation: dict, basket: dict) -> dict:
    tenant_view = await _serialize_chat_tenant(context.tenant) if context.tenant else None
    result_key = "marketplaceResults" if context.mode == "marketplace" else "shoppingResults"
    fields = ("id", "sender", "messageText", "createdAt", result_key)
    raw_messages = await load_conversation_messages(context.conversation_id)
    messages, _, latest_ai_restricted = await sanitize_customer_messages(
        raw_messages, context.tenant["_id"] if context.tenant else None
    )
    try:
        messages = await visible_result_snapshots(context, messages, result_key)
    except Exception:
        logger.exception("Could not verify visibility of shopping cards.")
        messages = [{key: value for key, value in m.items() if key != result_key} for m in messages]
    stale_focus = (conversation.get("shoppingContext") or {}).get("mode") == "product" and context.focused_item is None
    draft = conversation.get("pendingOrderDraft") or {}
    if context.tenant and "cartVersion" in draft:
        cart = await get_database().carts.find_one(active_cart_scope(context.customer_id, context.tenant["_id"]))
        if draft["cartVersion"] != cart_version(cart):
            draft = {}
    try:
        presentation = await get_shopping_presentation(context, tenant_view, basket)
    except Exception:
        logger.exception("Could not load shopping suggestions.")
        presentation = None
    conv_view = shopping_conversation_view(conversation)
    if latest_ai_restricted:
        conv_view["summary"] = ""
    return {
        "tenant": tenant_view,
        "context": context.public_view(),
        "presentation": presentation,
        "conversation": conv_view,
        "messages": [{key: message[key] for key in fields if key in message} for message in messages],
        "draftOrder": {} if stale_focus else serialize_document(draft),
        **basket,
    }


async def _shopping_basket_snapshot(context: ShoppingContext, customer: dict, conversation: dict) -> dict:
    if context.tenant is None:
        return {"basket": {}, "checkoutDraft": {}, "checkoutReadiness": {}}
    context.require("basket")
    return await basket_snapshot(context.tenant, channel="customer_portal", customer_user=customer, conversation=conversation)


async def get_marketplace_chat_state(current_user: dict) -> dict:
    await get_customer_profile_and_user(current_user)
    conversation = await get_or_create_shopping_conversation(None, current_user["_id"])
    context = await load_shopping_context(conversation, None)
    return await _shopping_chat_payload(context, conversation, await _shopping_basket_snapshot(context, current_user, conversation))


async def send_marketplace_chat_message(message_text: str, current_user: dict, *, conversation_id: str, context_revision: int) -> dict:
    await get_customer_profile_and_user(current_user)
    conversation = await get_owned_shopping_conversation(conversation_id, current_user["_id"])
    db = get_database()
    async with shopping_conversation_lock(conversation) as conversation:
        context = await load_shopping_context(conversation, None)
        context.require("marketplace_catalog")
        check_shopping_revision(conversation, context_revision)
        history = await load_conversation_messages(conversation["_id"])
        history = [m for m in history if m.get("contextRevision") == context.revision]
        previous = next((m.get("marketplaceResults", {}).get("products", []) for m in reversed(history)
                         if m.get("marketplaceResults", {}).get("products")), [])
        turn = await marketplace_cart_guidance(context, message_text)
        if turn is None:
            turn = await run_marketplace_discovery(
                context,
                message_text,
                history,
                [p["id"] for p in previous if p.get("id")] if not conversation.get("guidanceContext") else [],
                previous_plan=conversation.get("lastMarketplacePlan"),
                guidance_context=conversation.get("guidanceContext"),
            )
        now = datetime.now(UTC)
        last_plan_update = {}
        if turn.get("guidanceContext"):
            last_plan_update["lastMarketplacePlan"] = None
        elif isinstance(turn.get("plan"), dict):
            last_plan_update["lastMarketplacePlan"] = {
                **turn["plan"],
                "nextOffset": (turn.get("results") or {}).get("nextOffset"),
            }
        updated = await db.conversations.find_one_and_update(
            {"_id": conversation["_id"], "shoppingLease.token": conversation["shoppingLease"]["token"]},
            {"$set": {"languageDetected": detect_language_mode(message_text), "summary": turn["reply"],
                      "lastIntent": "marketplace_" + turn["mode"], "lastAssistantSource": turn["source"],
                      **last_plan_update, "guidanceContext": turn.get("guidanceContext"),
                      "lastMessageAt": now, "updatedAt": now}}, return_document=ReturnDocument.AFTER,
        )
        if not updated:
            raise HTTPException(status_code=409, detail="The chat context changed. Refresh before continuing.")
        await save_message(updated, None, "customer", message_text, intent="marketplace_chat", context_revision=context.revision)
        await save_message(updated, None, "ai", turn["reply"], intent="marketplace_" + turn["mode"],
                           context_revision=context.revision, marketplace_results=turn["results"],
                           response_source=turn["source"], knowledge_provenance="none_used")
        return await _shopping_chat_payload(context, updated, await _shopping_basket_snapshot(context, current_user, updated))


async def update_customer_chat_context(payload, current_user: dict) -> dict:
    await get_customer_profile_and_user(current_user)
    conversation, context = await change_shopping_context(payload, current_user["_id"])
    return await _shopping_chat_payload(context, conversation, await _shopping_basket_snapshot(context, current_user, conversation))


async def get_customer_chat_state(slug: str, current_user: dict) -> dict:
    tenant = await get_shopping_business(slug)
    conversation = await get_or_create_customer_conversation(tenant, current_user)
    context = await load_shopping_context(conversation, tenant)
    return await _shopping_chat_payload(context, conversation, await _shopping_basket_snapshot(context, current_user, conversation))


async def send_customer_chat_message(
    slug: str, message_text: str, current_user: dict, *, conversation_id: str | None = None, context_revision: int | None = None,
) -> dict:
    db = get_database()
    await get_customer_profile_and_user(current_user)
    tenant = await get_shopping_business(slug)
    if conversation_id:
        conversation = await get_owned_shopping_conversation(conversation_id, current_user["_id"])
        if conversation.get("tenantId") != tenant["_id"]:
            raise HTTPException(status_code=404, detail="Conversation not found.")
    else:
        conversation = await get_or_create_customer_conversation(tenant, current_user)
    async with shopping_conversation_lock(conversation) as conversation:
        check_shopping_revision(conversation, context_revision)
        context = await load_shopping_context(conversation, tenant)
        if (conversation.get("shoppingContext") or {}).get("mode") == "product" and context.focused_item is None:
            conversation = await save_shopping_context(conversation, {
                "mode": "business", "recentItemIds": list(context.recent_item_ids), "comparisonItemIds": list(context.comparison_item_ids),
            })
            raise HTTPException(status_code=409, detail="The selected product is no longer available. Refresh to continue in business chat.")
        await ensure_tenant_ai_budget(tenant["_id"])
        language_mode = detect_language_mode(message_text)
        customer_message = await save_message(conversation, tenant["_id"], "customer", message_text, intent="customer_chat", confidence=1.0,
                           context_revision=context.revision)
        overview_requested = (
            catalog_overview_request(message_text, in_business=True) is not None
            or normalize_message_text(message_text) == "tell me about " + normalize_message_text(tenant.get("name", ""))
        )
        previous_overview = conversation.get("lastIntent") == "catalog_overview"
        overview_offset = conversation.get("nextCatalogOverviewOffset")
        overview_more = previous_overview and OVERVIEW_MORE.fullmatch(normalize_message_text(message_text))

        if overview_requested or overview_more:
            safety = run_safety_guard(message_text, tenant)
            if safety.get("allowed") and not safety.get("needsCarefulReply"):
                roman = catalog_overview_uses_roman_urdu(message_text) or bool(
                    overview_more and conversation.get("catalogOverviewRoman")
                )
                overview = await build_catalog_overview(
                    context, roman=roman,
                    offset=overview_offset if overview_more else 0,
                )
                results = overview["results"]
                recent_items = list(dict.fromkeys([
                    *(product["id"] for product in results["products"]), *context.recent_item_ids,
                ]))[:RECENT_PRODUCT_LIMIT]
                now = datetime.now(UTC)
                updated = await db.conversations.find_one_and_update(
                    {"_id": conversation["_id"], "shoppingLease.token": conversation["shoppingLease"]["token"]},
                    {"$set": {
                        "summary": overview["reply"], "languageDetected": language_mode,
                        "lastIntent": "catalog_overview", "lastAssistantSource": "live_catalog", "guidanceContext": None,
                        "nextCatalogOverviewOffset": results["nextOffset"], "catalogOverviewRoman": roman,
                        "shoppingContext.recentItemIds": recent_items, "lastMessageAt": now, "updatedAt": now,
                    }},
                    return_document=ReturnDocument.AFTER,
                )
                if updated is None:
                    raise HTTPException(status_code=409, detail="The chat context changed. Refresh before continuing.")
                await save_message(
                    updated, tenant["_id"], "ai", overview["reply"], intent="catalog_overview",
                    context_revision=context.revision, shopping_results=results,
                    response_source="live_catalog", knowledge_provenance="none_used",
                )
                return await _shopping_chat_payload(
                    await load_shopping_context(updated, tenant), updated,
                    await _shopping_basket_snapshot(context, current_user, updated),
                )

        history = await load_conversation_messages(conversation["_id"])
        # Old transcripts stay visible where safe. Only assistant turns produced under this
        # context and current customer knowledge rules may ground a new answer or confirmation.
        _, llm_safe_history, _ = await sanitize_customer_messages(history, tenant["_id"])
        recent_messages = [
            message for message in llm_safe_history
            if (message.get("contextRevision") == context.revision)
            or (context.revision == 0 and "contextRevision" not in message and message.get("sender") == "customer")
        ]
        cart_before = await db.carts.find_one(active_cart_scope(current_user["_id"], tenant["_id"]))
        turn = await build_ai_turn(
            tenant, message_text, recent_messages, channel="customer_portal", customer_user=current_user,
            conversation=conversation, shopping_context=context,
            current_message_id=customer_message["_id"],
        )
        # Read-only cards are optional enrichment; a failure must not replay an
        # already executed basket action or lose the assistant turn.
        try:
            shopping_results = await business_chat_results(context, turn)
        except Exception:
            logger.exception("Could not build customer shopping cards.")
            shopping_results = None
        ai_text = turn["reply"]
        checkout_requested = (turn.get("basketPlan") or {}).get("intent") in {"checkout", "view_cart"}
        reply_meta = turn["meta"]
        recent_item_ids = list(dict.fromkeys([
            *(match["id"] for match in turn.get("matches", []) if match.get("id")), *context.recent_item_ids,
        ]))[:RECENT_PRODUCT_LIMIT]
        # The resolver proposes only IDs found in the authorized live catalog. Persist
        # focus/comparison changes and their new revision together with this turn's
        # draft and proposal, under the existing conversation lease.
        reference = turn.get("shoppingReference") or {}
        stored = conversation.get("shoppingContext") or {}
        next_context = {**stored, "recentItemIds": recent_item_ids}
        if reference.get("updateContext"):
            focus = reference.get("focusId")
            comparison_ids = reference.get("comparisonIds") or []
            next_context.update({"mode": "product" if focus else "business", "focusedItemId": focus,
                                 "comparisonItemIds": comparison_ids})
        changed = any(next_context.get(key) != stored.get(key) for key in ("focusedItemId", "comparisonItemIds"))
        next_context["revision"] = context.revision + int(changed)
        next_context.setdefault("mode", context.mode)
        checkout_updates = {}
        if not turn.get("guidanceContext"):
            legacy_draft = turn["draftOrder"] or {}
            if legacy_draft.get("items"):
                legacy_draft = {**legacy_draft, "cartVersion": cart_version(cart_before), "attemptId": str(ObjectId())}
            checkout_updates = {
                "chatCheckoutReview": None, "pendingOrderDraft": legacy_draft,
                "pendingBasketConfirmation": turn.get("pendingConfirmation") or {},
            }
        now = datetime.now(UTC)
        updated = await db.conversations.find_one_and_update(
            {"_id": conversation["_id"], "shoppingLease.token": conversation["shoppingLease"]["token"]},
            {"$set": {
                "languageDetected": reply_meta.get("languageMode", language_mode),
                **checkout_updates,
                "guidanceContext": turn.get("guidanceContext"),
                "shoppingContext": next_context,
                "summary": ai_text,
                "lastIntent": reply_meta["intent"],
                "lastIntentConfidence": reply_meta["confidence"],
                "lastAssistantSource": reply_meta["responseSource"],
                "lastKnowledgeCount": reply_meta["knowledgeCount"],
                "lastLocalizationScore": reply_meta["localizationScore"],
                "lastMessageAt": now,
                "updatedAt": now,
            }},
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            raise HTTPException(status_code=409, detail="The chat context changed. Refresh before continuing.")
        if changed:
            await db.messages.update_one({"_id": customer_message["_id"], "conversationId": conversation["_id"]},
                                         {"$set": {"contextRevision": next_context["revision"]}})
        await save_message(
            updated, tenant["_id"], "ai", ai_text, intent=reply_meta["intent"], confidence=reply_meta["confidence"],
            rag_sources=turn["ragSources"], tool_calls=turn["toolCalls"], context_revision=next_context["revision"],
            shopping_results=shopping_results,
            response_source=reply_meta.get("responseSource", ""),
            knowledge_provenance="tracked" if turn["ragSources"] else "none_used",
        )
        return await _shopping_chat_payload(await load_shopping_context(updated, tenant), updated, {
            "basket": turn.get("basket") or {},
            "checkoutDraft": turn.get("checkoutDraft") or {},
            "checkoutReadiness": turn.get("checkoutReadiness") or {},
            "checkoutRequested": checkout_requested,
        })


async def clear_customer_conversation_draft(slug: str, conversation_id: str | None, current_user: dict, transaction: dict | None = None) -> None:
    if not conversation_id:
        return
    db = get_database()
    tenant = await get_marketplace_tenant_or_404(slug)
    conversation_oid = parse_object_id(conversation_id, "conversationId")
    conversation = await db.conversations.find_one(
        {"_id": conversation_oid, "tenantId": tenant["_id"], "customerUserId": current_user["_id"], "channel": "customer_portal"}
    )
    if not conversation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")

    summary = "Draft order confirmed."
    if transaction:
        summary = f"Draft transaction confirmed as {transaction.get('transactionNumber', 'transaction')}."
    now = datetime.now(UTC)
    # The original draft was atomically claimed before placing the order.
    # A later turn may already have produced a new draft; never erase it here.
    await db.conversations.update_one(
        {"_id": conversation_oid, "pendingOrderDraft": {},
         **unlocked_shopping_conversation(now)},
        {"$set": {"summary": summary, "lastMessageAt": now, "updatedAt": now}},
    )
    await save_message(conversation, tenant["_id"], "system", summary, intent="draft_confirmed", confidence=1.0)


async def get_public_chat_state(slug: str, conversation_id: str | None = None) -> dict:
    tenant = await get_public_chat_tenant_or_404(slug)
    await ensure_tenant_module_enabled(tenant["_id"], "ai_chat")
    conversation = await get_or_create_public_conversation(tenant, conversation_id)
    raw_messages = await load_conversation_messages(conversation["_id"])
    safe_messages, _, latest_ai_restricted = await sanitize_customer_messages(raw_messages, tenant["_id"])
    messages = project_public_messages(safe_messages)
    snapshot = await basket_snapshot(tenant, channel="website", conversation=conversation)
    return {
        "tenant": await _serialize_chat_tenant(tenant, include_catalog_counts=True),
        "conversation": public_conversation_view(conversation, hide_summary=latest_ai_restricted),
        "messages": messages,
        "draftOrder": guest_review_for_basket(conversation, snapshot["basket"].get("lines", [])),
        **snapshot,
    }


async def send_public_chat_message(slug: str, message_text: str, conversation_id: str | None = None) -> dict:
    tenant = await get_public_chat_tenant_or_404(slug)
    await ensure_tenant_module_enabled(tenant["_id"], "ai_chat")
    await ensure_tenant_ai_budget(tenant["_id"])
    conversation = await get_or_create_public_conversation(tenant, conversation_id)
    async with shopping_conversation_lock(conversation) as locked:
        return await _send_public_chat_turn(tenant, locked, message_text)


async def _send_public_chat_turn(tenant: dict, conversation: dict, message_text: str) -> dict:
    db = get_database()
    language_mode = detect_language_mode(message_text)
    customer_message = await save_message(conversation, tenant["_id"], "customer", message_text, intent="public_chat", confidence=1.0)
    raw_history = await load_conversation_messages(conversation["_id"])
    _, llm_safe_messages, _ = await sanitize_customer_messages(raw_history, tenant["_id"])
    turn = await build_ai_turn(
        tenant,
        message_text,
        llm_safe_messages,
        channel="website",
        conversation=conversation,
        current_message_id=customer_message["_id"],
    )
    ai_text = turn["reply"]
    draft_order = {}
    rag_sources = turn["ragSources"]
    tool_calls = turn["toolCalls"]
    reply_meta = turn["meta"]
    plan = turn.get("basketPlan") or {}
    basket = turn.get("basket") or {}
    if (plan.get("intent") == "checkout" and basket.get("lines")
            and not plan.get("clarification") and not (turn.get("pendingConfirmation") or {}).get("actions")):
        roman = reply_meta.get("languageMode", language_mode) in {"roman_urdu", "mixed"}
        try:
            draft_order = await build_guest_review(tenant, basket, db)
        except HTTPException as exc:
            ai_text = ("Cart mein kuch items confirm nahi ho sakay. Cart update karke dobara checkout karein."
                       if roman else "I couldn’t verify all the items in your cart. Update it and try checkout again.")
            if exc.status_code == 409 and not roman:
                ai_text = exc.detail
        else:
            ai_text = ("Cart review tayyar hai. Details bhar kar neeche order confirm karein."
                       if roman else "Your cart is ready to review. Enter your details below to confirm the order.")
    now = datetime.now(UTC)
    updated = await db.conversations.update_one(
        {"_id": conversation["_id"], "shoppingLease.token": conversation["shoppingLease"]["token"]},
        {
            "$set": {
                "languageDetected": reply_meta.get("languageMode", language_mode),
                "pendingOrderDraft": draft_order,
                **({} if turn.get("guidanceContext") else {
                    "pendingBasketConfirmation": turn.get("pendingConfirmation") or {},
                }),
                "guidanceContext": turn.get("guidanceContext"),
                "summary": ai_text,
                "lastIntent": reply_meta["intent"],
                "lastIntentConfidence": reply_meta["confidence"],
                "lastAssistantSource": reply_meta["responseSource"],
                "lastKnowledgeCount": reply_meta["knowledgeCount"],
                "lastLocalizationScore": reply_meta["localizationScore"],
                "lastMessageAt": now,
                "updatedAt": now,
            }
        },
    )
    if not updated.matched_count:
        raise HTTPException(409, "This chat changed. Refresh it and try again.")
    conversation = await db.conversations.find_one({"_id": conversation["_id"]})
    await save_message(
        conversation,
        tenant["_id"],
        "ai",
        ai_text,
        intent=reply_meta["intent"],
        confidence=reply_meta["confidence"],
        rag_sources=rag_sources,
        tool_calls=tool_calls,
        response_source=reply_meta.get("responseSource", ""),
        knowledge_provenance="tracked" if rag_sources else "none_used",
    )
    raw_messages = await load_conversation_messages(conversation["_id"])
    safe_messages, _, latest_ai_restricted = await sanitize_customer_messages(raw_messages, tenant["_id"])
    messages = project_public_messages(safe_messages)
    return {
        "tenant": await _serialize_chat_tenant(tenant, include_catalog_counts=True),
        "conversation": public_conversation_view(conversation, hide_summary=latest_ai_restricted),
        "messages": messages,
        "draftOrder": guest_review_for_basket(conversation, basket.get("lines", [])),
        "basket": turn.get("basket") or {},
        "checkoutDraft": turn.get("checkoutDraft") or {},
        "checkoutReadiness": turn.get("checkoutReadiness") or {},
    }


async def list_owner_conversations(tenant_id: str, user: dict) -> dict:
    db = get_database()
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    tenant = await get_owned_tenant_or_403(tenant_oid, user)
    await ensure_tenant_module_enabled(tenant_oid, "ai_chat")
    cursor = db.conversations.find({"tenantId": tenant_oid}).sort("lastMessageAt", -1).limit(50)
    conversations = [serialize_document(conversation) async for conversation in cursor]
    return {"tenant": serialize_document(tenant), "items": conversations}


async def get_owner_conversation_detail(tenant_id: str, conversation_id: str, user: dict) -> dict:
    db = get_database()
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    tenant = await get_owned_tenant_or_403(tenant_oid, user)
    await ensure_tenant_module_enabled(tenant_oid, "ai_chat")
    conversation_oid = parse_object_id(conversation_id, "conversationId")
    conversation = await db.conversations.find_one({"_id": conversation_oid, "tenantId": tenant_oid})
    if not conversation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    messages = await load_conversation_messages(conversation_oid)
    return {"tenant": serialize_document(tenant), "conversation": serialize_document(conversation), "messages": messages}
