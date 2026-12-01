"""Disposable local server used only by the scoped Playwright preview tests."""
import os
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from app.core.config import settings
from app.db import mongodb
from app.db.indexes import create_indexes
from app.db.seeders.seed_business_categories import seed_business_categories
from app.db.seeders.seed_modules import seed_modules
from app.main import create_app
from tests.preview_fixtures import seed_preview_records

_mongo_parts = urlsplit(settings.mongodb_uri)
if (
    os.environ.get("BIZXUS_PREVIEW_BROWSER_TEST") != "1"
    or not settings.mongodb_db_name.startswith("bizxus_preview_test_")
    or _mongo_parts.scheme != "mongodb"
    or _mongo_parts.hostname not in {"127.0.0.1", "localhost"}
    or _mongo_parts.username
    or _mongo_parts.password
    or settings.app_env != "test"
):
    raise RuntimeError("Preview browser fixtures require an explicitly named disposable LOCAL test database.")


@asynccontextmanager
async def lifespan(app):
    await mongodb.connect_to_mongo()
    try:
        await create_indexes()
        await seed_modules()
        await seed_business_categories()
        db = mongodb.get_database()
        fixtures = await seed_preview_records(db)
        customer = fixtures["users"]["customer"]
        await db.customer_profiles.insert_one({
            "userId": str(customer["_id"]), "phone": customer["phone"],
            "createdAt": customer["createdAt"], "updatedAt": customer["updatedAt"],
        })
        yield
    finally:
        # The Playwright teardown also cleans up if the process is forcibly stopped.
        await mongodb.client.drop_database(settings.mongodb_db_name)
        await mongodb.close_mongo_connection()


app = create_app()
app.router.lifespan_context = lifespan
