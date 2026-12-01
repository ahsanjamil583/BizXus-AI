"""Persistence rules shared by every writer of a signed-in customer's cart."""

from copy import deepcopy
from datetime import UTC, datetime

from bson import ObjectId
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.core.cart_lines import cart_line_key
from app.services.smart_order_service import MAX_LINE_QUANTITY

ACTIVE_CART_INDEX = "one_active_customer_cart_per_business"


def active_cart_scope(customer_id, tenant_id):
    return {"customerUserId": customer_id, "tenantId": tenant_id, "status": "active"}


def cart_version(cart):
    if cart is None:
        return None
    return f"{cart['_id']}:{cart.get('itemsRevision') or 'initial'}"


def proposal_matches_cart(proposal, cart):
    return bool(proposal and proposal.get("actions") and "cartVersion" in proposal
                and proposal["cartVersion"] == cart_version(cart))


def cart_changed():
    return HTTPException(409, "The cart changed. Refresh it and review your request again.")


def cart_snapshot_query(cart):
    return {
        **active_cart_scope(cart["customerUserId"], cart["tenantId"]),
        "_id": cart["_id"],
        "itemsRevision": cart.get("itemsRevision"),
        "items": cart.get("items", []),
    }


def add_line(lines, line):
    existing = next((row for row in lines if cart_line_key(row) == cart_line_key(line)), None)
    if existing:
        existing["quantity"] = min(int(existing.get("quantity", 0)) + line["quantity"], MAX_LINE_QUANTITY)
        existing.setdefault("lineId", line["lineId"])
    else:
        lines.append(deepcopy(line))


async def write_cart_items(db, scope, cart, lines, *, session=None):
    now = datetime.now(UTC)
    options = {"session": session} if session is not None else {}
    fields = {"items": lines, "itemsRevision": ObjectId(), "updatedAt": now}
    if cart is not None:
        result = await db.carts.update_one(cart_snapshot_query(cart), {"$set": fields}, **options)
        return bool(result.matched_count)
    try:
        await db.carts.insert_one({**scope, **fields, "createdAt": now}, **options)
    except DuplicateKeyError:
        return False
    return True


async def mutate_cart_items(db, scope, transform):
    """Retry commutative additions against the newest snapshot after a competing write."""
    for _ in range(12):
        cart = await db.carts.find_one(scope)
        lines = deepcopy((cart or {}).get("items", []))
        transform(lines)
        if lines == (cart or {}).get("items", []):
            return
        if await write_cart_items(db, scope, cart, lines):
            return
    raise cart_changed()


async def consume_cart(db, cart, order_id, *, session):
    result = await db.carts.update_one(cart_snapshot_query(cart), {
        "$set": {"status": "checked_out", "checkoutOrderId": order_id, "updatedAt": datetime.now(UTC)},
    }, session=session)
    if not result.matched_count:
        raise cart_changed()

