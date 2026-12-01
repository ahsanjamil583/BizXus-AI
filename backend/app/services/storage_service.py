from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile, status

from app.core.config import settings
from app.services.upload_store import store_upload_bytes

ALLOWED_IMAGE_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


async def store_profile_image(directory: str, file: UploadFile) -> dict:
    """Validate actual raster contents and re-encode; never trust a MIME header alone."""
    import asyncio
    import io
    import warnings

    from PIL import Image, UnidentifiedImageError

    if file.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(422, "Only JPG, PNG, WEBP and GIF images are allowed.")
    data = await file.read(5 * 1024 * 1024 + 1)
    if not data or len(data) > 5 * 1024 * 1024:
        raise HTTPException(422, "Choose a nonempty image of 5MB or smaller.")

    def sanitize():
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(data)) as source:
                    if source.format not in {"JPEG", "PNG", "WEBP", "GIF"} or source.width * source.height > 16_000_000:
                        raise ValueError("Unsupported image dimensions or format")
                    source.load()
                    image = source.convert("RGBA")
                    image.info.clear()
                    image.thumbnail((1024, 1024))
                    output = io.BytesIO()
                    image.save(output, "PNG")
                    return output.getvalue()
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
            raise HTTPException(422, "Choose a valid image up to 16 megapixels.") from exc

    clean = await asyncio.to_thread(sanitize)
    stored = await store_upload_bytes(f"{directory}/{uuid4().hex}.png", clean, "image/png")
    return {key: stored[key] for key in ("provider", "fileId", "url")}


async def _store_shared_image(directory: str, extension: str, file: UploadFile) -> dict:
    data = bytearray()
    while chunk := await file.read(1024 * 1024):
        data.extend(chunk)
        if len(data) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Image must be 5MB or smaller.")
    stored = await store_upload_bytes(f"{directory}/{uuid4().hex}{extension}", bytes(data), file.content_type)
    return {key: stored[key] for key in ("provider", "fileId", "url")}


async def store_item_image(tenant_id: str, item_id: str, file: UploadFile) -> dict:
    extension = ALLOWED_IMAGE_TYPES.get(file.content_type or "")
    if not extension:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Only JPG, PNG, WEBP, and GIF images are allowed.")

    if settings.effective_upload_storage_provider == "gridfs":
        return await _store_shared_image(f"items/{tenant_id}/{item_id}", extension, file)
    base_dir = Path(settings.local_upload_dir).resolve()
    item_dir = base_dir / "items" / tenant_id / item_id
    item_dir.mkdir(parents=True, exist_ok=True)

    file_name = f"{uuid4().hex}{extension}"
    destination = item_dir / file_name
    size = 0
    with destination.open("wb") as output:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > 5 * 1024 * 1024:
                destination.unlink(missing_ok=True)
                raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Image must be 5MB or smaller.")
            output.write(chunk)

    relative_path = f"items/{tenant_id}/{item_id}/{file_name}"
    return {
        "provider": "local",
        "fileId": relative_path,
        "url": f"/uploads/{relative_path}",
    }


async def store_payment_proof_image(tenant_id: str, transaction_id: str, file: UploadFile) -> dict:
    extension = ALLOWED_IMAGE_TYPES.get(file.content_type or "")
    if not extension:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Only JPG, PNG, WEBP, and GIF proof images are allowed.")

    if settings.effective_upload_storage_provider == "gridfs":
        return await _store_shared_image(f"payment-proofs/{tenant_id}/{transaction_id}", extension, file)
    base_dir = Path(settings.local_upload_dir).resolve()
    proof_dir = base_dir / "payment-proofs" / tenant_id / transaction_id
    proof_dir.mkdir(parents=True, exist_ok=True)

    file_name = f"{uuid4().hex}{extension}"
    destination = proof_dir / file_name
    size = 0
    with destination.open("wb") as output:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > 5 * 1024 * 1024:
                destination.unlink(missing_ok=True)
                raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Payment proof image must be 5MB or smaller.")
            output.write(chunk)

    relative_path = f"payment-proofs/{tenant_id}/{transaction_id}/{file_name}"
    return {
        "provider": "local",
        "fileId": relative_path,
        "url": f"/uploads/{relative_path}",
    }
