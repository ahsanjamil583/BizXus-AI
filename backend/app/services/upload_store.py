"""Local disk or shared GridFS, using the business database and stable upload URLs."""
import asyncio
import mimetypes
from pathlib import Path, PurePosixPath

from fastapi import HTTPException
from gridfs.errors import NoFile
from motor.motor_asyncio import AsyncIOMotorGridFSBucket

from app.core.config import settings
from app.db.mongodb import get_database


def local_upload_path(file_id: str) -> Path:
    raw = PurePosixPath(file_id)
    if raw.is_absolute() or ".." in raw.parts or "\\" in file_id or not raw.parts:
        raise HTTPException(status_code=404, detail="Upload not found.")
    root = Path(settings.local_upload_dir).resolve()
    target = (root / file_id).resolve()
    if not target.is_relative_to(root):
        raise HTTPException(status_code=404, detail="Upload not found.")
    return target


def upload_bucket():
    return AsyncIOMotorGridFSBucket(get_database(), bucket_name="uploads")


async def store_upload_bytes(file_id: str, data: bytes, content_type: str | None = None) -> dict:
    target = local_upload_path(file_id)
    provider = settings.effective_upload_storage_provider
    if provider == "gridfs":
        await upload_bucket().upload_from_stream(
            file_id, data,
            metadata={"contentType": content_type or mimetypes.guess_type(file_id)[0] or "application/octet-stream"},
        )
    else:
        def write():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        await asyncio.to_thread(write)
    return {"provider": provider, "fileId": file_id, "url": f"/uploads/{file_id}", "sizeBytes": len(data)}


async def read_shared_upload(file_id: str) -> tuple[bytes, str] | None:
    local_upload_path(file_id)
    if settings.effective_upload_storage_provider != "gridfs":
        return None
    try:
        stream = await upload_bucket().open_download_stream_by_name(file_id)
    except NoFile:
        return None  # Old disk files remain readable on their original server.
    try:
        return await stream.read(), (stream.metadata or {}).get("contentType") or "application/octet-stream"
    finally:
        stream.close()


async def delete_stored_upload(storage: dict) -> None:
    file_id = storage.get("fileId")
    if not file_id:
        return
    target = local_upload_path(file_id)
    if storage.get("provider") == "gridfs" or settings.effective_upload_storage_provider == "gridfs":
        bucket = upload_bucket()
        async for entry in bucket.find({"filename": file_id}):
            await bucket.delete(entry._id)
    if storage.get("provider") != "gridfs":
        await asyncio.to_thread(target.unlink, missing_ok=True)
