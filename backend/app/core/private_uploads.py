import hashlib
import hmac
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response

from app.core.config import settings
from app.core.object_ids import serialize_document
from app.services.upload_store import read_shared_upload


def _signature(path: str, expires: int) -> str:
    return hmac.new(settings.signing_key.encode(), f"proof:{path}:{expires}".encode(), hashlib.sha256).hexdigest()


def signed_upload_url(path: str) -> str:
    expires = int(time.time()) + 600
    return f"{path}?expires={expires}&grant={_signature(path, expires)}"


def payment_record_view(record: dict | None) -> dict | None:
    if record is None:
        return None
    result = serialize_document(record)
    path = urlsplit(result.get("screenshotUrl") or "").path
    prefix = f"/uploads/payment-proofs/{record.get('tenantId')}/"
    if path.startswith("/uploads/payment-proofs/"):
        if not path.startswith(prefix) or ".." in path or "\\" in path:
            result["screenshotUrl"] = ""
        else:
            expires = int(time.time()) + 600
            result["screenshotUrl"] = f"{path}?expires={expires}&grant={_signature(path, expires)}"
    return result


class ProtectedUploads(StaticFiles):
    async def get_response(self, path: str, scope):
        base = Path(self.directory).resolve()
        resolved = (base / path).resolve()
        try:
            relative = resolved.relative_to(base)
        except ValueError:
            raise HTTPException(status_code=404) from None
        private = relative.parts and relative.parts[0].lower() in {"payment-proofs", "knowledge-base"}
        if private:
            query = parse_qs(scope.get("query_string", b"").decode())
            raw_expiry = query.get("expires", [""])[0]
            grant = query.get("grant", [""])[0]
            expires = int(raw_expiry) if raw_expiry.isdigit() and len(raw_expiry) <= 12 else 0
            now = int(time.time())
            canonical = "/uploads/" + relative.as_posix()
            if not (now < expires <= now + 600 and re.fullmatch(r"[a-f0-9]{64}", grant) and hmac.compare_digest(grant, _signature(canonical, expires))):
                raise HTTPException(status_code=403, detail="Open the private upload from your signed-in account.")
        shared = await read_shared_upload(relative.as_posix())
        if shared is not None:
            data, content_type = shared
            response = Response(content=data, media_type=content_type)
        else:
            response = await super().get_response(path, scope)
        if private:
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response


def customer_payment_result(data: dict) -> dict:
    from app.core.public_views import customer_order_view
    result = dict(data)
    if isinstance(result.get("transaction"), dict):
        result["transaction"] = customer_order_view(result["transaction"])
    if isinstance(result.get("payment"), dict):
        # The same strip the other two customer-facing serializers use. Keeping a
        # separate, shorter list here is how ownerDecisionNotes and the verification
        # actor ids kept reaching the customer after the other two were fixed.
        from app.services.payment_service import _customer_safe_payment_record

        result["payment"] = _customer_safe_payment_record(result["payment"])
    return result
