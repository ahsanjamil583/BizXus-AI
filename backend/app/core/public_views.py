"""Explicit response contracts for public businesses and customer orders."""
from app.core.item_views import customer_stock_snapshot
from app.core.object_ids import serialize_document


def public_business_view(tenant: dict | None) -> dict:
    fields = {"_id", "id", "name", "slug", "description", "businessCategoryId", "logo", "coverImage", "contact", "address", "status", "websiteStatus", "websiteSettings", "enabledModuleCodes"}
    data = serialize_document({k: v for k, v in (tenant or {}).items() if k in fields})
    data["settings"] = {k: v for k, v in ((tenant or {}).get("settings") or {}).items() if k in {"currency", "languageMode", "timezone", "publicVisibility"}}
    data["businessDetails"] = {key: value for key, value in ((tenant or {}).get("businessDetails") or {}).items()
                               if key in {"openingHours", "latitude", "longitude", "website", "facebook", "instagram", "fulfillmentTypes"}}
    from app.services.category_config_service import tenant_fulfillment_rules
    rules = tenant_fulfillment_rules(tenant or {})
    data["fulfillmentRules"] = {key: rules[key] for key in ("allowedTypes", "defaultType") if key in rules}
    return data


def customer_order_view(order: dict) -> dict:
    fields = {"_id", "id", "tenantId", "transactionNumber", "transactionType", "source", "status", "items", "pricing", "paymentStatus", "paymentSummary", "paymentInstructions", "paymentPreference", "customerSnapshot", "fulfillment", "notes", "createdAt", "updatedAt", "inventoryStatus", "chatCheckout"}
    data = serialize_document({k: v for k, v in order.items() if k in fields})
    data["statusHistory"] = [{k: v for k, v in row.items() if k in {"field", "from", "to", "status", "fromStatus", "toStatus", "createdAt", "changedAt"}} for row in serialize_document(order).get("statusHistory", [])]
    for line in data.get("items", []):
        line.pop("costPrice", None)
        if "stockSnapshot" in line:
            line["stockSnapshot"] = customer_stock_snapshot(line["stockSnapshot"])
    return data
