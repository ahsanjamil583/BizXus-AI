from fastapi import APIRouter, Depends, File, UploadFile
from datetime import datetime, timezone

from app.core.responses import success_response
from app.core.security import get_current_business_user, get_current_customer_user
from app.db.mongodb import get_database
from app.schemas.profile_schema import PersonalProfileRequest, EmailChangeRequest, EmailChangeConfirmRequest
from app.services.auth_service import user_public
from app.services.profile_service import update_personal_profile, request_email_change, confirm_email_change
from app.services.storage_service import store_profile_image

router = APIRouter(tags=["profiles"])


def register_profile_routes(prefix, dependency):
    # Separate namespaces preserve the existing business/customer token selection.
    async def update(payload: PersonalProfileRequest, user: dict = Depends(dependency)):
        return success_response("Profile updated.", await update_personal_profile(user, payload))

    async def photo(file: UploadFile = File(...), user: dict = Depends(dependency)):
        stored = await store_profile_image(f"profiles/{user['_id']}", file)
        await get_database().users.update_one({"_id": user["_id"]}, {"$set": {"profilePhoto": stored, "updatedAt": datetime.now(timezone.utc)}})
        return success_response("Profile photo updated.", user_public({**user, "profilePhoto": stored}))

    async def email_request(payload: EmailChangeRequest, user: dict = Depends(dependency)):
        return success_response("Email verification requested.", await request_email_change(user, payload))

    async def email_confirm(payload: EmailChangeConfirmRequest, user: dict = Depends(dependency)):
        return success_response("Email updated and verified.", await confirm_email_change(user, payload))

    router.add_api_route(prefix, update, methods=["PUT"])
    router.add_api_route(prefix + "/photo", photo, methods=["POST"])
    router.add_api_route(prefix + "/email/request", email_request, methods=["POST"])
    router.add_api_route(prefix + "/email/confirm", email_confirm, methods=["POST"])


register_profile_routes("/auth/profile", get_current_business_user)
register_profile_routes("/customer/auth/personal-profile", get_current_customer_user)
