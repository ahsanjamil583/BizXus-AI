import logging
from typing import Any

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.core.config import settings

logger = logging.getLogger(__name__)

client: AsyncIOMotorClient | None = None
database: AsyncIOMotorDatabase | None = None
mongo_available: bool = False


async def connect_to_mongo() -> None:
    global client, database, mongo_available

    try:
        client = AsyncIOMotorClient(
            settings.mongodb_uri,
            serverSelectionTimeoutMS=settings.mongodb_server_selection_timeout_ms,
        )
        database = client[settings.mongodb_db_name]
        await client.admin.command("ping")
        mongo_available = True
        logger.info("Connected to MongoDB database '%s'.", settings.mongodb_db_name)
    except Exception:
        # Driver exceptions may contain hosts, usernames or URI options. Never print
        # the URI or raw exception, and never reconnect to a different/local database.
        await close_mongo_connection()
        message = (
            "Cannot connect to the configured MongoDB database. Check MONGODB_URI, "
            "Atlas network access/IP allowlist, DNS/TLS, and database-user permissions. "
            "No fallback database was used."
        )
        logger.error(message)
        raise RuntimeError(message) from None


async def close_mongo_connection() -> None:
    global client, database, mongo_available

    if client:
        client.close()
    client = None
    database = None
    mongo_available = False


def get_database() -> AsyncIOMotorDatabase:
    if database is None:
        raise RuntimeError("MongoDB connection has not been initialized.")
    return database


async def get_mongo_status() -> dict[str, Any]:
    if client is None:
        return {"configured": True, "connected": False, "database": settings.mongodb_db_name}

    try:
        await client.admin.command("ping")
        return {"configured": True, "connected": True, "database": settings.mongodb_db_name}
    except Exception:
        return {"configured": True, "connected": False, "database": settings.mongodb_db_name}
