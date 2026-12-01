import logging
import re
from datetime import UTC, datetime

from fastapi import HTTPException, status

from app.core.object_ids import parse_object_id, serialize_document
from app.core.permissions import get_owned_tenant_or_403
from app.db.atomic_checkout import atomic_checkout
from app.db.mongodb import get_database
from app.services.business_notification_service import create_business_notification
from app.services.customer_notification_service import create_customer_notification
from app.services.customer_service import sync_customer_stats_for_transaction
from app.services.inventory_service import (
    apply_transaction_inventory_transition,
    get_inventory_movements_for_transaction,
    notify_transaction_low_stock,
    restore_transaction_stock,
)
from app.services.payment_service import (
    _calculate_payment_summary,
    close_cod_records_for_transaction,
    summarize_payment_records_for_transaction,
    write_reconciling_payment_record,
)
from app.services.transaction_workflow_service import (
    ALLOWED_TRANSACTION_TYPES,
    get_allowed_payment_statuses,
    get_allowed_statuses,
    validate_payment_status,
    validate_transaction_status,
)

logger = logging.getLogger(__name__)


async def _ensure_transaction_access(tenant_id: str, user: dict):
    tenant_oid = parse_object_id(tenant_id, "tenantId")
    tenant = await get_owned_tenant_or_403(tenant_oid, user)
    return tenant_oid, tenant


def _status_options(transaction):
    current = transaction.get("status")
    transaction_type = transaction.get("transactionType", "order")
    if transaction_type == "order":
        if current in {"completed", "delivered", "cancelled", "refunded"}:
            return [current]
        if transaction.get("paymentStatus") == "refunded":
            return [current, "cancelled"]
        if transaction.get("inventoryStatus") == "deducted":
            return [current, "completed"]
        options = get_allowed_statuses(transaction_type)
        if transaction.get("paymentStatus") in {"paid", "partially_paid"}:
            return [value for value in options if value != "cancelled"]
        return options
    return get_allowed_statuses(transaction_type)


def _payment_status_options(transaction):
    current = transaction.get("paymentStatus", "unpaid")
    options = get_allowed_payment_statuses(transaction.get("transactionType", "order"))
    if (transaction.get("paymentPreference") or {}).get("method") == "stripe_test" or current == "refunded":
        return [current]
    if current in {"paid", "partially_paid"}:
        return [value for value in options if value in {current, "paid", "refunded"}]
    allowed = {current, "paid"}
    if current == "unpaid":
        allowed.add("cod")
    if current == "cod":
        allowed.add("unpaid")
    return [value for value in options if value in allowed]


async def list_transactions(
    tenant_id: str,
    user: dict,
    search: str = "",
    status_filter: str | None = None,
    transaction_type: str | None = None,
    source_filter: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> dict:
    db = get_database()
    tenant_oid, _ = await _ensure_transaction_access(tenant_id, user)
    page = max(page, 1)
    limit = min(max(limit, 1), 100)

    query = {"tenantId": tenant_oid}
    if status_filter:
        query["status"] = status_filter
    if transaction_type:
        if transaction_type not in ALLOWED_TRANSACTION_TYPES:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid transaction type.")
        query["transactionType"] = transaction_type
    if source_filter:
        query["source"] = source_filter
    if search:
        search = re.escape(search[:200])
        query["$or"] = [
            {"transactionNumber": {"$regex": search, "$options": "i"}},
            {"customerSnapshot.name": {"$regex": search, "$options": "i"}},
            {"customerSnapshot.phone": {"$regex": search, "$options": "i"}},
            {"customerSnapshot.email": {"$regex": search, "$options": "i"}},
            {"items.name": {"$regex": search, "$options": "i"}},
        ]

    total = await db.transactions.count_documents(query)
    cursor = db.transactions.find(query).sort("createdAt", -1).skip((page - 1) * limit).limit(limit)
    items = []
    async for transaction in cursor:
        item = serialize_document(transaction)
        item["statusOptions"] = _status_options(transaction)
        item["paymentStatusOptions"] = _payment_status_options(transaction)
        item["paymentProofSummary"] = await summarize_payment_records_for_transaction(transaction, db=db)
        items.append(item)

    summary_pipeline = [
        {"$match": {"tenantId": tenant_oid}},
        {"$group": {"_id": "$transactionType", "count": {"$sum": 1}}},
    ]
    status_pipeline = [
        {"$match": {"tenantId": tenant_oid}},
        {"$group": {"_id": "$status", "count": {"$sum": 1}}},
    ]
    inventory_pipeline = [
        {"$match": {"tenantId": tenant_oid}},
        {"$group": {"_id": "$inventoryStatus", "count": {"$sum": 1}}},
    ]
    type_counts = {row["_id"]: row["count"] for row in await db.transactions.aggregate(summary_pipeline).to_list(length=None)}
    status_counts = {row["_id"]: row["count"] for row in await db.transactions.aggregate(status_pipeline).to_list(length=None)}
    inventory_counts = {row["_id"] or "unknown": row["count"] for row in await db.transactions.aggregate(inventory_pipeline).to_list(length=None)}
    source_values = await db.transactions.distinct("source", {"tenantId": tenant_oid})

    return {
        "items": items,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "totalPages": (total + limit - 1) // limit,
        },
        "summary": {
            "totalTransactions": sum(type_counts.values()),
            "byType": type_counts,
            "byStatus": status_counts,
            "byInventoryStatus": inventory_counts,
        },
        "filters": {
            "transactionTypes": sorted(ALLOWED_TRANSACTION_TYPES),
            "statuses": sorted(status_counts.keys()),
            "sources": sorted(source_values),
        },
    }


async def update_transaction(tenant_id: str, transaction_id: str, payload, user: dict) -> dict:
    db = get_database()
    tenant_oid, tenant = await _ensure_transaction_access(tenant_id, user)
    transaction_oid = parse_object_id(transaction_id, "transactionId")
    query = {"_id": transaction_oid, "tenantId": tenant_oid}

    async def update(session):
        existing = await db.transactions.find_one(query, session=session)
        if not existing:
            raise HTTPException(status_code=404, detail="Transaction not found.")
        transaction_type = existing.get("transactionType", "order")
        now = datetime.now(UTC)
        notes = payload.internalNotes.strip()
        updates = {}
        history_entries = []
        status_value = existing.get("status") if payload.status is None else payload.status.strip().lower()
        payment_value = existing.get("paymentStatus") if payload.paymentStatus is None else payload.paymentStatus.strip().lower()

        if payload.status is not None and status_value != existing.get("status"):
            status_value = validate_transaction_status(transaction_type, status_value)
            if status_value not in _status_options(existing):
                raise HTTPException(409, "This order cannot move to that status. Record any required refund first.")
            updates["status"] = status_value
        if payload.paymentStatus is not None and payment_value != existing.get("paymentStatus"):
            if (existing.get("paymentPreference") or {}).get("method") == "stripe_test":
                raise HTTPException(422, "Stripe payment status is managed by Stripe verification.")
            payment_value = validate_payment_status(transaction_type, payment_value)
            if payment_value not in _payment_status_options(existing):
                raise HTTPException(422, "Use the payment records to make this change.")
            if payment_value in {"paid", "cod"} and status_value == "cancelled":
                raise HTTPException(422, "A cancelled order cannot accept payment.")
            if (existing.get("paymentPreference") or {}).get("method") == "cod" and payment_value == "paid" and status_value not in {"completed", "delivered"}:
                raise HTTPException(422, "Complete delivery before recording COD cash collection.")
            updates["paymentStatus"] = payment_value
        if payment_value == "refunded" and "status" in updates and status_value != "cancelled":
            raise HTTPException(422, "A refunded order cannot advance through fulfillment.")
        if updates.get("status") == "cancelled" and payment_value == "cod":
            payment_value = updates["paymentStatus"] = "unpaid"

        for field, value in updates.items():
            history_entries.append({
                "field": field, "from": existing.get(field), "to": value, "note": notes,
                "changedAt": now, "changedByUserId": user["_id"],
            })
        if notes and notes != (existing.get("internalNotes") or ""):
            updates["internalNotes"] = notes
        if not updates:
            return existing, [], False

        # Claims left by older versions need inventory and ledger reconciliation before
        # they can be cleared. Successful updates here never leave a persisted claim.
        if existing.get("workflowOperation") or existing.get("inventoryOperation"):
            raise HTTPException(409, "This order has an unfinished update. Reconcile its inventory and payment records before editing it.")
        payment_operation = existing.get("paymentOperation")
        expires = payment_operation.get("expiresAt") if isinstance(payment_operation, dict) else None
        if payment_operation and (not isinstance(expires, datetime) or expires.replace(tzinfo=UTC) >= now):
            raise HTTPException(409, "Payment is being updated. Please try again shortly.")

        if updates.get("status") == "cancelled":
            pending_payment = await db.payment_records.find_one({
                "tenantId": tenant_oid, "transactionId": transaction_oid,
                "$or": [{"status": {"$in": ["pending", "pending_verification"]}},
                        {"provider": "stripe", "needsOwnerReview": True}],
            }, session=session)
            if pending_payment:
                raise HTTPException(409, "Resolve the pending payment before cancelling this order.")

        updates["updatedAt"] = now
        change = {"$set": updates}
        if history_entries:
            change["$push"] = {"statusHistory": {"$each": history_entries}}
        await db.transactions.update_one(query, change, session=session)
        updated = {**existing, **updates}
        if history_entries:
            updated["statusHistory"] = [*(existing.get("statusHistory") or []), *history_entries]
        if "status" in updates:
            updated = await apply_transaction_inventory_transition(existing, updated, user.get("_id"), session=session)
        if "paymentStatus" in updates:
            if payment_value in {"paid", "cod", "refunded"}:
                written = await write_reconciling_payment_record(
                    tenant_oid, updated, amount=0, status_value=payment_value,
                    method=str((updated.get("paymentPreference") or {}).get("method") or (updated.get("payment") or {}).get("method") or "manual"),
                    note=f"Marked {payment_value} by the business.", actor_user_id=user["_id"], session=session,
                )
                if payment_value == "refunded" and not written:
                    raise HTTPException(422, "There is no recorded payment to refund.")
            if payment_value in {"paid", "refunded", "unpaid"}:
                await close_cod_records_for_transaction(db, transaction_oid, session=session)
            summary = await _calculate_payment_summary(tenant_oid, updated, session=session)
            await db.transactions.update_one(query, {"$set": {"paymentSummary": summary}}, session=session)
            updated["paymentSummary"] = summary
            if payment_value == "refunded":
                updated = await restore_transaction_stock(updated, user["_id"], session=session)
        return updated, history_entries, existing.get("inventoryStatus") != "deducted" and updated.get("inventoryStatus") == "deducted"

    updated, history_entries, stock_deducted = await atomic_checkout(db, update)
    try:
        if stock_deducted:
            await notify_transaction_low_stock(updated)
        await _after_transaction_update(tenant_oid, tenant, updated, history_entries)
    except Exception:
        logger.exception("Post-update steps failed for %s.", updated.get("transactionNumber"))
    serialized = serialize_document(updated)
    serialized["inventoryMovementsDetailed"] = await get_inventory_movements_for_transaction(tenant_oid, transaction_oid)
    serialized["statusOptions"] = _status_options(updated)
    serialized["paymentStatusOptions"] = _payment_status_options(updated)
    serialized["paymentProofSummary"] = await summarize_payment_records_for_transaction(updated, db=db)
    return serialized


async def _after_transaction_update(tenant_oid, tenant, updated, history_entries):
    if history_entries and updated.get("customerId"):
        await sync_customer_stats_for_transaction(tenant, updated)
    if updated and updated.get("customerUserId") and history_entries:
        changed_fields = ", ".join(entry["field"] for entry in history_entries)
        await create_customer_notification(
            updated["customerUserId"],
            tenant_oid,
            "transaction_updated",
            f"{updated.get('transactionNumber', 'Transaction')} updated",
            f"{tenant.get('name', 'A business')} updated your {updated.get('transactionType', 'transaction').replace('_', ' ')} {changed_fields}.",
            {
                "transactionId": str(updated["_id"]),
                "transactionType": updated.get("transactionType", "order"),
                "tenantSlug": tenant.get("slug", ""),
                "fields": [entry["field"] for entry in history_entries],
            },
        )
    if updated and history_entries:
        changed_fields = [entry["field"] for entry in history_entries]
        await create_business_notification(
            tenant_oid,
            "transaction_update",
            f"{updated.get('transactionNumber', 'Transaction')} updated",
            f"{updated.get('transactionType', 'transaction').replace('_', ' ').title()} updated: {', '.join(changed_fields)}.",
            priority="medium",
            # One notification per transaction per status, collapsing the burst an owner
            # sees when they move an order through several states in a row.
            source_key=f"txn_update:{updated['_id']}:{updated.get('status', '')}",
            metadata={
                "transactionId": str(updated["_id"]),
                "transactionNumber": updated.get("transactionNumber", ""),
                "transactionType": updated.get("transactionType", ""),
                "fields": changed_fields,
                "tenantSlug": tenant.get("slug", ""),
            },
        )
