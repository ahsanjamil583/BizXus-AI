from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, Response, UploadFile

from app.core.responses import success_response
from app.core.security import get_current_business_user
from app.schemas.tenant_schema import TenantCreateRequest, TenantUpdateRequest
from app.services.tenant_service import (
    create_tenant,
    get_business_setup_status,
    get_tenant,
    list_my_tenants,
    publish_tenant,
    unpublish_tenant,
    update_tenant,
)

router = APIRouter(prefix="/tenants", tags=["tenants"])


@router.post("/{tenantId}/logo")
async def upload_logo(tenantId: str, file: UploadFile = File(...), current_user: dict = Depends(get_current_business_user)):
    from app.core.object_ids import parse_object_id, serialize_document
    from app.core.permissions import get_owned_tenant_or_403
    from app.db.mongodb import get_database
    from app.services.storage_service import store_profile_image
    oid = parse_object_id(tenantId, "tenantId")
    await get_owned_tenant_or_403(oid, current_user)
    stored = await store_profile_image(f"business-logos/{tenantId}", file)
    await get_database().tenants.update_one({"_id": oid}, {"$set": {"logo": stored, "updatedAt": datetime.now(UTC)}})
    return success_response("Business logo updated.", serialize_document(await get_owned_tenant_or_403(oid, current_user)))


@router.post("")
async def create(payload: TenantCreateRequest, current_user: dict = Depends(get_current_business_user)):
    data = await create_tenant(payload, current_user)
    return success_response("Tenant created successfully.", data)


@router.get("/my")
async def my_tenants(current_user: dict = Depends(get_current_business_user)):
    data = await list_my_tenants(current_user)
    return success_response("Tenants fetched successfully.", data)


@router.get("/{tenantId}/setup-status")
async def setup_status(tenantId: str, response: Response, current_user: dict = Depends(get_current_business_user)):
    data = await get_business_setup_status(tenantId, current_user)
    response.headers["Cache-Control"] = "no-store"
    return success_response("Business setup status fetched successfully.", data)


@router.get("/{tenantId}")
async def detail(tenantId: str, current_user: dict = Depends(get_current_business_user)):
    data = await get_tenant(tenantId, current_user)
    return success_response("Tenant fetched successfully.", data)


@router.put("/{tenantId}")
async def update(tenantId: str, payload: TenantUpdateRequest, current_user: dict = Depends(get_current_business_user)):
    data = await update_tenant(tenantId, payload, current_user)
    return success_response("Tenant updated successfully.", data)


@router.post("/{tenantId}/publish")
async def publish(tenantId: str, current_user: dict = Depends(get_current_business_user)):
    data = await publish_tenant(tenantId, current_user)
    return success_response("Website request submitted for admin review.", data)


@router.post("/{tenantId}/unpublish")
async def unpublish(tenantId: str, current_user: dict = Depends(get_current_business_user)):
    data = await unpublish_tenant(tenantId, current_user)
    return success_response("Tenant unpublished successfully.", data)
