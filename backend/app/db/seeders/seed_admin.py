import logging
from datetime import datetime, timezone

from app.core.config import settings
from app.core.security import hash_password
from app.db.mongodb import get_database, get_mongo_status

logger = logging.getLogger(__name__)


async def seed_default_admin() -> None:
    status = await get_mongo_status()
    if not status["connected"]:
        logger.warning("Skipping default admin seed because MongoDB is not connected.")
        return

    if not all(
        [
            settings.default_admin_full_name,
            settings.default_admin_email,
            settings.default_admin_phone,
            settings.default_admin_password,
        ]
    ):
        logger.info("Default admin seed skipped because env values are incomplete.")
        return

    db = get_database()
    email = settings.default_admin_email.lower()
    # Bootstrap only: an administrator may have verified a new login email. Finding
    # only the old configured email would recreate that account (or hit its phone's
    # unique index) on the next restart. Never reseed while any admin already exists.
    existing = await db.users.find_one({"$or": [{"email": email}, {"globalRole": "platform_admin"}]})
    now = datetime.now(timezone.utc)

    if existing:
        logger.info("Default admin account already exists; leaving credentials, role and status unchanged.")
        return

    await db.users.insert_one(
        {
            "fullName": settings.default_admin_full_name,
            "email": email,
            # The guard above refuses to seed unless every value is set, so this is
            # never the empty string that the unique-sparse users.phone index rejects.
            "phone": settings.default_admin_phone,
            "passwordHash": hash_password(settings.default_admin_password),
            "accountType": "business_owner",
            "globalRole": "platform_admin",
            "status": "active",
            "isEmailVerified": False,
            "isPhoneVerified": False,
            "lastLoginAt": None,
            "createdAt": now,
            "updatedAt": now,
        }
    )
    logger.info("Default platform admin seeded.")
