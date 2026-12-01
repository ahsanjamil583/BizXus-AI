import logging
import re
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta

from bson import ObjectId
from fastapi import HTTPException, status

# Cart line helpers live in app.core.cart_lines so the agent's basket can use them
# without importing this service. Re-exported here because callers already import
# them from this module.
from app.core.cart_lines import (  # noqa: F401
    build_cart_line,
    cart_checkout_quote,
    cart_line_key,
    cart_line_unit_price,
    commercial_lines,
    find_cart_line,
    saved_cart_selection_matches,
)
from app.core.item_views import customer_item_view
from app.core.object_ids import parse_object_id, serialize_document
from app.core.public_views import customer_order_view, public_business_view
from app.db.atomic_checkout import atomic_checkout
from app.db.mongodb import get_database
from app.services.ai_chat_service import clear_customer_conversation_draft
from app.services.business_notification_service import create_business_notification
from app.services.category_config_service import validate_tenant_fulfillment
from app.services.custom_field_service import (
    list_customer_transaction_fields,
    list_public_item_fields,
    validate_custom_values_for_tenant_oid,
)
from app.services.customer_cart_store import (
    active_cart_scope,
    add_line,
    cart_changed,
    cart_snapshot_query,
    cart_version,
    consume_cart,
    mutate_cart_items,
    write_cart_items,
)
from app.services.customer_notification_service import create_customer_notification
from app.services.customer_portal_common_service import (
    MARKETPLACE_ITEM_QUERY,
    MARKETPLACE_TENANT_QUERY,
    get_customer_profile_and_user,
    get_marketplace_item_or_404,
    get_marketplace_tenant_or_404,
)
from app.services.customer_service import ensure_customer_record_for_tenant, sync_customer_stats_for_transaction
from app.services.inventory_service import reserve_transaction_stock
from app.services.localization_service import normalize_optional_pk_phone_or_blank
from app.services.order_message_service import notify_order_placed
from app.services.order_validation_service import normalize_fulfillment, normalize_notes
from app.services.payment_service import (
    get_customer_payment_options_for_tenant,
    list_customer_payment_records_for_transaction,
    normalize_customer_payment_preference,
    summarize_payment_records_for_transaction,
)
from app.services.shopping_context_service import (
    save_shopping_context,
    shopping_conversation_lock,
    unlocked_shopping_conversation,
)
from app.services.smart_order_service import MAX_LINE_QUANTITY, build_transaction_line, claim_order_submission, resolve_requested_order_items
from app.services.transaction_number_service import generate_transaction_number
from app.services.transaction_workflow_service import (
    get_initial_payment_status,
    get_initial_transaction_status,
    infer_transaction_type,
    normalize_transaction_type,
)
from app.services.whatsapp_service import get_customer_facing_whatsapp_agent

logger = logging.getLogger(__name__)


async def _get_customer_profile_and_user(current_user: dict) -> tuple[dict, str]:
    return await get_customer_profile_and_user(current_user)


async def _get_marketplace_tenant_or_404(slug: str) -> dict:
    return await get_marketplace_tenant_or_404(slug)


async def list_marketplace_businesses(search: str = "", city: str = "", category_id: str | None = None, page: int = 1, limit: int = 20) -> dict:
    db = get_database()
    page = max(page, 1)
    limit = min(max(limit, 1), 100)
    query = dict(MARKETPLACE_TENANT_QUERY)
    if city:
        query["address.city"] = {"$regex": re.escape(city[:200]), "$options": "i"}
    if category_id:
        query["businessCategoryId"] = parse_object_id(category_id, "businessCategoryId")
    if search:
        search = re.escape(search[:200])
        query["$or"] = [
            {"name": {"$regex": search, "$options": "i"}},
            {"description": {"$regex": search, "$options": "i"}},
            {"address.city": {"$regex": search, "$options": "i"}},
        ]

    total = await db.tenants.count_documents(query)
    cursor = db.tenants.find(query).sort("createdAt", -1).skip((page - 1) * limit).limit(limit)
    items = []
    async for tenant in cursor:
        serialized = public_business_view(tenant)
        serialized["whatsappAgent"] = await get_customer_facing_whatsapp_agent(tenant)
        items.append(serialized)
    return {
        "items": items,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "totalPages": (total + limit - 1) // limit,
        },
    }


# --- Cross-business catalog -------------------------------------------------
# Customers should be able to shop by product without picking a business first.
# The per-business endpoints stay as they are; this aggregates over exactly the
# same "published and publicly visible" tenant set.

def _storefront_summary(tenant: dict) -> dict:
    """The small, safe slice of a business shown on a product card."""
    address = tenant.get("address") or {}
    return {
        # id is needed for cart/order payloads; it is never rendered in the UI.
        "id": str(tenant.get("_id")),
        "name": tenant.get("name", ""),
        "slug": tenant.get("slug", ""),
        "city": address.get("city", ""),
        "province": address.get("province", ""),
        "websiteStatus": tenant.get("websiteStatus", ""),
        "hasPublishedWebsite": tenant.get("websiteStatus") == "published",
    }


async def list_marketplace_catalog(
    search: str = "",
    item_type: str | None = None,
    city: str = "",
    business_category_id: str | None = None,
    category: str = "",
    page: int = 1,
    limit: int = 24,
) -> dict:
    db = get_database()
    page = max(page, 1)
    limit = min(max(limit, 1), 60)

    tenant_query = dict(MARKETPLACE_TENANT_QUERY)
    if city:
        tenant_query["address.city"] = {"$regex": re.escape(city[:200]), "$options": "i"}
    if business_category_id:
        tenant_query["businessCategoryId"] = parse_object_id(business_category_id, "businessCategoryId")

    # Only the fields the storefront summary and the facets actually read, rather than
    # every field of every published tenant.
    tenants = await db.tenants.find(
        tenant_query,
        # _storefront_summary reads name, slug, address and websiteStatus; the facets
        # read address.city. Dropping websiteStatus here would silently make every
        # storefront card report that it has no published website.
        {"name": 1, "slug": 1, "address": 1, "websiteStatus": 1, "settings": 1, "businessCategoryId": 1},
    ).to_list(length=None)
    tenant_map = {tenant["_id"]: tenant for tenant in tenants}
    if not tenant_map:
        return {
            "items": [],
            "facets": {"categories": [], "itemTypes": [], "cities": []},
            "pagination": {"page": page, "limit": limit, "total": 0, "totalPages": 0},
        }

    tenant_ids = list(tenant_map.keys())
    base_query: dict = {**MARKETPLACE_ITEM_QUERY, "tenantId": {"$in": tenant_ids}}

    query = dict(base_query)
    if item_type:
        query["itemType"] = item_type
    if category:
        # Category names are per-tenant, so the filter matches on the name across
        # businesses. Asking the database for that one name is what this needs; loading
        # every category of every published tenant to find it was the expensive way.
        wanted = category.strip()
        matching_ids = [
            doc["_id"]
            async for doc in db.item_categories.find(
                {
                    "tenantId": {"$in": tenant_ids},
                    "isActive": {"$ne": False},
                    "name": {"$regex": f"^{re.escape(wanted[:200])}$", "$options": "i"},
                },
                {"_id": 1},
            )
        ]
        query["categoryId"] = {"$in": matching_ids} if matching_ids else {"$in": []}
    if search:
        safe = re.escape(search[:200])
        matching_tenant_ids = [
            tid for tid, tenant in tenant_map.items()
            if re.search(safe, str(tenant.get("name") or ""), re.IGNORECASE)
        ]
        query["$and"] = [
            {"$or": query.pop("$or")},
            {
                "$or": [
                    {"name": {"$regex": safe, "$options": "i"}},
                    {"description": {"$regex": safe, "$options": "i"}},
                    {"tags": {"$regex": safe, "$options": "i"}},
                    {"tenantId": {"$in": matching_tenant_ids}},
                ]
            },
        ]

    total = await db.items.count_documents(query)
    cursor = db.items.find(query).sort("createdAt", -1).skip((page - 1) * limit).limit(limit)

    page_items = [item async for item in cursor]

    # Facets come from the unfiltered published set so options never disappear as the
    # customer narrows the results. This used to load every item of every published
    # tenant into memory on every page view; grouping in the database returns one row
    # per distinct value instead.
    facet_rows = await db.items.aggregate(
        [
            {"$match": base_query},
            {"$group": {"_id": {"categoryId": "$categoryId", "itemType": "$itemType"}}},
        ]
    ).to_list(length=None)
    # Resolve names for exactly the categories in play - the ones on this page, plus the
    # distinct ones the facet turned up - rather than every category on the platform.
    needed_category_ids = {item.get("categoryId") for item in page_items if item.get("categoryId")}
    needed_category_ids.update(row["_id"].get("categoryId") for row in facet_rows if row["_id"].get("categoryId"))
    category_names = {
        doc["_id"]: (doc.get("name") or "").strip()
        async for doc in db.item_categories.find(
            {"_id": {"$in": list(needed_category_ids)}, "isActive": {"$ne": False}},
            {"name": 1},
        )
    } if needed_category_ids else {}

    items = []
    for item in page_items:
        view = customer_item_view(item)
        tenant = tenant_map.get(item.get("tenantId")) or {}
        view["business"] = _storefront_summary(tenant)
        view["categoryName"] = category_names.get(item.get("categoryId"), "")
        items.append(view)

    facet_categories = sorted({
        name for name in (category_names.get(row["_id"].get("categoryId"), "") for row in facet_rows) if name
    })
    facet_types = sorted({row["_id"].get("itemType") for row in facet_rows if row["_id"].get("itemType")})
    facet_cities = sorted({
        (tenant.get("address") or {}).get("city", "") for tenant in tenant_map.values()
        if (tenant.get("address") or {}).get("city")
    })

    return {
        "items": items,
        "facets": {"categories": facet_categories, "itemTypes": facet_types, "cities": facet_cities},
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "totalPages": (total + limit - 1) // limit,
        },
    }


async def get_marketplace_business(slug: str) -> dict:
    tenant = await _get_marketplace_tenant_or_404(slug)
    serialized = public_business_view(tenant)
    serialized["paymentOptions"] = await get_customer_payment_options_for_tenant(tenant["_id"])
    serialized["whatsappAgent"] = await get_customer_facing_whatsapp_agent(tenant)
    return serialized


async def list_marketplace_items(slug: str, search: str = "", item_type: str | None = None, page: int = 1, limit: int = 20) -> dict:
    db = get_database()
    tenant = await _get_marketplace_tenant_or_404(slug)
    page = max(page, 1)
    limit = min(max(limit, 1), 100)
    query = {**MARKETPLACE_ITEM_QUERY, "tenantId": tenant["_id"]}
    if item_type:
        query["itemType"] = item_type
    if search:
        search = re.escape(search[:200])
        query["$and"] = [
            {"$or": query.pop("$or")},
            {
                "$or": [
                    {"name": {"$regex": search, "$options": "i"}},
                    {"description": {"$regex": search, "$options": "i"}},
                    {"tags": {"$regex": search, "$options": "i"}},
                ]
            },
        ]

    total = await db.items.count_documents(query)
    fields = await list_public_item_fields(tenant["_id"])
    cursor = db.items.find(query).sort("createdAt", -1).skip((page - 1) * limit).limit(limit)
    return {
        "items": [customer_item_view(item, fields) async for item in cursor],
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "totalPages": (total + limit - 1) // limit,
        },
    }


async def get_marketplace_item(slug: str, item_id: str) -> dict:
    tenant = await _get_marketplace_tenant_or_404(slug)
    item = await get_marketplace_item_or_404(tenant["_id"], item_id)
    tenant_id = tenant["_id"]
    allowed_fields = {
        "id", "tenantId", "name", "description", "itemType", "categoryId", "sku", "unit", "price",
        "compareAtPrice", "currency", "status", "isSellable", "isBookable", "isStockTracked",
        "images", "stock", "variants", "serviceDetails", "customFieldDetails", "tags",
    }
    view = {key: value for key, value in customer_item_view(item, await list_public_item_fields(tenant_id)).items()
            if key in allowed_fields}
    db = get_database()
    if ObjectId.is_valid(item.get("categoryId")):
        category = await db.item_categories.find_one(
            {"_id": ObjectId(item["categoryId"]), "tenantId": tenant_id, "isActive": {"$ne": False}},
            {"name": 1},
        )
        if category:
            view["categoryName"] = category.get("name", "")

    view["images"] = [
        {"url": image["url"]} for image in (view.get("images") or [])
        if isinstance(image, dict) and isinstance(image.get("url"), str) and image["url"]
    ]
    variant_keys = {"name", "sku", "price", "compareAtPrice", "optionValues", "isDefault", "isActive", "stockStatus"}
    view["variants"] = [
        {key: value for key, value in variant.items() if key in variant_keys}
        for variant in view["variants"]
    ]
    service_keys = {"durationMinutes", "bufferMinutes", "deliveryMode"}
    if "serviceDetails" in view:
        view["serviceDetails"] = {key: value for key, value in (view["serviceDetails"] or {}).items() if key in service_keys}

    # Display only component names that are independently visible in this shop.
    # The stored bundle rows can also carry internal notes and historical names.
    components = [row for row in (item.get("bundleComponents") or []) if isinstance(row, dict)]
    component_ids = {ObjectId(row["itemId"]) for row in components if ObjectId.is_valid(row.get("itemId"))}
    component_names = {
        str(row["_id"]): row["name"]
        async for row in db.items.find(
            {**MARKETPLACE_ITEM_QUERY, "tenantId": tenant_id, "_id": {"$in": list(component_ids)}},
            {"name": 1},
        ) if row.get("name")
    } if component_ids else {}
    view["bundleComponents"] = [
        {"itemId": str(row["itemId"]), "itemName": component_names[str(row["itemId"])],
         "quantity": row.get("quantity"), "isOptional": bool(row.get("isOptional"))}
        for row in components if str(row.get("itemId")) in component_names
    ]
    return view


async def _resolve_item_for_customer(tenant_oid: ObjectId, item_id: str) -> dict:
    return await get_marketplace_item_or_404(tenant_oid, item_id)


def _review_cart_line(source_item, saved):
    if (not source_item or source_item.get("status") != "active"
            or not (source_item.get("isSellable") or source_item.get("isBookable"))):
        return None, "This item is no longer available. Remove it to continue."
    try:
        resolved, _ = build_transaction_line(source_item, saved)
    except HTTPException:
        return None, "This item or quantity is no longer available. Update or remove it to continue."
    if not saved_cart_selection_matches(saved, resolved):
        return None, "This variant changed. Remove this line and add the variant you want."
    return resolved, ""


async def get_customer_cart(current_user: dict) -> list[dict]:
    db = get_database()
    _, user_id = await _get_customer_profile_and_user(current_user)
    cursor = db.carts.find({"customerUserId": ObjectId(user_id), "status": "active", "items.0": {"$exists": True}}).sort("updatedAt", -1)
    carts = []
    async for cart in cursor:
        tenant = await db.tenants.find_one({"_id": cart["tenantId"]})
        item_ids = [item["itemId"] for item in cart.get("items", [])]
        item_map = {
            item["_id"]: item
            async for item in db.items.find({"_id": {"$in": item_ids}, "tenantId": cart["tenantId"]})
        } if item_ids else {}
        serialized = serialize_document(cart)
        serialized["cartVersion"] = cart_version(cart)
        serialized["tenant"] = public_business_view(tenant) if tenant else None
        transaction_custom_fields = await list_customer_transaction_fields(cart["tenantId"])
        from app.services.category_config_service import tenant_fulfillment_rules
        fulfillment_rules = tenant_fulfillment_rules(tenant or {})
        payment_options = await get_customer_payment_options_for_tenant(cart["tenantId"])
        serialized["checkoutConfig"] = {
            "allowedFulfillmentTypes": fulfillment_rules.get("allowedTypes", ["none"]),
            "defaultFulfillmentType": fulfillment_rules.get("defaultType", "none"),
            "transactionCustomFields": transaction_custom_fields,
            "paymentOptions": payment_options,
        }
        items_detailed = []
        reviewed_lines = []
        for line in cart.get("items", []):
            source_item = item_map.get(line["itemId"])
            # customer_item_view, not serialize_document: the raw document carries
            # costPrice and exact on-hand quantities, and this endpoint is the one place
            # in the customer portal that was handing them to the customer.
            item_data = customer_item_view(source_item) if source_item else {"id": str(line["itemId"]), "name": "Unavailable"}
            reviewed, issue = _review_cart_line(source_item, line)
            selection = reviewed if reviewed else line
            item_data["quantity"] = line.get("quantity", 1)
            item_data["lineId"] = line.get("lineId", str(line["itemId"]))
            item_data["selectedVariantIndex"] = selection.get("selectedVariantIndex")
            item_data["selectedVariantName"] = selection.get("selectedVariantName", "")
            item_data["selectedOptions"] = selection.get("selectedOptions") or {}
            item_data["variantSku"] = selection.get("variantSku", "")
            if reviewed:
                item_data["unitPrice"] = reviewed["unitPrice"]
                item_data["currency"] = reviewed["currency"]
                item_data["subtotal"] = reviewed["subtotal"]
                reviewed_lines.append(reviewed)
            else:
                item_data["unitPrice"] = None
                item_data["checkoutIssue"] = issue
            items_detailed.append(item_data)
        serialized["checkoutQuote"] = (
            cart_checkout_quote(serialized["cartVersion"], reviewed_lines)
            if reviewed_lines and len(reviewed_lines) == len(items_detailed) else None
        )
        serialized["checkoutSubtotal"] = round(sum(line["subtotal"] for line in reviewed_lines), 2)
        serialized["itemsDetailed"] = items_detailed
        carts.append(serialized)
    return carts


async def list_customer_favorites(current_user: dict) -> list[dict]:
    db = get_database()
    _, user_id = await _get_customer_profile_and_user(current_user)
    rows = await db.customer_favorites.find({"customerUserId": ObjectId(user_id)}).sort("createdAt", -1).to_list(length=500)
    if not rows:
        return []

    # One query per collection instead of two per favourite.
    tenant_map = {
        tenant["_id"]: tenant
        async for tenant in db.tenants.find({"_id": {"$in": list({row["tenantId"] for row in rows})}})
    }
    item_map = {
        item["_id"]: item
        async for item in db.items.find({"_id": {"$in": list({row["itemId"] for row in rows})}})
    }

    favorites = []
    for favorite in rows:
        tenant = tenant_map.get(favorite["tenantId"])
        item = item_map.get(favorite["itemId"])
        if not tenant or not item:
            continue
        serialized = serialize_document(favorite)
        serialized["tenant"] = public_business_view(tenant)
        serialized["item"] = customer_item_view(item)
        favorites.append(serialized)
    return favorites


async def add_customer_favorite(payload, current_user: dict) -> list[dict]:
    db = get_database()
    profile, user_id = await _get_customer_profile_and_user(current_user)
    tenant_oid = parse_object_id(payload.tenantId, "tenantId")
    item = await _resolve_item_for_customer(tenant_oid, payload.itemId)
    # Favouriting is a write path like cart, checkout and reorder, and it creates a
    # customer record on the business. It had no tenant guard at all, so a hidden,
    # unpublished or inactive business still accepted favourites by id from a stranger.
    tenant = await db.tenants.find_one(
        {
            "_id": tenant_oid,
            "status": "active",
            "websiteStatus": "published",
            "settings.publicVisibility": True,
            "enabledModuleCodes": "customer_portal",
        }
    )
    # Same shape as cart, checkout and reorder: refuse outright rather than carrying on
    # with the favourite while quietly skipping the customer record. A hidden business
    # should not gain favourites either.
    if not tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marketplace business not found.")
    await ensure_customer_record_for_tenant(
        tenant,
        customer_user_id=current_user["_id"],
        customer_profile_id=profile["_id"],
        name=current_user.get("fullName", ""),
        phone=normalize_optional_pk_phone_or_blank(profile.get("phone") or current_user.get("phone", "")),
        email=current_user.get("email", ""),
        address=profile.get("defaultAddress") or {},
        source_tag="customer_portal",
    )
    now = datetime.now(UTC)
    await db.customer_favorites.update_one(
        {"customerUserId": ObjectId(user_id), "tenantId": tenant_oid, "itemId": item["_id"]},
        {
            "$setOnInsert": {
                "customerUserId": ObjectId(user_id),
                "tenantId": tenant_oid,
                "itemId": item["_id"],
                "createdAt": now,
                "updatedAt": now,
            }
        },
        upsert=True,
    )
    return await list_customer_favorites(current_user)


async def remove_customer_favorite(item_id: str, tenant_id: str, current_user: dict) -> list[dict]:
    db = get_database()
    _, user_id = await _get_customer_profile_and_user(current_user)
    item_oid = parse_object_id(item_id, "itemId")
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    await db.customer_favorites.delete_one({"customerUserId": ObjectId(user_id), "tenantId": tenant_oid, "itemId": item_oid})
    return await list_customer_favorites(current_user)


async def add_cart_item(payload, current_user: dict, *, chat_quote: dict | None = None) -> list[dict]:
    db = get_database()
    profile, user_id = await _get_customer_profile_and_user(current_user)
    tenant_oid = parse_object_id(payload.tenantId, "tenantId")
    tenant = await db.tenants.find_one(
        {
            "_id": tenant_oid,
            "status": "active",
            "websiteStatus": "published",
            # A business that has hidden itself must not keep taking orders by id.
            # Every read path already applies this; the write paths did not.
            "settings.publicVisibility": True,
            "enabledModuleCodes": "customer_portal",
        }
    )
    if not tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marketplace business not found.")

    await ensure_customer_record_for_tenant(
        tenant,
        customer_user_id=current_user["_id"],
        customer_profile_id=profile["_id"],
        name=current_user.get("fullName", ""),
        phone=normalize_optional_pk_phone_or_blank(profile.get("phone") or current_user.get("phone", "")),
        email=current_user.get("email", ""),
        address=profile.get("defaultAddress") or {},
        source_tag="customer_portal",
    )
    item = await _resolve_item_for_customer(tenant_oid, payload.itemId)
    line = build_cart_line(item, payload)

    def add(lines):
        if chat_quote is not None:
            from app.services.smart_order_service import active_variants, build_transaction_line

            if not item.get("isSellable") or bool(active_variants(item)) != (payload.selectedVariantIndex is not None):
                raise cart_changed()
            if any(line.get(key) != chat_quote.get(key) for key in ("selectedVariantName", "selectedOptions", "variantSku")):
                raise cart_changed()
            prior = next((row for row in lines if cart_line_key(row) == cart_line_key(line)), None)
            combined = int((prior or {}).get("quantity", 0)) + payload.quantity
            resolved, _ = build_transaction_line(item, {**line, "quantity": combined})
            if resolved["unitPrice"] != chat_quote["expectedUnitPrice"]:
                raise cart_changed()
        add_line(lines, line)

    await mutate_cart_items(db, active_cart_scope(ObjectId(user_id), tenant_oid), add)
    return await get_customer_cart(current_user)


@asynccontextmanager
async def _chat_cart_edit_guard(cart: dict, user_id: str):
    """Panel edits are explicit customer actions, never confirmations of AI proposals.

    Keep the tenant's conversation lease during the cart edit, invalidate outstanding
    proposals and draft orders before changing the basket, and preserve chat history.
    Both the ordinary cart page and the chat panel use this guard.
    """
    db = get_database()
    conversation = await db.conversations.find_one({
        "tenantId": cart["tenantId"], "customerUserId": ObjectId(user_id),
        "channel": "customer_portal", "status": "open",
    })
    if not conversation:
        yield cart
        return
    async with shopping_conversation_lock(conversation) as locked:
        current = await db.carts.find_one({"_id": cart["_id"], "customerUserId": ObjectId(user_id), "status": "active"})
        if not current:
            raise HTTPException(status_code=409, detail="The cart changed. Refresh it before editing.")
        if locked.get("pendingOrderDraft") or locked.get("chatCheckoutReview") or (locked.get("pendingBasketConfirmation") or {}).get("actions"):
            context = locked.get("shoppingContext") or {"mode": "business"}
            await save_shopping_context(locked, context)
        yield current


async def update_cart_item(line_reference: str, payload, current_user: dict, *, chat_edit: bool = False) -> list[dict]:
    """Change the quantity of one cart line; legacy itemId references still work."""
    db = get_database()
    _, user_id = await _get_customer_profile_and_user(current_user)
    carts = await db.carts.find({"customerUserId": ObjectId(user_id), "status": "active"}).to_list(length=None)
    for cart in carts:
        if not find_cart_line(cart, line_reference):
            continue
        async with _chat_cart_edit_guard(cart, user_id) as current:
            lines = deepcopy(current["items"])
            target = find_cart_line({"items": lines}, line_reference)
            if not target:
                raise cart_changed()
            quantity = max(1, min(int(payload.quantity), MAX_LINE_QUANTITY))
            if target.get("quantity") != quantity:
                target["quantity"] = quantity
                if not await write_cart_items(db, active_cart_scope(ObjectId(user_id), current["tenantId"]), current, lines):
                    raise cart_changed()
        return await get_customer_cart(current_user)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found.")


async def remove_cart_item(line_reference: str, current_user: dict, *, chat_edit: bool = False) -> list[dict]:
    """Remove only the selected line, including when variants share an itemId."""
    db = get_database()
    _, user_id = await _get_customer_profile_and_user(current_user)
    carts = await db.carts.find({"customerUserId": ObjectId(user_id), "status": "active"}).to_list(length=None)
    for cart in carts:
        if not find_cart_line(cart, line_reference):
            continue
        async with _chat_cart_edit_guard(cart, user_id) as current:
            target = find_cart_line(current, line_reference)
            if not target:
                raise cart_changed()
            remaining = [line for line in current.get("items", []) if line is not target]
            if not await write_cart_items(db, active_cart_scope(ObjectId(user_id), current["tenantId"]), current, remaining):
                raise cart_changed()
        return await get_customer_cart(current_user)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found.")


async def _build_transaction_from_items(
    tenant: dict,
    items: list[dict],
    fulfillment: dict,
    notes: str,
    custom_fields: dict,
    current_user: dict,
    profile: dict,
    source: str,
    requested_transaction_type: str | None = None,
    payment_method: str | None = None,
    *,
    _transaction_id=None,
    _whatsapp_conversation_id=None,
    _expected_subtotal=None,
    _expected_commercial_lines=None,
    _expected_checkout_quote=None,
    _chat_checkout=False,
    _checkout_marker=None,
    _draft_conversation_id=None,
    _session=None,
) -> dict:
    db = get_database()
    db_options = {"session": _session} if _session is not None else {}
    normalized_fulfillment = normalize_fulfillment(fulfillment)
    validate_tenant_fulfillment(tenant, normalized_fulfillment)
    normalized_notes = normalize_notes(notes)
    normalized_custom_fields = await validate_custom_values_for_tenant_oid(tenant["_id"], "transactions", "transaction", custom_fields or {}, form_only=True)
    if not normalized_custom_fields["valid"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=normalized_custom_fields["errors"])
    try:
        resolved_items, order_items, subtotal = await resolve_requested_order_items(tenant, items, db, **db_options)
    except HTTPException as exc:
        if _expected_checkout_quote and exc.status_code in {404, 422}:
            raise cart_changed() from exc
        raise
    if _expected_checkout_quote:
        actual_quote = cart_checkout_quote(_checkout_marker["version"], order_items)
        if actual_quote != _expected_checkout_quote or any(
            not saved_cart_selection_matches(saved, resolved)
            for saved, resolved in zip(items, order_items, strict=True)
        ):
            raise HTTPException(409, "A product, variant, or price changed. Review your updated cart before placing the order.")
    if _expected_subtotal is not None and subtotal != _expected_subtotal:
        raise HTTPException(409, "Prices changed. Review the updated cart before confirming.")

    if _expected_commercial_lines is not None:
        from app.services.chat_checkout_service import conflict
        if commercial_lines(order_items) != _expected_commercial_lines:
            raise conflict()

    now = datetime.now(UTC)
    transaction_type = infer_transaction_type(normalize_transaction_type(requested_transaction_type), resolved_items)
    customer_phone = normalize_optional_pk_phone_or_blank(profile.get("phone") or current_user.get("phone", ""))
    payment_options = await get_customer_payment_options_for_tenant(tenant["_id"])
    payment_preference = normalize_customer_payment_preference(payment_method, payment_options)
    available_methods = [m.get("code") for m in (payment_options.get("methods") or [])]
    if _chat_checkout or payment_preference["method"] == "stripe_test":
        from app.services.stripe_checkout_service import validate_chat_payment
        validate_chat_payment(payment_preference["method"], transaction_type, order_items, subtotal, available_methods=available_methods)
    transaction = {
        "tenantId": tenant["_id"],
        "branchId": None,
        "customerId": None,
        "customerUserId": current_user["_id"],
        "customerProfileId": profile["_id"],
        "transactionType": transaction_type,
        "transactionNumber": await generate_transaction_number(tenant["_id"], transaction_type, **db_options),
        "source": source,
        "status": get_initial_transaction_status(transaction_type),
        "items": order_items,
        "pricing": {
            "currency": order_items[0].get("currency", "PKR") if order_items else "PKR",
            "subtotal": subtotal,
            "discount": 0,
            "tax": 0,
            "deliveryFee": 0,
            "total": subtotal,
        },
        "paymentStatus": get_initial_payment_status(transaction_type),
        "paymentSummary": {
            "total": subtotal,
            "paid": 0,
            "cod": 0,
            "pending": 0,
            "rejected": 0,
            "refunded": 0,
            "balance": subtotal,
        },
        "paymentPreference": payment_preference,
        "paymentInstructions": payment_options,
        "fulfillment": normalized_fulfillment,
        "customerSnapshot": {
            "name": current_user.get("fullName", ""),
            "phone": customer_phone,
            "email": current_user.get("email", ""),
        },
        "notes": normalized_notes,
        "internalNotes": "",
        "customFields": normalized_custom_fields["values"],
        "statusHistory": [
            {
                "field": "status",
                "from": None,
                "to": get_initial_transaction_status(transaction_type),
                "note": f"Created from {source}.",
                "changedAt": now,
                "changedByUserId": current_user["_id"],
            }
        ],
        "createdBy": current_user["_id"],
        "createdAt": now,
        "updatedAt": now,
    }
    if _chat_checkout:
        transaction["chatCheckout"] = True
    if payment_preference["method"] == "stripe_test" and transaction_type == "order":
        from app.core.config import settings as app_settings
        transaction["reservationExpiresAt"] = now + timedelta(minutes=app_settings.stripe_unpaid_reservation_minutes)
        transaction["reservationPolicy"] = "stripe_unpaid_timeout"
    if _transaction_id is not None:
        transaction["_id"] = _transaction_id
    if _whatsapp_conversation_id is not None:
        transaction["whatsappConversationId"] = _whatsapp_conversation_id
        transaction["channel"] = "whatsapp"
    if _checkout_marker is not None:
        transaction["cartCheckout"] = _checkout_marker
    if _draft_conversation_id is not None:
        transaction["draftCheckoutConversationId"] = _draft_conversation_id
    transaction["_id"] = (await db.transactions.insert_one(transaction, **db_options)).inserted_id
    if _session is not None:
        return await reserve_transaction_stock(transaction, current_user.get("_id"), session=_session)
    try:
        transaction = await reserve_transaction_stock(transaction, current_user.get("_id"))
    except Exception:
        await db.transactions.delete_one({"_id": transaction["_id"]})
        raise
    await after_customer_checkout(tenant, transaction, current_user)
    return transaction


async def after_customer_checkout(tenant, transaction, current_user):
    """External effects run after the database commit and only for a newly placed order."""
    try:
        transaction["customerId"] = await sync_customer_stats_for_transaction(tenant, transaction)
    except Exception:
        logger.exception("Customer stats sync failed for %s.", transaction.get("transactionNumber"))
    try:
        await _announce_new_transaction(tenant, transaction, transaction["transactionType"], transaction["source"], current_user)
    except Exception:
        logger.exception("Order notifications failed for %s.", transaction.get("transactionNumber"))


async def _announce_new_transaction(tenant: dict, transaction: dict, transaction_type: str, source: str, current_user: dict) -> None:
    """Owner alert, customer confirmation and the order-placed message. Best effort."""
    await create_business_notification(
        tenant["_id"],
        "order_alert",
        f"New {transaction_type.replace('_', ' ')} {transaction['transactionNumber']}",
        f"{transaction.get('customerSnapshot', {}).get('name') or 'A customer'} created a new {transaction_type.replace('_', ' ')} from {source}.",
        priority="high" if transaction_type == "order" else "medium",
        metadata={
            "transactionId": str(transaction["_id"]),
            "transactionNumber": transaction["transactionNumber"],
            "transactionType": transaction_type,
            "source": source,
            "customerName": transaction.get("customerSnapshot", {}).get("name", ""),
            "tenantSlug": tenant.get("slug", ""),
        },
    )
    # Best-effort: a confirmation that cannot be sent must never undo the order.
    await notify_order_placed(transaction, tenant)
    await create_customer_notification(
        current_user["_id"],
        tenant["_id"],
        "transaction_created",
        f"{transaction['transactionNumber']} created",
        f"Your {transaction_type.replace('_', ' ')} was created successfully for {tenant.get('name', 'this business')}.",
        {"transactionId": str(transaction["_id"]), "transactionType": transaction_type, "tenantSlug": tenant.get("slug", "")},
    )


async def create_customer_transaction(payload, current_user: dict) -> dict:
    db = get_database()
    profile, user_id = await _get_customer_profile_and_user(current_user)
    tenant_oid = parse_object_id(payload.tenantId, "tenantId")
    tenant = await db.tenants.find_one(
        {
            "_id": tenant_oid,
            "status": "active",
            "websiteStatus": "published",
            # A business that has hidden itself must not keep taking orders by id.
            # Every read path already applies this; the write paths did not.
            "settings.publicVisibility": True,
            "enabledModuleCodes": "customer_portal",
        }
    )
    if not tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marketplace business not found.")

    scope = active_cart_scope(ObjectId(user_id), tenant_oid)
    requested_version = getattr(payload, "cartVersion", None)
    requested_quote = getattr(payload, "checkoutQuote", None)
    explicit_version = bool(requested_version)
    if not explicit_version:
        current = await db.carts.find_one(scope)
        if not current or not current.get("items"):
            raise HTTPException(422, "Cart is empty.")
        requested_version = cart_version(current)
    if not requested_quote:
        raise HTTPException(409, "Refresh your cart and review the current items and prices before checkout.")
    requested_cart_id = ObjectId(requested_version.split(":")[0])

    async def place(session):
        if explicit_version:
            previous = await db.transactions.find_one({
                "customerUserId": current_user["_id"], "tenantId": tenant_oid,
                "cartCheckout.cartId": requested_cart_id, "cartCheckout.version": requested_version,
                "cartCheckout.channel": "cart",
            }, session=session)
            if previous:
                previous_quote = previous["cartCheckout"].get("quote")
                if previous_quote and previous_quote != requested_quote:
                    raise HTTPException(409, "This cart already has an order. Check your orders before trying again.")
                return previous, False
        cart = await db.carts.find_one(scope, session=session)
        if cart_version(cart) != requested_version:
            raise cart_changed()
        if not cart or not cart.get("items"):
            raise HTTPException(422, "Cart is empty.")
        order_id = ObjectId()
        await consume_cart(db, cart, order_id, session=session)
        transaction = await _build_transaction_from_items(
            tenant, cart["items"], payload.fulfillment, payload.notes, payload.customFields,
            current_user, profile, "customer_portal", getattr(payload, "transactionType", None), getattr(payload, "paymentMethod", None),
            _transaction_id=order_id, _session=session, _expected_checkout_quote=requested_quote,
            _checkout_marker={"cartId": cart["_id"], "version": requested_version, "quote": requested_quote, "channel": "cart"},
        )
        return transaction, True

    transaction, created = await atomic_checkout(db, place)
    if created:
        await after_customer_checkout(tenant, transaction, current_user)
    return customer_order_view(transaction)


async def _claim_conversation_draft(slug: str, conversation_id, current_user: dict, *, revision=None, items=(), attempt_id=None, version=None, session=None) -> None:
    """Take the pending draft off the conversation before acting on it.

    Whoever clears it is the one allowed to place the order. A second request finds it
    already gone and is refused, which is what stops a double submit from creating two
    orders and reserving the stock twice.
    """
    if not conversation_id and revision is not None:
        raise HTTPException(status_code=422, detail="A conversation is required with a chat context revision.")
    db = get_database()
    options = {"session": session} if session is not None else {}
    tenant = await db.tenants.find_one({"slug": slug}, {"_id": 1}, **options)
    if not tenant:
        return
    if not conversation_id:
        # Preserve old direct submissions only when no context-aware conversation exists.
        active = await db.conversations.find_one({"tenantId": tenant["_id"], "customerUserId": current_user["_id"],
            "channel": "customer_portal", "status": "open", "shoppingContext.revision": {"$gt": 0}}, {"_id": 1}, **options)
        if active:
            raise HTTPException(status_code=409, detail="Refresh the chat and confirm the current order draft.")
        return
    query = {
        "_id": parse_object_id(str(conversation_id), "conversationId"),
        "tenantId": tenant["_id"],
        "customerUserId": current_user["_id"],
        "channel": "customer_portal",
        "status": "open",
        "pendingOrderDraft": {"$nin": [None, {}]},
        **unlocked_shopping_conversation(datetime.now(UTC)),
    }
    if revision is None:
        # Revisionless clients may only claim genuinely unswitched legacy drafts.
        query["$and"] = [{"$or": [{"shoppingContext.revision": 0}, {"shoppingContext.revision": {"$exists": False}}]}]
    if revision is not None or attempt_id is not None:
        if revision in (None, 0):
            query["$and"] = [{"$or": [{"shoppingContext.revision": 0}, {"shoppingContext.revision": {"$exists": False}}]}]
        else:
            query["shoppingContext.revision"] = revision
        conversation = await db.conversations.find_one(query, {"pendingOrderDraft": 1, "shoppingContext.focusedItemId": 1}, **options)
        draft = (conversation or {}).get("pendingOrderDraft") or {}
        if (attempt_id and draft.get("attemptId") != attempt_id) or draft.get("cartVersion") != version:
            raise cart_changed()
        focused_id = ((conversation or {}).get("shoppingContext") or {}).get("focusedItemId")
        if focused_id:
            await get_marketplace_item_or_404(tenant["_id"], focused_id)
        def line_identity(line):
            return (str(line.get("itemId")), line.get("selectedVariantIndex"), line.get("selectedVariantName") or "",
                    line.get("variantSku") or "", line.get("selectedOptions") or {})

        expected = draft.get("items") or []
        if not expected or [line_identity(line) for line in items] != [line_identity(line) for line in expected]:
            raise HTTPException(status_code=409, detail="The chat order draft changed. Review the current draft before confirming.")
        query["pendingOrderDraft"] = draft
    if revision is None and attempt_id is None:
        query["pendingOrderDraft.cartVersion"] = version
    claimed = await db.conversations.find_one_and_update(
        query,
        {"$set": {"pendingOrderDraft": {}, "updatedAt": datetime.now(UTC)}},
        **options,
    )
    if not claimed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That draft order has already been placed. Open your orders to see it.",
        )


async def confirm_customer_draft_order(slug: str, payload, current_user: dict) -> dict:
    db = get_database()
    profile, _ = await _get_customer_profile_and_user(current_user)
    tenant = await _get_marketplace_tenant_or_404(slug)
    conversation_id = getattr(payload, "conversationId", None)
    revision = getattr(payload, "contextRevision", None)
    attempt_id = getattr(payload, "draftAttemptId", None)
    if attempt_id and not conversation_id:
        raise HTTPException(422, "A conversation is required with a draft attempt.")
    order_id = ObjectId(attempt_id) if attempt_id else ObjectId()
    scope = active_cart_scope(current_user["_id"], tenant["_id"])

    async def place(session):
        if attempt_id:
            previous = await db.transactions.find_one({
                "_id": order_id, "tenantId": tenant["_id"], "customerUserId": current_user["_id"],
                "draftCheckoutConversationId": ObjectId(conversation_id),
            }, session=session)
            if previous:
                return previous, False
        cart = await db.carts.find_one(scope, session=session)
        if cart and cart.get("items"):
            raise HTTPException(409, "Review the current cart instead of submitting a separate draft.")
        # Fence the absence/emptiness of a cart. A competing first addition either
        # wins the unique insert or sees this committed empty cart and retries.
        if cart:
            updated = await db.carts.update_one(cart_snapshot_query(cart),
                {"$set": {"itemsRevision": ObjectId()}}, session=session)
            if not updated.matched_count:
                raise cart_changed()
        else:
            now = datetime.now(UTC)
            await db.carts.insert_one({**scope, "items": [], "itemsRevision": ObjectId(),
                                      "createdAt": now, "updatedAt": now}, session=session)
        await _claim_conversation_draft(slug, conversation_id, current_user, revision=revision,
            items=payload.items, attempt_id=attempt_id, version=cart_version(cart), session=session)
        if not conversation_id:
            # Truly legacy clients have no draft identifier. Preserve the existing
            # duplicate submission window, but commit its claim with the order.
            await claim_order_submission(db, tenant["_id"], [
                str(current_user["_id"]),
                *(f"{entry.get('itemId', '')}x{entry.get('quantity', 1)}" for entry in payload.items),
            ], session=session)
        order = await _build_transaction_from_items(
            tenant, payload.items, payload.fulfillment, payload.notes, payload.customFields,
            current_user, profile, "customer_portal", getattr(payload, "transactionType", None),
            getattr(payload, "paymentMethod", None), _chat_checkout=True, _transaction_id=order_id,
            _session=session, _draft_conversation_id=ObjectId(conversation_id) if conversation_id else None,
        )
        return order, True

    transaction, created = await atomic_checkout(db, place)
    if created:
        await after_customer_checkout(tenant, transaction, current_user)
        try:
            await clear_customer_conversation_draft(slug, conversation_id, current_user, transaction)
        except Exception:
            logger.exception("Chat draft cleanup failed after order %s was placed.", transaction.get("transactionNumber"))
    return customer_order_view(transaction)


async def list_customer_transactions(current_user: dict, page: int = 1, limit: int = 20) -> dict:
    db = get_database()
    page = max(page, 1)
    limit = min(max(limit, 1), 100)
    total = await db.transactions.count_documents({"customerUserId": current_user["_id"]})
    cursor = (
        db.transactions.find({"customerUserId": current_user["_id"]})
        .sort("createdAt", -1)
        .skip((page - 1) * limit)
        .limit(limit)
    )
    items = []
    async for order in cursor:
        serialized = customer_order_view(order)
        serialized["paymentProofSummary"] = await summarize_payment_records_for_transaction(order, for_customer=True)
        items.append(serialized)
    return {
        "items": items,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "totalPages": (total + limit - 1) // limit,
        },
    }


async def get_customer_transaction(order_id: str, current_user: dict) -> dict:
    db = get_database()
    order_oid = parse_object_id(order_id, "orderId")
    order = await db.transactions.find_one({"_id": order_oid, "customerUserId": current_user["_id"]})
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transaction not found.")
    serialized = customer_order_view(order)
    serialized["paymentInstructions"] = await get_customer_payment_options_for_tenant(order["tenantId"])
    serialized["paymentRecords"] = await list_customer_payment_records_for_transaction(order)
    if (order.get("paymentPreference") or {}).get("method") == "cod":
        from app.services.payment_service import _calculate_payment_summary, _payment_status_from_summary
        summary = await _calculate_payment_summary(order["tenantId"], order, records=serialized["paymentRecords"])
        serialized["paymentSummary"] = summary
        serialized["paymentStatus"] = _payment_status_from_summary(order, summary)
    serialized["paymentProofSummary"] = await summarize_payment_records_for_transaction(order, for_customer=True)
    return serialized


async def reorder_customer_transaction(order_id: str, current_user: dict) -> dict:
    db = get_database()
    _, user_id = await _get_customer_profile_and_user(current_user)
    order_oid = parse_object_id(order_id, "orderId")
    transaction = await db.transactions.find_one({"_id": order_oid, "customerUserId": current_user["_id"]})
    if not transaction:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transaction not found.")
    tenant = await db.tenants.find_one(
        {
            "_id": transaction["tenantId"],
            "status": "active",
            "websiteStatus": "published",
            # A business that has hidden itself must not keep taking orders by id.
            # Every read path already applies this; the write paths did not.
            "settings.publicVisibility": True,
            "enabledModuleCodes": "customer_portal",
        }
    )
    if not tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marketplace business not found.")
    additions = []
    for ordered in transaction.get("items", []):
        live_item = await db.items.find_one({
            "_id": ordered["itemId"], "tenantId": tenant["_id"], "status": "active",
            "$or": [{"isSellable": True}, {"isBookable": True}],
        })
        if live_item:
            quantity = min(max(int(ordered.get("quantity", 1) or 1), 1), MAX_LINE_QUANTITY)
            additions.append(build_cart_line(live_item, _ReorderLineRequest(ordered, quantity)))

    def add_order_lines(lines):
        for line in additions:
            add_line(lines, line)

    await mutate_cart_items(db, active_cart_scope(ObjectId(user_id), tenant["_id"]), add_order_lines)
    lines_added = len(additions)
    await create_customer_notification(
        current_user["_id"],
        tenant["_id"],
        "reorder_ready",
        f"Reorder prepared for {tenant.get('name', 'business')}",
        f"Items from {transaction.get('transactionNumber', 'your transaction')} were added back to your cart.",
        {"transactionId": str(transaction["_id"]), "tenantSlug": tenant.get("slug", "")},
    )
    return {
        "transactionId": str(transaction["_id"]),
        "tenantSlug": tenant.get("slug", ""),
        # Lines actually reordered, not the size of the whole cart.
        "itemsAdded": lines_added,
    }


class _ReorderLineRequest:
    """Adapts a stored transaction line to the add-to-cart request shape.

    `build_cart_line` resolves the variant through the same helper the order builder
    uses, so a variant that no longer exists is refused here rather than silently
    swapped for the default at checkout.
    """

    def __init__(self, ordered: dict, quantity: int) -> None:
        self.itemId = str(ordered.get("itemId", ""))
        self.quantity = quantity
        self.selectedVariantIndex = ordered.get("selectedVariantIndex")
        self.selectedVariantName = ordered.get("selectedVariantName", "")
        self.variantSku = ordered.get("variantSku", "")
        self.selectedOptions = ordered.get("selectedOptions") or {}


async def create_customer_order(payload, current_user: dict) -> dict:
    return await create_customer_transaction(payload, current_user)


async def list_customer_orders(current_user: dict, page: int = 1, limit: int = 20) -> dict:
    return await list_customer_transactions(current_user, page, limit)


async def get_customer_order(order_id: str, current_user: dict) -> dict:
    return await get_customer_transaction(order_id, current_user)
