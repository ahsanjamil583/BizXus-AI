"""Self-service identity updates. Never accept user ids or permissions from a form."""
import asyncio
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.core.config import settings
from app.core.security import verify_password
from app.db.mongodb import get_database
from app.services.auth_service import auth_payload, user_public
from app.services.email_service import send_otp_email, should_use_email_demo_delivery
from app.services.localization_service import normalize_optional_email, normalize_optional_pk_phone


def require_profile_account(user):
    if user.get("accountType") not in {"business_owner", "customer"}:
        raise HTTPException(403, "Owner, customer or platform admin account required.")


async def update_personal_profile(user, payload):
    require_profile_account(user)
    db = get_database()
    phone = normalize_optional_pk_phone(payload.phone) if payload.phone else ""
    update = {"fullName": payload.fullName, "updatedAt": datetime.now(timezone.utc)}
    if phone != user.get("phone", "") or (not phone and user.get("isPhoneVerified")):
        update.update(isPhoneVerified=False, phoneVerifiedAt=None)
    if phone:
        update["phone"] = phone
    change = {"$set": update}
    if not phone:
        change["$unset"] = {"phone": ""}
    try:
        await db.users.update_one({"_id": user["_id"]}, change)
    except DuplicateKeyError as exc:
        raise HTTPException(409, "That phone number is already registered.") from exc
    # A typed phone never claims guest orders or becomes verified through this path.
    if user.get("accountType") == "customer":
        await db.customer_profiles.update_one(
            {"userId": str(user["_id"])}, {"$set": {"phone": phone, "updatedAt": update["updatedAt"]}}
        )
    return user_public(await db.users.find_one({"_id": user["_id"]}))


def _code_hash(user_id, request_id, email, code):
    return hmac.new(settings.signing_key.encode(), f"email-change:{user_id}:{request_id}:{email}:{code}".encode(), sha256).hexdigest()


async def request_email_change(user, payload):
    require_profile_account(user)
    if not verify_password(payload.currentPassword, user["passwordHash"]):
        raise HTTPException(400, "Current password is incorrect.")
    if should_use_email_demo_delivery():
        raise HTTPException(503, "Email changes require real email verification. Configure SMTP and disable demo OTP delivery first.")
    db = get_database()
    email = normalize_optional_email(str(payload.email))
    if email == user.get("email"):
        raise HTTPException(422, "Enter a different email address.")
    if await db.users.find_one({"email": email}):
        raise HTTPException(409, "That email is already registered.")
    now = datetime.now(timezone.utc)
    request_id = secrets.token_hex(16)
    code = f"{secrets.randbelow(1000000):06d}"
    pending = {"id": request_id, "email": email, "codeHash": _code_hash(user["_id"], request_id, email, code),
               "attempts": 0, "expiresAt": now + timedelta(minutes=settings.otp_expire_minutes),
               "requestedAt": now, "delivered": False, "oldEmail": user.get("email"),
               "sessionVersion": user.get("sessionVersion", 0)}
    cutoff = now - timedelta(seconds=max(settings.otp_resend_cooldown_seconds, 1))
    result = await db.users.update_one(
        {"_id": user["_id"], "passwordHash": user["passwordHash"],
         "$or": [{"pendingEmailChange.requestedAt": {"$exists": False}}, {"pendingEmailChange.requestedAt": {"$lte": cutoff}}]},
        {"$set": {"pendingEmailChange": pending}},
    )
    if not result.matched_count:
        raise HTTPException(429, "Please wait before requesting another verification code.")
    try:
        await asyncio.to_thread(send_otp_email, to_email=email, code=code)
    except HTTPException:
        await db.users.update_one({"_id": user["_id"], "pendingEmailChange.id": request_id}, {"$unset": {"pendingEmailChange": ""}})
        raise
    await db.users.update_one({"_id": user["_id"], "pendingEmailChange.id": request_id}, {"$set": {"pendingEmailChange.delivered": True}})
    # Unlike registration demo OTPs, account changes never expose the code in a response.
    demo = should_use_email_demo_delivery()
    return {"challengeId": request_id, "email": email, "expiresAt": pending["expiresAt"].isoformat(),
            "demoDelivery": demo, "message": "Demo delivery is enabled; no real email was sent." if demo else "Verification code sent to your new email."}


async def confirm_email_change(user, payload):
    require_profile_account(user)
    db = get_database()
    # Reload for every attempt; authentication snapshots must not overwrite attempt counters.
    fresh = await db.users.find_one({"_id": user["_id"]})
    pending = (fresh or {}).get("pendingEmailChange") or {}
    now = datetime.now(timezone.utc)
    expiry = pending.get("expiresAt")
    if expiry and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if (pending.get("id") != payload.challengeId or not pending.get("delivered") or not expiry or expiry <= now
            or pending.get("sessionVersion") != user.get("sessionVersion", 0) or pending.get("oldEmail") != user.get("email")):
        raise HTTPException(400, "Verification expired or unavailable. Request a new code.")
    limit = settings.otp_max_attempts
    # Atomically reserve an attempt, including successful submissions. Concurrent guesses
    # cannot exceed the budget; the final update consumes the challenge in the user row.
    attempt = await db.users.update_one(
        {"_id": user["_id"], "pendingEmailChange.id": payload.challengeId, "pendingEmailChange.attempts": {"$lt": limit}},
        {"$inc": {"pendingEmailChange.attempts": 1}},
    )
    if not attempt.matched_count:
        raise HTTPException(429, "Too many attempts. Request a new verification code.")
    if not hmac.compare_digest(pending["codeHash"], _code_hash(user["_id"], payload.challengeId, pending["email"], payload.code)):
        raise HTTPException(400, "Invalid verification code.")
    try:
        result = await db.users.update_one(
            {"_id": user["_id"], "passwordHash": user["passwordHash"], "pendingEmailChange.id": payload.challengeId,
             "pendingEmailChange.expiresAt": {"$gt": now}, "email": user.get("email"), "sessionVersion": user.get("sessionVersion")},
            {"$set": {"email": pending["email"], "isEmailVerified": True, "emailVerifiedAt": now, "updatedAt": now},
             "$unset": {"pendingEmailChange": ""}, "$inc": {"sessionVersion": 1}},
        )
    except DuplicateKeyError as exc:
        raise HTTPException(409, "That email is already registered. Request a code for another address.") from exc
    if not result.matched_count:
        raise HTTPException(409, "Your account changed. Request a new verification code.")
    return auth_payload(await db.users.find_one({"_id": user["_id"]}))
