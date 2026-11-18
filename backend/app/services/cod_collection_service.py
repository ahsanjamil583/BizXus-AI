"""Cash handovers recorded in the existing payment ledger, never a second ledger."""
import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal

from bson import ObjectId
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.core.module_guard import ensure_tenant_module_enabled
from app.core.object_ids import serialize_document
from app.db.mongodb import get_database
from app.services import payment_service as payments
from app.services.cashier_service import get_cashier_context, normalize_cashier_permissions

WEB_ORDER_SOURCES = ("website", "customer_portal", "website_ai_chat")


async def cashier_collection_context(account):
    cashier, tenant = await get_cashier_context(account)
    if not normalize_cashier_permissions(cashier.get("permissions")).get("canCollectCod"):
        raise HTTPException(403, "Your owner has not enabled COD collections for this cashier.")
    await ensure_tenant_module_enabled(tenant["_id"], "payments")
    return cashier, tenant


def collection_view(order, summary, records):
    """Minimum cashier-facing order data; no phone/address, provider data or notes."""
    stripe = any((r.get("provider") == "stripe" or r.get("method") == "stripe_test")
                 and r.get("status") in {"pending", "pending_verification", "paid", "completed"} for r in records)
    collected = summary["balance"] <= 0 and summary["paid"] > 0
    eligible = (order.get("status") in {"delivered", "completed"} and summary["balance"] > 0
                and not stripe and summary["refunded"] <= 0)
    return {
        "id": str(order["_id"]), "transactionNumber": order.get("transactionNumber", ""),
        "customerName": (order.get("customerSnapshot") or {}).get("name") or "Guest",
        "status": order.get("status"), "paymentStatus": payments._payment_status_from_summary(order, summary),
        "paymentSummary": summary, "currency": (order.get("pricing") or {}).get("currency") or "PKR",
        "cashCollectionStatus": "collected" if collected else "partial" if summary["paid"] > 0 else "pending",
        "canCollectCash": eligible,
        "collectionMessage": "Refund recorded; ask the owner to review this order." if summary["refunded"] > 0 else
            "Stripe payment requires reconciliation." if stripe and not collected else
            "Cash received by the store." if collected else
            "Cash partly received; remaining balance outstanding." if summary["paid"] > 0 else
            "COD collection pending." if eligible else "Awaiting delivery/completion; COD collection pending.",
        "createdAt": order.get("createdAt").isoformat() if order.get("createdAt") else None,
    }


async def list_cod_collections(account, search="", state="pending", page=1, limit=20):
    _, tenant = await cashier_collection_context(account)
    if state not in {"pending", "collected", "all"}:
        raise HTTPException(422, "Choose pending, collected or all collections.")
    page, limit = max(1, page), min(100, max(1, limit))
    query = {"tenantId": tenant["_id"], "source": {"$in": list(WEB_ORDER_SOURCES)},
             "paymentPreference.method": "cod", "transactionType": {"$in": ["order", "booking_request"]},
             "status": {"$ne": "cancelled"}}
    if search.strip():
        query["transactionNumber"] = {"$regex": re.escape(search.strip()[:100]), "$options": "i"}

    def ledger_sum(condition):
        return {"$sum": {"$map": {"input": {"$filter": {"input": "$_ledger", "as": "r", "cond": condition}},
                                  "as": "r", "in": {"$ifNull": ["$$r.amount", 0]}}}}

    pipeline = [{"$match": query}, {"$lookup": {"from": "payment_records", "localField": "_id", "foreignField": "transactionId",
        "pipeline": [{"$match": {"tenantId": tenant["_id"]}}, {"$project": {"amount": 1, "recordType": 1, "status": 1, "method": 1, "provider": 1}}], "as": "_ledger"}},
        {"$set": {"_paid": ledger_sum({"$and": [{"$eq": ["$$r.recordType", "payment"]}, {"$in": ["$$r.status", ["paid", "completed"]]}]}),
                  "_refunded": ledger_sum({"$or": [{"$eq": ["$$r.recordType", "refund"]}, {"$eq": ["$$r.status", "refunded"]}]})}},
        {"$set": {"_balance": {"$round": [{"$max": [0, {"$subtract": [{"$ifNull": ["$pricing.total", 0]}, {"$max": [0, {"$subtract": ["$_paid", "$_refunded"]}]}]}]}, 2]}}}]
    if state == "pending":
        pipeline.append({"$match": {"_balance": {"$gt": 0}}})
    elif state == "collected":
        pipeline.append({"$match": {"_balance": 0, "_paid": {"$gt": 0}}})
    pipeline.append({"$facet": {"count": [{"$count": "total"}], "items": [{"$sort": {"createdAt": -1, "_id": -1}}, {"$skip": (page - 1) * limit}, {"$limit": limit}]}})
    result = (await get_database().transactions.aggregate(pipeline).to_list(length=1))[0]
    total = result["count"][0]["total"] if result["count"] else 0
    items = []
    for row in result["items"]:
        summary = await payments._calculate_payment_summary(tenant["_id"], row, records=row["_ledger"])
        items.append(collection_view(row, summary, row["_ledger"]))
    return {"items": items, "pagination": {"page": page, "limit": limit, "total": total, "totalPages": (total + limit - 1) // limit}}


async def collect_cod_cash(tenant_id, order_id, account, payload=None):
    from app.services.stripe_checkout_service import order_lease
    cashier = None
    if account.get("accountType") == "cashier":
        cashier, tenant = await cashier_collection_context(account)
        tenant_oid = tenant["_id"]
        if payload is None or payload.amount is None:
            raise HTTPException(422, "Enter the amount actually received.")
    elif account.get("accountType") == "business_owner":
        tenant_oid, _ = await payments._ensure_payment_access(tenant_id, account)
    else:
        raise HTTPException(403, "Owner or authorized cashier access required.")
    order = await payments._get_transaction_or_404(tenant_oid, order_id)
    if cashier and order.get("source") not in WEB_ORDER_SOURCES:
        raise HTTPException(404, "Website COD order not found.")
    key = payload.idempotencyKey if payload else f"legacy-cod-full-{order_id}"
    key_hash = hashlib.sha256(f"cod:{tenant_oid}:{key}".encode()).hexdigest()
    record_id = ObjectId(key_hash[:24])
    requested = payload.amount if payload else None
    rider = payload.riderReference if payload else ""
    note = payload.note if payload else ""
    fingerprint = hashlib.sha256(json.dumps({"order": str(order["_id"]), "actor": str(account["_id"]),
        "amount": str(requested.quantize(Decimal("0.01"))) if requested is not None else None,
        "rider": rider, "note": note}, sort_keys=True).encode()).hexdigest()
    db = get_database()
    async with order_lease(order["_id"]) as order:
        if order.get("tenantId") != tenant_oid or (cashier and order.get("source") not in WEB_ORDER_SOURCES):
            raise HTTPException(404, "COD order not found for this business.")
        previous = await db.payment_records.find_one({"_id": record_id})
        if previous:
            stored = previous.get("codCollection") or {}
            if stored.get("fingerprint") != fingerprint or stored.get("keyHash") != key_hash:
                raise HTTPException(409, "This submission reference was already used for different cash-receipt details.")
            record = previous
        else:
            if (order.get("paymentPreference") or {}).get("method") != "cod":
                raise HTTPException(422, "Cash collection is only available for COD orders.")
            if order.get("status") not in {"delivered", "completed"}:
                raise HTTPException(422, "Record delivery/completion before collecting cash.")
            records = await db.payment_records.find({"tenantId": tenant_oid, "transactionId": order["_id"]}).to_list(length=None)
            summary = await payments._calculate_payment_summary(tenant_oid, order, records=records)
            if summary["balance"] <= 0:
                raise HTTPException(409, "This order is already settled; no cash remains to collect.")
            if summary["refunded"] > 0:
                raise HTTPException(409, "Refund recorded. Review the order through the owner's correction workflow.")
            if any((r.get("provider") == "stripe" or r.get("method") == "stripe_test") and r.get("status") in {"pending", "pending_verification", "paid", "completed"} for r in records):
                raise HTTPException(409, "Reconcile the Stripe payment before collecting cash.")
            amount = Decimal(str(summary["balance"])) if requested is None else requested
            if amount <= 0 or amount > Decimal(str(summary["balance"])):
                raise HTTPException(422, "Received amount must be positive and must not exceed the outstanding balance.")
            now = datetime.now(timezone.utc)
            record = {"_id": record_id, "tenantId": tenant_oid, "transactionId": order["_id"],
                "transactionNumber": order.get("transactionNumber", ""), "customerSnapshot": order.get("customerSnapshot", {}),
                "recordType": "payment", "amount": float(amount), "currency": (order.get("pricing") or {}).get("currency") or "PKR",
                "method": "cod", "methodLabel": "Cash on Delivery", "status": "paid", "submittedBy": "cashier" if cashier else "business",
                "notes": note, "referenceNumber": "", "createdBy": account["_id"], "createdAt": now, "updatedAt": now,
                "verification": {"requiresOwnerApproval": False, "verifiedByUserId": account["_id"], "verifiedAt": now},
                "codCollection": {"keyHash": key_hash, "fingerprint": fingerprint, "riderReference": rider,
                    "cashierId": cashier["_id"] if cashier else None, "cashierName": cashier.get("fullName", "") if cashier else "",
                    "actorUserId": account["_id"], "receivedAt": now}}
            try:
                await db.payment_records.insert_one(record)
            except DuplicateKeyError as exc:
                raise HTTPException(503, "This cash receipt already exists. Retry the same submission to reconcile it.") from exc
        # Durable record first, then audit and summary. A retry recovers interruption at
        # either step using the same record id; no new money is credited on a replay.
        await db.audit_logs.update_one({"_id": f"cod-cash:{record_id}"}, {"$setOnInsert": {
            "action": "cod_cash_received", "actorUserId": record["createdBy"], "tenantId": tenant_oid,
            "metadata": {"transactionId": order["_id"], "paymentRecordId": record_id, "amount": record["amount"],
                         "cashierId": record["codCollection"].get("cashierId"), "riderReference": record["codCollection"].get("riderReference", "")},
            "createdAt": record["createdAt"]}}, upsert=True)
        updated = await payments._sync_transaction_payment_status(tenant_oid, order, account["_id"], "COD cash received by the store.")
        if cashier:
            records = await db.payment_records.find({"tenantId": tenant_oid, "transactionId": order["_id"]}).to_list(length=None)
            return {"order": collection_view(updated, updated["paymentSummary"], records), "alreadyProcessed": bool(previous)}
        return {"payment": serialize_document(record), "transaction": serialize_document(updated), "alreadyProcessed": bool(previous)}
