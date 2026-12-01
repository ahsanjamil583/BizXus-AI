from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.module_guard import ensure_tenant_module_enabled
from app.core.object_ids import parse_object_id, serialize_document
from app.core.permissions import get_owned_tenant_or_403
from app.db.mongodb import get_database
from app.services.category_config_service import build_category_analytics_insights
from app.services.localization_service import get_language_mode, localize_business_summary
from app.services.smart_order_service import get_line_availability
from app.services.transaction_workflow_service import ORDER_TRANSACTION_TYPES


async def get_analytics_summary(tenant_id: str, user: dict) -> dict:
    db = get_database()
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    tenant = await get_owned_tenant_or_403(tenant_oid, user)
    await ensure_tenant_module_enabled(tenant_oid, "analytics")

    now = datetime.now(timezone.utc)
    settings = tenant.get("settings") or {}
    try:
        zone = ZoneInfo(settings.get("timezone") or "Asia/Karachi")
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        zone = ZoneInfo("Asia/Karachi")
    today_start = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow_start = today_start + timedelta(days=1)
    trend_start = today_start - timedelta(days=6)
    currency = (settings.get("currency") or "PKR").upper()
    order_currency = {"$toUpper": {"$ifNull": [
        "$pricing.currency", "$currency", {"$arrayElemAt": ["$items.currency", 0]}, currency,
    ]}}
    active_order = {"tenantId": tenant_oid, "transactionType": {"$in": list(ORDER_TRANSACTION_TYPES)},
                    "status": {"$nin": ["cancelled", "rejected"]}}
    revenue_filter = {**active_order, "$expr": {"$eq": [order_currency, currency]}}

    total_customers = await db.customers.count_documents({"tenantId": tenant_oid})
    total_items = await db.items.count_documents({"tenantId": tenant_oid, "status": {"$ne": "archived"}})
    total_transactions = await db.transactions.count_documents({"tenantId": tenant_oid})
    total_orders = await db.transactions.count_documents({"tenantId": tenant_oid, "transactionType": "order"})
    total_quotes = await db.transactions.count_documents({"tenantId": tenant_oid, "transactionType": "quote_request"})
    total_bookings = await db.transactions.count_documents({"tenantId": tenant_oid, "transactionType": "booking_request"})
    total_inquiries = await db.transactions.count_documents({"tenantId": tenant_oid, "transactionType": "inquiry"})
    today_orders = await db.transactions.count_documents(
        {
            "tenantId": tenant_oid,
            "transactionType": "order",
            "createdAt": {"$gte": today_start, "$lt": tomorrow_start},
        }
    )
    marketplace_order_count = await db.transactions.count_documents(
        {
            "tenantId": tenant_oid,
            "transactionType": "order",
            "source": "customer_portal",
        }
    )

    revenue_rows = await db.transactions.aggregate([
        {"$match": active_order},
        {"$group": {"_id": order_currency, "grossRevenue": {"$sum": "$pricing.total"},
                    "averageOrderValue": {"$avg": "$pricing.total"}, "orders": {"$sum": 1}}},
    ]).to_list(length=None)
    revenue = next((row for row in revenue_rows if row["_id"] == currency), {})
    other_currency_orders = sum(row["orders"] for row in revenue_rows if row["_id"] != currency)

    low_stock_items, low_stock_count = await _load_low_stock(db, tenant_oid)
    recent_transactions = []
    async for order in db.transactions.find({"tenantId": tenant_oid}).sort([("createdAt", -1), ("_id", -1)]).limit(10):
        view = serialize_document(order)
        view["createdAt"] = _utc_iso(order.get("createdAt"))
        view["currency"] = ((order.get("pricing") or {}).get("currency") or order.get("currency")
                            or ((order.get("items") or [{}])[0]).get("currency") or currency).upper()
        recent_transactions.append(view)
    trend_rows = await db.transactions.aggregate(
        [
            {"$match": {"tenantId": tenant_oid, "createdAt": {"$gte": trend_start, "$lt": tomorrow_start}}},
            {
                "$group": {
                    "_id": {
                        "date": {"$dateToString": {"format": "%Y-%m-%d", "date": "$createdAt", "timezone": zone.key}},
                        "transactionType": "$transactionType",
                    },
                    "count": {"$sum": 1},
                    "revenue": {
                        "$sum": {
                            "$cond": [
                                {
                                    "$and": [
                                        {"$eq": ["$transactionType", "order"]},
                                        {"$not": [{"$in": [{"$ifNull": ["$status", ""]}, ["cancelled", "rejected"]]}]},
                                        {"$eq": [order_currency, currency]},
                                    ]
                                },
                                "$pricing.total",
                                0,
                            ]
                        }
                    },
                }
            },
        ]
    ).to_list(length=None)
    trend_map = {(row["_id"]["date"], row["_id"]["transactionType"]): row for row in trend_rows}
    trends = []
    for offset in range(7):
        day = trend_start + timedelta(days=offset)
        date_key = day.strftime("%Y-%m-%d")
        order_row = trend_map.get((date_key, "order"), {})
        quote_row = trend_map.get((date_key, "quote_request"), {})
        booking_row = trend_map.get((date_key, "booking_request"), {})
        inquiry_row = trend_map.get((date_key, "inquiry"), {})
        trends.append(
            {
                "date": date_key,
                "label": day.strftime("%d %b"),
                "orders": int(order_row.get("count", 0) or 0),
                "quotes": int(quote_row.get("count", 0) or 0),
                "bookings": int(booking_row.get("count", 0) or 0),
                "inquiries": int(inquiry_row.get("count", 0) or 0),
                "revenue": round(float(order_row.get("revenue", 0) or 0), 2),
            }
        )

    top_item_rows = await db.transactions.aggregate(
        [
            {"$match": {**revenue_filter, "items.0": {"$exists": True}}},
            {"$unwind": "$items"},
            {"$set": {"itemKey": {"$switch": {
                "branches": [
                    {"case": {"$ne": [{"$ifNull": ["$items.itemId", None]}, None]}, "then": {"catalogId": "$items.itemId"}},
                    {"case": {"$ne": [{"$ifNull": ["$items.sku", ""]}, ""]}, "then": {"sku": {"$toLower": "$items.sku"}}},
                ],
                "default": {"name": {"$toLower": {"$ifNull": ["$items.name", ""]}}},
            }}}},
            {"$match": {"itemKey.name": {"$ne": ""}}},
            {"$sort": {"createdAt": -1, "_id": -1}},
            {"$group": {
                "_id": {"item": "$itemKey", "order": "$_id"},
                "name": {"$first": "$items.name"},
                "quantity": {"$sum": "$items.quantity"},
                "revenue": {"$sum": "$items.subtotal"},
                "lastOrderedAt": {"$first": "$createdAt"},
            }},
            {"$sort": {"lastOrderedAt": -1, "_id.order": -1}},
            {"$group": {
                "_id": "$_id.item", "name": {"$first": "$name"},
                "quantity": {"$sum": "$quantity"}, "revenue": {"$sum": "$revenue"},
                "orders": {"$sum": 1}, "lastOrderedAt": {"$first": "$lastOrderedAt"},
            }},
            {"$sort": {"revenue": -1, "quantity": -1}},
            {"$limit": 8},
        ]
    ).to_list(length=8)
    item_type_map = {}
    if top_item_rows:
        item_ids = [row["_id"]["catalogId"] for row in top_item_rows if "catalogId" in row["_id"]]
        item_type_map = {
            item["_id"]: item
            async for item in db.items.find({"tenantId": tenant_oid, "_id": {"$in": item_ids}}, {"itemType": 1, "name": 1})
        }
    top_items = [
        {
            "itemId": str(row["_id"]["catalogId"]) if "catalogId" in row["_id"] else None,
            "sku": row["_id"].get("sku"),
            "name": row.get("name") or item_type_map.get(row["_id"].get("catalogId"), {}).get("name") or "Unknown item",
            "itemType": item_type_map.get(row["_id"].get("catalogId"), {}).get("itemType", "product"),
            "quantity": float(row.get("quantity", 0) or 0),
            "orders": int(row.get("orders", 0) or 0),
            "revenue": round(float(row.get("revenue", 0) or 0), 2),
            "lastOrderedAt": _utc_iso(row.get("lastOrderedAt")),
        }
        for row in top_item_rows
    ]

    approved_quotes = await db.transactions.count_documents({"tenantId": tenant_oid, "transactionType": "quote_request", "status": "approved"})
    confirmed_bookings = await db.transactions.count_documents({"tenantId": tenant_oid, "transactionType": "booking_request", "status": {"$in": ["confirmed", "completed"]}})
    responded_inquiries = await db.transactions.count_documents({"tenantId": tenant_oid, "transactionType": "inquiry", "status": {"$in": ["responded", "closed"]}})
    conversion = {
        "marketplaceShare": _safe_percentage(marketplace_order_count, total_orders),
        "quoteApprovalRate": _safe_percentage(approved_quotes, total_quotes),
        "bookingConfirmationRate": _safe_percentage(confirmed_bookings, total_bookings),
        "inquiryResponseRate": _safe_percentage(responded_inquiries, total_inquiries),
        "orderMixShare": _safe_percentage(total_orders, total_transactions),
    }
    dashboard_summary = _build_dashboard_summary(
        tenant_name=tenant.get("name", "This business"),
        language_mode=get_language_mode(settings),
        currency=currency,
        summary={
            "totalTransactions": total_transactions,
            "totalOrders": total_orders,
            "totalQuotes": total_quotes,
            "totalBookings": total_bookings,
            "totalInquiries": total_inquiries,
        },
        revenue={
            "grossRevenue": round(float(revenue.get("grossRevenue", 0) or 0), 2),
            "averageOrderValue": round(float(revenue.get("averageOrderValue", 0) or 0), 2),
        },
        conversion=conversion,
        top_items=top_items,
        low_stock_count=low_stock_count,
        trends=trends,
    )
    category_insights = build_category_analytics_insights(tenant, {
        "totalTransactions": total_transactions,
        "totalOrders": total_orders,
        "totalQuotes": total_quotes,
        "totalBookings": total_bookings,
        "totalInquiries": total_inquiries,
        "marketplaceOrderCount": marketplace_order_count,
        "grossRevenue": round(float(revenue.get("grossRevenue", 0) or 0), 2),
    }, conversion, low_stock_items)

    return {
        "summary": {
            "totalCustomers": total_customers,
            "totalItems": total_items,
            "totalTransactions": total_transactions,
            "totalOrders": total_orders,
            "totalQuotes": total_quotes,
            "totalBookings": total_bookings,
            "totalInquiries": total_inquiries,
            "todayOrders": today_orders,
            "marketplaceOrderCount": marketplace_order_count,
        },
        "revenue": {
            "grossRevenue": round(float(revenue.get("grossRevenue", 0) or 0), 2),
            "averageOrderValue": round(float(revenue.get("averageOrderValue", 0) or 0), 2),
        },
        "currency": currency,
        "timezone": zone.key,
        "otherCurrencyOrders": other_currency_orders,
        "trends": trends,
        "topItems": top_items,
        "conversion": conversion,
        "dashboardSummary": dashboard_summary,
        "categoryGuidance": {
            "categoryName": ((tenant.get("settings") or {}).get("categoryHints") or {}).get("categoryName", ""),
            "focusMetrics": (((tenant.get("settings") or {}).get("categoryHints") or {}).get("analytics") or {}).get("focusMetrics", []),
            "suggestions": (((tenant.get("settings") or {}).get("categoryHints") or {}).get("analytics") or {}).get("suggestions", []),
            "insights": category_insights,
        },
        "lowStockItems": low_stock_items,
        "lowStockCount": low_stock_count,
        "recentTransactions": recent_transactions,
        "generatedAt": now.isoformat(),
    }


def _utc_iso(value):
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()
    return value


async def _load_low_stock(db, tenant_id):
    alerts = []
    async for item in db.items.find(
        {"tenantId": tenant_id, "status": "active", "isStockTracked": True},
        {"name": 1, "stock": 1, "variants": 1, "isStockTracked": 1, "itemType": 1, "isBookable": 1},
    ):
        variants = [variant for variant in item.get("variants") or [] if variant.get("isActive", True)]
        candidates = []
        for variant in variants or [None]:
            stock = variant or item.get("stock") or {}
            available = get_line_availability(item, 1, variant)["availableQuantity"]
            threshold = float(stock.get("lowStockThreshold") or 0)
            if available is not None and available <= threshold:
                candidates.append((available, threshold, variant))
        if candidates:
            available, threshold, variant = min(candidates, key=lambda entry: (entry[0], -entry[1]))
            view = serialize_document(item)
            view["stock"] = {
                **(view.get("stock") or {}),
                "quantity": (variant.get("stockQuantity") if variant else (item.get("stock") or {}).get("quantity")) or 0,
                "availableQuantity": available,
                "lowStockThreshold": threshold,
            }
            view["variantName"] = (variant or {}).get("name")
            alerts.append(view)
    alerts.sort(key=lambda row: (row["stock"]["availableQuantity"], row.get("name") or "", row["id"]))
    return alerts[:5], len(alerts)


def _safe_percentage(numerator: int, denominator: int) -> float:
    if not denominator:
        return 0.0
    return round((numerator / denominator) * 100, 1)


def _build_dashboard_summary(tenant_name: str, language_mode: str, summary: dict, revenue: dict, conversion: dict, top_items: list[dict], low_stock_count: int, trends: list[dict], currency: str) -> str:
    total_transactions = summary.get("totalTransactions", 0)
    total_orders = summary.get("totalOrders", 0)
    gross_revenue = revenue.get("grossRevenue", 0)
    avg_order_value = revenue.get("averageOrderValue", 0)
    top_item = top_items[0]["name"] if top_items else "no clear top item yet"
    if language_mode == "roman_urdu":
        low_stock_note = f"{low_stock_count} low-stock item(s) ko tawajjo chahiye." if low_stock_count else "Filhal low-stock pressure nahi hai."
    elif language_mode == "mixed":
        low_stock_note = f"{low_stock_count} low-stock item(s) ko attention chahiye." if low_stock_count else "Filhal low-stock pressure nahi hai."
    else:
        low_stock_note = f"{low_stock_count} low-stock item(s) need attention." if low_stock_count else "No low-stock pressure right now."
    last_two = trends[-2:] if len(trends) >= 2 else trends
    revenue_delta = 0
    if len(last_two) == 2:
        revenue_delta = round(last_two[-1]["revenue"] - last_two[0]["revenue"], 2)
    if language_mode == "roman_urdu":
        momentum_note = (
            f"Recent days ke muqable mein revenue {currency} {revenue_delta} up hai."
            if revenue_delta > 0
            else f"Recent days ke muqable mein revenue {currency} {abs(revenue_delta)} down hai."
            if revenue_delta < 0
            else "Recent days mein revenue stable raha hai."
        )
    elif language_mode == "mixed":
        momentum_note = (
            f"Recent days ke muqable mein revenue {currency} {revenue_delta} up hai."
            if revenue_delta > 0
            else f"Recent days ke muqable mein revenue {currency} {abs(revenue_delta)} down hai."
            if revenue_delta < 0
            else "Recent days mein revenue stable hai."
        )
    else:
        momentum_note = (
            f"Revenue gained {currency} {revenue_delta} versus the earlier recent day."
            if revenue_delta > 0
            else f"Revenue is down {currency} {abs(revenue_delta)} versus the earlier recent day."
            if revenue_delta < 0
            else "Revenue is stable across the latest visible days."
        )
    return localize_business_summary(
        tenant_name=tenant_name,
        language_mode=language_mode,
        total_transactions=total_transactions,
        total_orders=total_orders,
        gross_revenue=gross_revenue,
        avg_order_value=avg_order_value,
        top_item=top_item,
        marketplace_share=conversion.get("marketplaceShare", 0),
        quote_approval_rate=conversion.get("quoteApprovalRate", 0),
        momentum_note=momentum_note,
        low_stock_note=low_stock_note,
        currency=currency,
    )
