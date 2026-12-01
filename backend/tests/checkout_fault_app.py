"""Checkout fault injection for an explicitly named disposable local database."""

import os
from urllib.parse import urlsplit

from app.core.config import settings
from app.main import app as app
from app.services import customer_portal_service as portal
from app.services import inventory_service as inventory

assert settings.app_env == "test" and settings.mongodb_db_name.startswith("bizxus_preview_test_")
assert urlsplit(settings.mongodb_uri).hostname == "127.0.0.1"
assert os.environ.get("BIZXUS_CHECKOUT_FAULT_TEST") == "1"


async def terminate(*args, **kwargs):
    os._exit(73)


point = os.environ.get("BIZXUS_CHECKOUT_INTERRUPT")
if point == "before_insert":
    portal._build_transaction_from_items = terminate
elif point == "after_insert":
    portal.reserve_transaction_stock = terminate
elif point == "during_inventory":
    inventory._create_movement = terminate
elif point == "after_commit":
    portal.after_customer_checkout = terminate
elif point:
    raise RuntimeError("Unknown checkout fault fixture checkpoint")

