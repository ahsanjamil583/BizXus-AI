from datetime import datetime, timezone

from bson import ObjectId
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.feature_access import is_business_module, provision_business_modules
from app.db.mongodb import get_database

async def ensure_tenant_module_enabled(tenant_id: ObjectId, module_code: str) -> None:
    db = get_database()
    module = await db.modules.find_one({"code": module_code, "isActive": True})
    if not module or not is_business_module(module):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Module not found.")

    tenant = await db.tenants.find_one({"_id": tenant_id})
    if not tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")

    selector = {"tenantId": tenant_id, "moduleCode": module_code}
    row = await db.tenant_modules.find_one(selector)
    if row is None:
        await provision_business_modules(tenant)
        row = await db.tenant_modules.find_one(selector)
    visited = set()
    visiting = set()

    async def check(definition, selected):
        code = definition["code"]
        if code in visited:
            return
        if code in visiting:
            raise HTTPException(403, "Module dependencies are invalid.")
        visiting.add(code)
        if not selected or selected.get("status") != "enabled":
            raise HTTPException(403, "Module is disabled for this tenant.")
        for dependency in definition.get("dependencies", []):
            dependency_module = await db.modules.find_one({"code": dependency, "isActive": True})
            if not dependency_module or not is_business_module(dependency_module):
                raise HTTPException(403, "A required module is unavailable.")
            dependency_filter = {"tenantId": tenant_id, "moduleCode": dependency}
            dependency_row = await db.tenant_modules.find_one(dependency_filter)
            if dependency_row is None:
                await provision_business_modules(tenant)
                dependency_row = await db.tenant_modules.find_one(dependency_filter)
            await check(dependency_module, dependency_row)
        visiting.remove(code)
        visited.add(code)

    await check(module, row)


async def is_tenant_module_enabled(tenant_id: ObjectId, module_code: str) -> bool:
    try:
        await ensure_tenant_module_enabled(tenant_id, module_code)
    except HTTPException as exc:
        if exc.status_code not in {403, 404}:
            raise
        return False
    return True


async def ensure_tenant_ai_budget(tenant_id: ObjectId) -> None:
    """Cap billed AI replies per tenant per day.

    This platform-wide safeguard protects anonymous chat and provider usage.
    """
    if settings.ai_daily_message_cap <= 0:
        return

    db = get_database()
    day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    used_today = await db.messages.count_documents(
        {"tenantId": tenant_id, "sender": "customer", "createdAt": {"$gte": day_start}}
    )
    if used_today >= settings.ai_daily_message_cap:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "This business has reached its daily AI assistant limit. "
                "Please try again tomorrow or contact the business directly."
            ),
        )
