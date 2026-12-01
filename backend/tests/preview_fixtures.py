"""Synthetic preview-only records. Call only with a disposable test database."""
from datetime import UTC, datetime

import bcrypt
from bson import ObjectId

from app.db.seeders.seed_modules import DEFAULT_MODULES

PASSWORD = "7!kRxZ9pL2wQv5sNd8"


async def seed_preview_records(db):
    assert db.name.startswith("bizxus_preview_test_") and db.name != "bizxus_ai"
    now = datetime.now(UTC)
    tenant_id, other_tenant_id, category_id = ObjectId(), ObjectId(), ObjectId()
    users = {}
    password_hash = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    for name, kind, role in (
        ("owner", "business_owner", "user"), ("other", "business_owner", "user"),
        ("admin", "business_owner", "platform_admin"), ("customer", "customer", "user"),
        ("cashier", "cashier", "user"),
    ):
        user = {
            "_id": ObjectId(), "fullName": f"Test {name.title()}",
            "email": f"preview-{name}@example.com", "passwordHash": password_hash,
            "phone": f"+92300{len(users) + 1:07d}", "accountType": kind,
            "globalRole": role, "status": "active", "isEmailVerified": True,
            "isPhoneVerified": True, "createdAt": now, "updatedAt": now,
        }
        if kind == "cashier":
            user["tenantId"] = tenant_id
        users[name] = user
    await db.users.insert_many(list(users.values()))
    await db.business_categories.update_one({"_id": category_id}, {"$set": {"name": "Preview Category", "slug": "preview-category", "isActive": True}}, upsert=True)
    module_codes = ["items", "website_builder", "customer_portal", "ai_chat", "payments"]
    for module in DEFAULT_MODULES:
        if module["code"] in module_codes:
            await db.modules.update_one(
                {"code": module["code"]}, {"$setOnInsert": {**module, "isActive": True}}, upsert=True,
            )
    tenants = []
    for identity, slug, name, owner in (
        (tenant_id, "preview-shop", "Preview Workshop", users["owner"]),
        (other_tenant_id, "other-shop", "Other Workshop", users["other"]),
    ):
        tenant = {
            "_id": identity, "slug": slug, "name": name, "ownerUserId": owner["_id"],
            "businessCategoryId": category_id, "description": "A saved storefront description for isolated preview verification.",
            "contact": {"email": owner["email"], "phone": owner["phone"]},
            "address": {"line1": "Test Street", "city": "Lahore", "province": "Punjab", "country": "Pakistan"},
            "status": "draft", "websiteStatus": "pending_review" if slug == "preview-shop" else "not_generated",
            "websiteApprovalStatus": "pending" if slug == "preview-shop" else "not_requested",
            "settings": {"publicVisibility": True, "currency": "PKR", "timezone": "Asia/Karachi", "languageMode": "english", "planCode": "starter", "privateKey": "must-not-leak"},
            "websiteSettings": {"templateCode": "catalog", "visualPreset": "market", "primaryColor": "#2563EB", "hero": {"headline": "Saved storefront headline"}},
            "enabledModuleCodes": module_codes, "ownerNotes": "must-not-leak", "apiSecret": "must-not-leak",
            "createdAt": now, "updatedAt": now,
        }
        tenants.append(tenant)
        await db.tenant_modules.insert_many([{"tenantId": identity, "moduleCode": code, "status": "enabled", "config": {}, "enabledAt": now} for code in module_codes])
    await db.tenants.insert_many(tenants)
    items = []
    for name, tenant, kind, active in (
        ("Preview Widget", tenant_id, "product", True),
        ("Preview Consultation", tenant_id, "service", True),
        ("Archived Widget", tenant_id, "product", False),
        ("Other Widget", other_tenant_id, "product", True),
    ):
        item = {
            "_id": ObjectId(), "tenantId": tenant, "name": name, "description": "Saved catalog details.",
            "itemType": kind, "status": "active" if active else "archived", "price": 125, "costPrice": 10,
            "currency": "PKR", "unit": "piece", "isSellable": kind == "product", "isBookable": kind == "service",
            "isStockTracked": kind == "product", "stock": {"quantity": 10, "reservedQuantity": 2, "lowStockThreshold": 2},
            "images": [], "tags": ["preview"], "supplierNotes": "must-not-leak", "apiSecret": "must-not-leak",
            "variants": [], "serviceDetails": {"durationMinutes": 30, "bufferMinutes": 5, "deliveryMode": "onsite"},
            "createdAt": now, "updatedAt": now,
        }
        items.append(item)
    await db.items.insert_many(items)
    return {"users": users, "tenant": tenants[0], "otherTenant": tenants[1], "items": items}
