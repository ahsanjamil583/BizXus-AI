from datetime import datetime, timezone

from fastapi import HTTPException, status

from app.core.feature_access import active_business_modules, default_enabled, module_view, provision_business_modules
from app.core.object_ids import parse_object_id, serialize_document
from app.core.permissions import get_owned_tenant_or_403
from app.db.mongodb import get_database
from app.services.tenant_service import audit_log

async def list_modules() -> list[dict]:
    return [serialize_document(module_view(module)) for module in await active_business_modules()]


async def _get_active_module_map() -> dict[str, dict]:
    return {module["code"]: module for module in await active_business_modules()}


def _resolve_dependency_chain(module_code: str, module_map: dict[str, dict]) -> list[str]:
    resolved = []
    visiting = set()

    def visit(code):
        if code in resolved:
            return
        if code in visiting:
            raise HTTPException(409, "Module dependencies contain a cycle.")
        module = module_map.get(code)
        if not module:
            raise HTTPException(404, f"Required module '{code}' is unavailable.")
        visiting.add(code)
        for dependency in module.get("dependencies", []):
            visit(dependency)
        visiting.remove(code)
        resolved.append(code)

    visit(module_code)
    return resolved[:-1]


async def create_module(payload) -> dict:
    db = get_database()
    now = datetime.now(timezone.utc)
    if await db.modules.find_one({"code": payload.code}):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Module code already exists.")
    module = payload.model_dump()
    module["createdAt"] = now
    module["updatedAt"] = now
    module["_id"] = (await db.modules.insert_one(module)).inserted_id
    return serialize_document(module)


async def list_tenant_modules(tenant_id: str, user: dict) -> dict:
    db = get_database()
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    tenant = await get_owned_tenant_or_403(tenant_oid, user)
    modules = await active_business_modules()
    tenant = await provision_business_modules(tenant, modules)
    tenant_rows = {
        row["moduleCode"]: row async for row in db.tenant_modules.find({"tenantId": tenant_oid})
    }
    enabled_codes = set(tenant.get("enabledModuleCodes", []))
    return {
        "tenant": serialize_document(tenant),
        "modules": [
            {
                **serialize_document(module_view(module)),
                "enabledByDefault": default_enabled(module),
                "tenantStatus": "enabled" if module["code"] in enabled_codes else "disabled",
                "tenantPreference": tenant_rows.get(module["code"], {}).get("status", "disabled"),
                "tenantConfig": tenant_rows.get(module["code"], {}).get("config", {}),
                "blockingDependents": [
                    other["code"] for other in modules
                    if module["code"] in other.get("dependencies", []) and other["code"] in enabled_codes
                ],
            }
            for module in modules
        ],
    }


async def enable_tenant_module(tenant_id: str, module_code: str, user: dict) -> dict:
    db = get_database()
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    await get_owned_tenant_or_403(tenant_oid, user)
    module_map = await _get_active_module_map()
    module = module_map.get(module_code)
    if not module:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Module not found.")

    dependency_codes = _resolve_dependency_chain(module_code, module_map)
    codes_to_enable = dependency_codes + [module_code]
    for dependency_code in dependency_codes:
        if not default_enabled(module_map[dependency_code]) and not await db.tenant_modules.find_one(
            {"tenantId": tenant_oid, "moduleCode": dependency_code, "status": "enabled"}, {"_id": 1},
        ):
            raise HTTPException(409, f"Enable {module_map[dependency_code]['name']} explicitly before enabling this feature.")
    now = datetime.now(timezone.utc)
    for code in codes_to_enable:
        await db.tenant_modules.update_one(
            {"tenantId": tenant_oid, "moduleCode": code},
            {
                "$set": {"status": "enabled", "updatedAt": now},
                "$setOnInsert": {
                    "config": {},
                    "enabledBy": user["_id"],
                    "enabledAt": now,
                },
            },
            upsert=True,
        )
    await db.tenants.update_one(
        {"_id": tenant_oid},
        {"$addToSet": {"enabledModuleCodes": {"$each": codes_to_enable}}, "$set": {"updatedAt": now}},
    )
    await audit_log(
        "tenant_module_enabled",
        user["_id"],
        tenant_oid,
        {"moduleCode": module_code, "autoEnabledDependencies": dependency_codes},
    )
    return await list_tenant_modules(tenant_id, user)


async def disable_tenant_module(tenant_id: str, module_code: str, user: dict) -> dict:
    db = get_database()
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    tenant = await get_owned_tenant_or_403(tenant_oid, user)
    module_map = await _get_active_module_map()
    module = module_map.get(module_code)
    if not module:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Module not found.")
    tenant = await provision_business_modules(tenant, list(module_map.values()))
    enabled_codes = set(tenant.get("enabledModuleCodes", []))
    blocking_dependents = [
        candidate["name"]
        for candidate in module_map.values()
        if module_code in candidate.get("dependencies", []) and candidate["code"] in enabled_codes
    ]
    if blocking_dependents:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Disable dependent modules first: {', '.join(blocking_dependents)}.",
        )
    now = datetime.now(timezone.utc)
    await db.tenant_modules.update_one(
        {"tenantId": tenant_oid, "moduleCode": module_code},
        {"$set": {"status": "disabled", "updatedAt": now}},
        upsert=False,
    )
    await db.tenants.update_one(
        {"_id": tenant_oid},
        {"$pull": {"enabledModuleCodes": module_code}, "$set": {"updatedAt": now}},
    )
    await audit_log("tenant_module_disabled", user["_id"], tenant_oid, {"moduleCode": module_code})
    return await list_tenant_modules(tenant_id, user)


async def update_tenant_module_config(tenant_id: str, module_code: str, payload, user: dict) -> dict:
    db = get_database()
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    await get_owned_tenant_or_403(tenant_oid, user)
    if module_code not in await _get_active_module_map():
        raise HTTPException(404, "Module not found.")
    result = await db.tenant_modules.update_one(
        {"tenantId": tenant_oid, "moduleCode": module_code, "status": "enabled"},
        {"$set": {"config": payload.config, "updatedAt": datetime.now(timezone.utc)}},
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Enabled tenant module not found.")
    return await list_tenant_modules(tenant_id, user)
