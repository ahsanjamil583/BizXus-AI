from fastapi import HTTPException, status

from app.core.module_guard import is_tenant_module_enabled
from app.core.object_ids import parse_object_id
from app.db.mongodb import get_database

MARKETPLACE_TENANT_QUERY = {
    "status": "active",
    "websiteStatus": "published",
    "settings.publicVisibility": True,
    "enabledModuleCodes": "customer_portal",
}

MARKETPLACE_ITEM_QUERY = {"status": "active", "$or": [{"isSellable": True}, {"isBookable": True}]}


async def get_customer_profile_and_user(current_user: dict) -> tuple[dict, str]:
    db = get_database()
    user_id = str(current_user["_id"])
    profile = await db.customer_profiles.find_one({"userId": user_id})
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer profile not found.")
    return profile, user_id


async def get_marketplace_tenant_or_404(slug: str) -> dict:
    db = get_database()
    tenant = await db.tenants.find_one(
        {**MARKETPLACE_TENANT_QUERY, "slug": slug}
    )
    if not tenant or not await is_tenant_module_enabled(tenant["_id"], "customer_portal"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marketplace business not found.")
    return tenant


async def get_marketplace_item_or_404(tenant_id, item_id: str) -> dict:
    item = await get_database().items.find_one(
        {**MARKETPLACE_ITEM_QUERY, "tenantId": tenant_id, "_id": parse_object_id(item_id, "itemId")}
    )
    if not item:
        raise HTTPException(status_code=404, detail="Marketplace item not found.")
    return item
