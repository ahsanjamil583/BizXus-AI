"""Provision business feature defaults without replacing stored preferences."""
from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from app.db.mongodb import get_database

EXPLICIT_ENABLE_MODULES = {"whatsapp_agent", "ai_calling"}


def is_business_module(module: dict) -> bool:
    return module.get("category") != "admin" and module.get("code") != "admin"


def default_enabled(module: dict) -> bool:
    return module["code"] not in EXPLICIT_ENABLE_MODULES


async def active_business_modules() -> list[dict]:
    db = get_database()
    modules = db.modules.find({"isActive": True}).sort([("category", 1), ("name", 1)])
    return [module async for module in modules if is_business_module(module)]


async def provision_business_modules(tenant: dict, modules: list[dict] | None = None) -> dict:
    """Backfill missing module rows. Existing statuses and configuration always win."""
    db = get_database()
    tenant_id = tenant["_id"]
    modules = await active_business_modules() if modules is None else modules
    module_map = {module["code"]: module for module in modules}
    rows = {row["moduleCode"]: row async for row in db.tenant_modules.find({"tenantId": tenant_id})}
    now = datetime.now(timezone.utc)

    def enabled(code: str, seen: set[str]) -> bool:
        if code in rows:
            return rows[code].get("status") == "enabled"
        module = module_map.get(code)
        return bool(module and code not in seen and default_enabled(module) and all(
            enabled(dependency, seen | {code}) for dependency in module.get("dependencies", [])
        ))

    for code in module_map.keys() - rows.keys():
        status = "enabled" if enabled(code, set()) else "disabled"
        try:
            await db.tenant_modules.update_one(
                {"tenantId": tenant_id, "moduleCode": code},
                {"$setOnInsert": {"status": status, "config": {}, "updatedAt": now,
                                  **({"enabledAt": now, "enabledBy": tenant.get("ownerUserId")} if status == "enabled" else {})}},
                upsert=True,
            )
        except DuplicateKeyError:
            # Another process provisioned or explicitly changed this row.
            continue

    # The mirror is used by public storefront and discovery queries. Read the actual
    # rows back and avoid clobbering a tenant update from a simultaneous toggle.
    latest = await db.tenants.find_one({"_id": tenant_id}) or tenant
    rows = {row["moduleCode"]: row async for row in db.tenant_modules.find({"tenantId": tenant_id})}

    def effective(code: str, seen: set[str]) -> bool:
        module = module_map.get(code)
        return bool(module and code not in seen and rows.get(code, {}).get("status") == "enabled"
                    and all(effective(dep, seen | {code}) for dep in module.get("dependencies", [])))

    selected = {code for code in module_map if effective(code, set())}
    current = latest.get("enabledModuleCodes") or []
    if set(current) != selected:
        expected = latest["enabledModuleCodes"] if "enabledModuleCodes" in latest else {"$exists": False}
        await db.tenants.update_one(
            {"_id": tenant_id, "enabledModuleCodes": expected},
            {"$set": {"enabledModuleCodes": sorted(selected)}},
        )
        return await db.tenants.find_one({"_id": tenant_id}) or latest
    return latest


def module_view(module: dict) -> dict:
    return {key: value for key, value in module.items() if key not in {"availability", "usageLimits"}}
