"""Reconcile duplicate active carts during a maintenance window.

Dry-run is the default. Select the database explicitly, stop all old application
writers, take a backup, review the dry run, and then opt in to applying the merge.
"""

import argparse
import asyncio
from datetime import UTC, datetime
from uuid import uuid4

from bson import ObjectId
from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.db.atomic_checkout import atomic_checkout
from app.services.customer_cart_store import active_cart_scope, cart_changed
from app.services.smart_order_service import MAX_LINE_QUANTITY


def duplicate_groups(db):
    return db.carts.aggregate([
        {"$match": {"status": "active"}},
        {"$group": {"_id": {"customerUserId": "$customerUserId", "tenantId": "$tenantId"}, "count": {"$sum": 1}}},
        {"$match": {"count": {"$gt": 1}}},
    ])


async def merge_active_carts(db, customer_id, tenant_id):
    scope = active_cart_scope(customer_id, tenant_id)

    async def merge(session):
        carts = await db.carts.find(scope, session=session).sort([("updatedAt", -1), ("_id", 1)]).to_list(length=None)
        if len(carts) < 2:
            return 0
        canonical, *donors = carts
        lines, identifiers = [], set()
        for cart in carts:
            for original in cart.get("items", []):
                line = dict(original)
                quantity = line.get("quantity", 1)
                if not isinstance(quantity, int) or not 1 <= quantity <= MAX_LINE_QUANTITY:
                    raise HTTPException(409, "A legacy cart contains an invalid quantity and requires manual review.")
                reference = line.get("lineId")
                if not reference or reference in identifiers:
                    line["lineId"] = uuid4().hex
                identifiers.add(line["lineId"])
                lines.append(line)
        now = datetime.now(UTC)
        retired = await db.carts.update_many({**scope, "_id": {"$in": [c["_id"] for c in donors]}},
            {"$set": {"status": "merged", "mergedIntoCartId": canonical["_id"], "mergedAt": now}}, session=session)
        updated = await db.carts.update_one({**scope, "_id": canonical["_id"]},
            {"$set": {"items": lines, "itemsRevision": ObjectId(), "updatedAt": now}}, session=session)
        if retired.matched_count != len(donors) or not updated.matched_count:
            raise cart_changed()
        return len(donors)

    return await atomic_checkout(db, merge)


async def run(args):
    if args.database != settings.mongodb_db_name:
        raise SystemExit("The named database must equal the configured MONGODB_DB_NAME.")
    client = AsyncIOMotorClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
    try:
        db = client[args.database]
        groups = retired = review = 0
        async for group in duplicate_groups(db):
            groups += 1
            if not args.apply:
                continue
            try:
                key = group["_id"]
                retired += await merge_active_carts(db, key["customerUserId"], key["tenantId"])
            except HTTPException as exc:
                review += 1
                print(f"Manual review required for customer {group['_id']['customerUserId']} and business {group['_id']['tenantId']}: {exc.detail}")
        print(f"Duplicate active cart groups: {groups}. Donor carts archived: {retired}. Manual review: {review}.")
        if review:
            raise SystemExit(2)
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--apply", action="store_true", help="Apply reviewed merges during a maintenance window.")
    asyncio.run(run(parser.parse_args()))

