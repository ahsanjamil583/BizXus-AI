import logging

from fastapi import APIRouter, Depends, File, Form, Header, UploadFile

from app.core.responses import success_response
from app.schemas.whatsapp_schema import WhatsAppDeliveryAck
from app.services.whatsapp_outbound_service import claim_outbound_message, acknowledge_outbound_message
from app.core.security import get_current_business_user
from app.schemas.whatsapp_schema import (
    WhatsAppBridgeInboundRequest,
    WhatsAppBridgeStatusRequest,
    WhatsAppMockInboundRequest,
    WhatsAppOutboundRequest,
    WhatsAppSettingsRequest,
)
from app.services.whatsapp_service import (
    disconnect_whatsapp_settings,
    list_bridge_tenants,
    get_whatsapp_settings_for_owner,
    list_whatsapp_conversations,
    process_bridge_inbound,
    process_bridge_status,
    refresh_whatsapp_bridge_token,
    send_owner_whatsapp_test,
    simulate_whatsapp_inbound,
    upsert_whatsapp_settings,
)

router = APIRouter(tags=["whatsapp-agent"])
logger = logging.getLogger(__name__)


@router.post("/whatsapp/bridge/transcribe")
async def bridge_transcribe(
    tenantId: str = Form(...),
    file: UploadFile = File(...),
    x_bizxus_bridge_token: str = Header(default="", alias="X-BizXus-Bridge-Token"),
):
    from app.services.whatsapp_voice_service import MAX_AUDIO_BYTES, authorize_voice, transcribe_voice

    await authorize_voice(tenantId, x_bizxus_bridge_token)
    data = await file.read(MAX_AUDIO_BYTES + 1)
    return success_response("Voice note transcribed.", await transcribe_voice(data))


@router.post("/whatsapp/bridge/{tenantId}/outbound/next")
async def bridge_next_outbound(tenantId: str, x_bizxus_bridge_token: str = Header(default="", alias="X-BizXus-Bridge-Token")):
    return success_response("Outbound queue checked.", await claim_outbound_message(tenantId, x_bizxus_bridge_token))


@router.post("/whatsapp/bridge/{tenantId}/outbound/{messageId}/ack")
async def bridge_ack_outbound(tenantId: str, messageId: str, payload: WhatsAppDeliveryAck, x_bizxus_bridge_token: str = Header(default="", alias="X-BizXus-Bridge-Token")):
    return success_response("Delivery status recorded.", await acknowledge_outbound_message(tenantId, messageId, x_bizxus_bridge_token, payload.deliveryStatus))


@router.get("/tenants/{tenantId}/whatsapp/settings")
async def whatsapp_settings(tenantId: str, current_user: dict = Depends(get_current_business_user)):
    data = await get_whatsapp_settings_for_owner(tenantId, current_user)
    return success_response("WhatsApp settings fetched successfully.", data)


@router.put("/tenants/{tenantId}/whatsapp/settings")
async def save_whatsapp_settings(
    tenantId: str,
    payload: WhatsAppSettingsRequest,
    current_user: dict = Depends(get_current_business_user),
):
    data = await upsert_whatsapp_settings(tenantId, payload, current_user)
    return success_response("WhatsApp agent connected successfully.", data)


@router.post("/tenants/{tenantId}/whatsapp/disconnect")
async def disconnect_whatsapp(tenantId: str, current_user: dict = Depends(get_current_business_user)):
    data = await disconnect_whatsapp_settings(tenantId, current_user)
    return success_response("WhatsApp agent disconnected successfully.", data)


@router.post("/tenants/{tenantId}/whatsapp/bridge-token")
async def whatsapp_refresh_bridge_token(tenantId: str, current_user: dict = Depends(get_current_business_user)):
    data = await refresh_whatsapp_bridge_token(tenantId, current_user)
    return success_response("WhatsApp bridge token refreshed successfully.", data)


@router.get("/tenants/{tenantId}/whatsapp/conversations")
async def whatsapp_conversations(
    tenantId: str,
    page: int = 1,
    limit: int = 20,
    current_user: dict = Depends(get_current_business_user),
):
    data = await list_whatsapp_conversations(tenantId, current_user, page, limit)
    return success_response("WhatsApp conversations fetched successfully.", data["items"], data["pagination"] | {"tenant": data["tenant"]})


@router.post("/tenants/{tenantId}/whatsapp/mock/inbound")
async def whatsapp_mock_inbound(
    tenantId: str,
    payload: WhatsAppMockInboundRequest,
    current_user: dict = Depends(get_current_business_user),
):
    data = await simulate_whatsapp_inbound(tenantId, payload, current_user)
    return success_response("Mock WhatsApp inbound message processed successfully.", data)


@router.post("/tenants/{tenantId}/whatsapp/send-test")
async def whatsapp_send_test(
    tenantId: str,
    payload: WhatsAppOutboundRequest,
    current_user: dict = Depends(get_current_business_user),
):
    data = await send_owner_whatsapp_test(tenantId, payload, current_user)
    return success_response("WhatsApp test message processed successfully.", data)


@router.get("/whatsapp/bridge/tenants")
async def whatsapp_bridge_tenants(
    x_bizxus_bridge_key: str = Header(default="", alias="X-BizXus-Bridge-Key"),
):
    data = await list_bridge_tenants(x_bizxus_bridge_key)
    return success_response("WhatsApp bridge tenants fetched successfully.", data)


@router.post("/whatsapp/bridge/status")
async def whatsapp_bridge_status(
    payload: WhatsAppBridgeStatusRequest,
    x_bizxus_bridge_token: str = Header(default="", alias="X-BizXus-Bridge-Token"),
):
    data = await process_bridge_status(payload, x_bizxus_bridge_token)
    return success_response("WhatsApp bridge status updated successfully.", data)


@router.post("/whatsapp/bridge/inbound")
async def whatsapp_bridge_inbound(
    payload: WhatsAppBridgeInboundRequest,
    x_bizxus_bridge_token: str = Header(default="", alias="X-BizXus-Bridge-Token"),
):
    data = await process_bridge_inbound(payload, x_bizxus_bridge_token)
    return success_response("WhatsApp bridge inbound message processed successfully.", data)
