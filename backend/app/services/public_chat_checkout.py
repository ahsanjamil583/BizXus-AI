from bson import ObjectId
from fastapi import HTTPException

from app.core.cart_lines import cart_line_key
from app.core.item_views import customer_stock_snapshot
from app.core.object_ids import serialize_document
from app.services.smart_order_service import normalize_option_values, resolve_requested_order_items
from app.services.transaction_workflow_service import infer_transaction_type


def guest_line_terms(lines, *, priced=False):
    """Compare saved selections across basket rows, reviews and validated order lines."""
    return [
        (
            cart_line_key(line),
            int(line["quantity"]),
            str(line.get("selectedVariantName") or "").strip(),
            normalize_option_values(line.get("selectedOptions")),
            *((line.get("unitPrice"), line.get("currency"), line.get("subtotal")) if priced else ()),
        )
        for line in lines
    ]


async def build_guest_review(tenant, basket, db):
    saved_lines = basket["lines"]
    items, lines, subtotal = await resolve_requested_order_items(tenant, saved_lines, db)
    if guest_line_terms(saved_lines) != guest_line_terms(lines):
        raise HTTPException(409, "An item option changed. Update your cart before checking out.")
    if len({line["currency"] for line in lines}) != 1:
        raise HTTPException(409, "Check out items in one currency at a time. Update your cart and try again.")
    return {
        "reviewId": str(ObjectId()),
        "items": [serialize_document({**line, "stockSnapshot": customer_stock_snapshot(line.get("stockSnapshot"))})
                  for line in lines],
        "pricing": {"currency": lines[0]["currency"], "total": subtotal},
        "transactionType": infer_transaction_type(None, items),
        "canConfirm": True,
    }


def guest_review_for_basket(conversation, lines):
    draft = conversation.get("pendingOrderDraft") or {}
    if not draft.get("reviewId") or not lines:
        return {}
    return draft if guest_line_terms(draft["items"], priced=True) == guest_line_terms(lines, priced=True) else {}
