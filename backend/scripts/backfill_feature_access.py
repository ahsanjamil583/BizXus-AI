"""Opt-in bulk backfill for installations that need defaults before the next owner visit."""
import argparse
import asyncio

from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.core.feature_access import active_business_modules, provision_business_modules
from app.db import mongodb


async def backfill(database, apply):
    if database in {"admin", "config", "local"}:
        raise ValueError("Choose a business application database.")
    client = AsyncIOMotorClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
    mongodb.database = client[database]
    try:
        db = mongodb.get_database()
        modules = await active_business_modules()
        if not modules:
            raise ValueError("No active business modules found. Start the updated application to seed module definitions.")
        if not apply:
            count = await db.tenants.count_documents({})
            print(f"Dry run: {count} businesses and {len(modules)} active features. Add --apply to provision missing settings.")
            return
        count = 0
        async for tenant in db.tenants.find({}):
            await provision_business_modules(tenant, modules)
            count += 1
        print(f"Checked feature settings for {count} businesses.")
    finally:
        mongodb.database = None
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Explicit database name on the configured MongoDB server")
    parser.add_argument("--apply", action="store_true", help="Write missing feature records and synchronize the feature list")
    args = parser.parse_args()
    asyncio.run(backfill(args.database, args.apply))
