"""Authenticated read-only storefront snapshots. No publication or action bypass."""
from fastapi import APIRouter, Depends, HTTPException

from app.core.public_views import public_business_view
from app.core.responses import success_response
from app.core.security import get_current_business_user
from app.db.mongodb import get_database
from app.services.public_website_service import (
    StorefrontGroup,
    get_storefront_catalog_counts,
    get_storefront_item,
    list_storefront_items,
)

router = APIRouter(prefix="/storefront-preview/businesses/{slug}", tags=["storefront-preview"])


def preview_item_view(item: dict) -> dict:
    fields = {"id", "name", "description", "itemType", "price", "compareAtPrice", "currency", "unit", "sku", "images", "stock", "variants", "serviceDetails", "isSellable", "isBookable", "isStockTracked", "tags", "customFieldDetails"}
    view = {key: value for key, value in item.items() if key in fields}
    view["variants"] = [{key: value for key, value in variant.items() if key in {"name", "sku", "price", "compareAtPrice", "optionValues", "isActive", "isDefault", "stockStatus"}} for variant in item.get("variants", [])]
    return view


async def get_preview_tenant(slug: str, user: dict = Depends(get_current_business_user)) -> dict:
    query = {"slug": slug, "status": {"$ne": "deleted"}}
    if user.get("globalRole") != "platform_admin":
        query["ownerUserId"] = user["_id"]
    tenant = await get_database().tenants.find_one(query)
    if not tenant:
        # Do not distinguish nonexistent businesses from someone else's private data.
        raise HTTPException(status_code=404, detail="Storefront preview unavailable or access denied.")
    return tenant


@router.get("")
async def business(tenant: dict = Depends(get_preview_tenant)):
    view = public_business_view(tenant)
    view["previewMode"] = True
    view["catalogCounts"] = await get_storefront_catalog_counts(tenant["_id"])
    # Do not call public payment/chat services: some initialize settings or sessions.
    # A preview never needs payment credentials, customer data, or live action links.
    return success_response("Read-only storefront preview.", view)


@router.get("/items")
async def items(
    search: str = "", itemType: str | None = None, page: int = 1, limit: int = 20,
    group: StorefrontGroup | None = None, tenant: dict = Depends(get_preview_tenant),
):
    data = await list_storefront_items(tenant, search, itemType, page, limit, group=group)
    return success_response("Preview catalog fetched.", [preview_item_view(item) for item in data["items"]], data["pagination"])


@router.get("/items/{itemId}")
async def item(itemId: str, tenant: dict = Depends(get_preview_tenant)):
    return success_response("Preview item fetched.", preview_item_view(await get_storefront_item(tenant, itemId)))
