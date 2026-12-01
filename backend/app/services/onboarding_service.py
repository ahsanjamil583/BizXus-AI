from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from fastapi import HTTPException, status

from app.core.object_ids import parse_object_id, serialize_document
from app.core.permissions import get_owned_tenant_or_403
from app.db.mongodb import get_database
from app.services.module_service import list_tenant_modules
from app.services.tenant_service import build_business_formation_criteria, publish_tenant

def _check(code: str, title: str, completed: bool, description: str, actionLabel: str = "", route: str = "", required: bool = True, meta: dict | None = None) -> dict:
    return {
        "code": code,
        "title": title,
        "description": description,
        "completed": bool(completed),
        "required": bool(required),
        "status": "complete" if completed else ("missing" if required else "optional"),
        "actionLabel": actionLabel,
        "route": route,
        "meta": meta or {},
    }


async def _load_launch_context(tenant_id: str, user: dict) -> tuple[ObjectId, dict, dict, dict]:
    db = get_database()
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    tenant = await get_owned_tenant_or_403(tenant_oid, user)
    category = None
    if tenant.get("businessCategoryId"):
        category = await db.business_categories.find_one({"_id": tenant.get("businessCategoryId")})
    module_state = await list_tenant_modules(tenant_id, user)
    tenant = await get_owned_tenant_or_403(tenant_oid, user)
    enabled = set((module_state.get("tenant") or {}).get("enabledModuleCodes", []))
    counts = {
        "activeItems": await db.items.count_documents({"tenantId": tenant_oid, "status": "active"}),
        "sellableItems": await db.items.count_documents({"tenantId": tenant_oid, "status": "active", "$or": [{"isSellable": True}, {"isBookable": True}]}),
        "knowledgeDocuments": await db.knowledge_documents.count_documents({"tenantId": tenant_oid, "isActive": True}),
        "customers": await db.customers.count_documents({"tenantId": tenant_oid}),
        "transactions": await db.transactions.count_documents({"tenantId": tenant_oid}),
        "whatsappConnected": await db.whatsapp_integrations.count_documents({"tenantId": tenant_oid, "isConnected": True}),
        "paymentSettings": await db.payment_settings.count_documents({"tenantId": tenant_oid}),
        "reportSettings": await db.report_delivery_settings.count_documents({"tenantId": tenant_oid, "enabled": True}),
    }
    payment_settings = await db.payment_settings.find_one({"tenantId": tenant_oid}) or {}
    counts["localPaymentsEnabled"] = any(
        bool(payment_settings.get(key)) for key in ["codEnabled", "manualEnabled", "jazzCashEnabled", "easyPaisaEnabled"]
    )
    return tenant_oid, tenant, category or {}, {"modules": module_state, "enabled": enabled, "counts": counts}


def build_launch_checks(tenant: dict, category: dict, enabled_modules: set[str], counts: dict, formation: dict,
                        available_modules: list[dict] = ()) -> list[dict]:
    contact = tenant.get("contact") or {}
    profile_meta = {
        "hasName": bool(str(tenant.get("name") or "").strip()),
        "hasCategory": bool(tenant.get("businessCategoryId")),
        "hasDescription": bool(str(tenant.get("description") or "").strip()),
        "hasContact": bool(str(contact.get("phone") or contact.get("email") or "").strip()),
    }
    available_codes = {module["code"] for module in available_modules}
    suggested_modules = [code for code in category.get("suggestedModules", []) if code in available_codes]
    missing_suggested = [code for code in suggested_modules if code not in enabled_modules]
    criteria = {check["key"]: check for check in formation["checks"]}
    profile_ready = all(criteria[key]["passed"] for key in ("business_name", "business_category", "business_description", "contact", "location"))
    website_ready = all(criteria[key]["passed"] for key in ("website_template", "website_builder"))
    catalog = criteria["public_item"]
    ai_ready = "ai_chat" in enabled_modules and counts.get("knowledgeDocuments", 0) > 0
    ordering_ready = (
        "customer_portal" in enabled_modules
        and "payments" in enabled_modules
        and counts.get("sellableItems", 0) > 0
        and counts.get("paymentSettings", 0) > 0
        and counts.get("localPaymentsEnabled")
    )

    return [
        _check(
            "business_profile",
            "Business profile is complete",
            profile_ready,
            "Add business name, category, phone/email, location, and description so customers and AI understand this business.",
            "Complete profile",
            "/dashboard/business",
            True,
            profile_meta,
        ),
        _check(
            "launch_modules",
            "Recommended launch modules are enabled",
            len(missing_suggested) == 0,
            "Enable the modules suggested for this business category, if useful to your business.",
            "Enable modules",
            "/dashboard/modules",
            False,
            {"suggestedModules": suggested_modules, "missingModules": missing_suggested},
        ),
        _check(
            "catalog_ready",
            "Catalog or service list is ready",
            catalog["passed"],
            catalog["requirement"] if catalog.get("required", True) else catalog["message"],
            "Open catalog",
            "/dashboard/items",
            catalog.get("required", True),
            {"activeItems": counts.get("activeItems", 0), "sellableItems": counts.get("sellableItems", 0)},
        ),
        _check(
            "website_ready",
            "Website builder is ready",
            website_ready,
            "Website settings and template are generated. This must be ready before publishing the public business site.",
            "Open website builder",
            "/dashboard/public-website",
            True,
            {"websiteStatus": tenant.get("websiteStatus", "not_generated"), "templateCode": (tenant.get("websiteSettings") or {}).get("templateCode", "")},
        ),
        _check(
            "ai_rag_ready",
            "AI + RAG has business knowledge",
            ai_ready,
            "Enable AI Chat and add at least one knowledge document so customer, public, and WhatsApp agents reply with grounded business information.",
            "Add knowledge",
            "/dashboard/knowledge-base",
            False,
            {"knowledgeDocuments": counts.get("knowledgeDocuments", 0), "aiEnabled": "ai_chat" in enabled_modules},
        ),
        _check(
            "ordering_ready",
            "Customer ordering flow is ready",
            ordering_ready,
            "Customer portal, sellable items, and payments should be ready before customers place orders through chat or checkout.",
            "Review payments",
            "/dashboard/payments",
            False,
            {
                "customerPortalEnabled": "customer_portal" in enabled_modules,
                "paymentsEnabled": "payments" in enabled_modules,
                "paymentSettings": counts.get("paymentSettings", 0),
                "localPaymentsEnabled": counts.get("localPaymentsEnabled", False),
            },
        ),
        _check(
            "whatsapp_ready",
            "WhatsApp agent is connected",
            "whatsapp_agent" in enabled_modules and counts.get("whatsappConnected", 0) > 0,
            "Connect the owner's WhatsApp number so BizXus AI can handle the customer queries that were previously handled manually.",
            "Connect WhatsApp",
            "/dashboard/whatsapp-agent",
            False,
            {"whatsappEnabled": "whatsapp_agent" in enabled_modules, "connectedIntegrations": counts.get("whatsappConnected", 0)},
        ),
        _check(
            "daily_reports_ready",
            "Daily owner reports are scheduled",
            "reports" in enabled_modules and counts.get("reportSettings", 0) > 0,
            "Configure daily WhatsApp/SMS report delivery for owner summaries, low stock, top items, and order updates.",
            "Configure reports",
            "/dashboard/reports",
            False,
            {"reportsEnabled": "reports" in enabled_modules, "reportSettings": counts.get("reportSettings", 0)},
        ),
    ]


def summarize_launch_status(
    checks: list[dict], tenant: dict, *, ready_for_review: bool | None = None,
) -> dict:
    required = [check for check in checks if check.get("required")]
    completed_required = [check for check in required if check.get("completed")]
    optional = [check for check in checks if not check.get("required")]
    completed_optional = [check for check in optional if check.get("completed")]
    required_percent = round((len(completed_required) / max(len(required), 1)) * 100)
    overall_percent = round(((len(completed_required) + len(completed_optional)) / max(len(checks), 1)) * 100)
    can_publish = len(completed_required) == len(required) if ready_for_review is None else ready_for_review
    return {
        "requiredPercent": required_percent,
        "overallPercent": overall_percent,
        "requiredComplete": len(completed_required),
        "requiredTotal": len(required),
        "optionalComplete": len(completed_optional),
        "optionalTotal": len(optional),
        "canPublish": can_publish,
        "websiteStatus": tenant.get("websiteStatus", "not_generated"),
        "tenantStatus": tenant.get("status", "draft"),
        "status": "published" if tenant.get("websiteStatus") == "published" else ("ready_to_publish" if can_publish else "needs_setup"),
    }


async def get_launch_status(tenant_id: str, user: dict) -> dict:
    _, tenant, category, context = await _load_launch_context(tenant_id, user)
    formation = await build_business_formation_criteria(tenant)
    checks = build_launch_checks(tenant, category, context["enabled"], context["counts"], formation, context["modules"]["modules"])
    return {
        "tenant": serialize_document(tenant),
        "category": serialize_document(category) if category else {},
        "checks": checks,
        "summary": summarize_launch_status(checks, tenant, ready_for_review=formation["isComplete"]),
        "counts": context["counts"],
        "modules": context["modules"],
    }


async def finalize_launch(tenant_id: str, payload, user: dict) -> dict:
    status_report = await get_launch_status(tenant_id, user)
    blocking_checks = [check for check in status_report["checks"] if check.get("required") and not check.get("completed")]
    if blocking_checks and not payload.publishWebsite and not payload.allowWarnings:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Complete the required launch checklist before finalizing.",
        )

    published_tenant = status_report["tenant"]
    publish_error = None
    if payload.publishWebsite:
        try:
            published_tenant = await publish_tenant(tenant_id, user)
        except HTTPException as exc:
            publish_error = {"statusCode": exc.status_code, "detail": exc.detail}
            if not payload.allowWarnings:
                raise

    db = get_database()
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    await db.tenants.update_one(
        {"_id": tenant_oid},
        {
            "$set": {
                "settings.onboarding.phase28.finalizedAt": datetime.now(timezone.utc).isoformat(),
                "settings.onboarding.phase28.finalizeStatus": (published_tenant.get("websiteStatus", "pending_review") if not publish_error and payload.publishWebsite else "saved_with_warnings"),
                "updatedAt": datetime.now(timezone.utc),
            }
        },
    )
    next_report = await get_launch_status(tenant_id, user)
    next_report["finalized"] = {
        "publishRequested": payload.publishWebsite,
        "publishError": publish_error,
        "blockingChecks": blocking_checks,
        "tenant": published_tenant,
    }
    return next_report
