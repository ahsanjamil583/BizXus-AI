"""Opt-in copy of existing local uploads; keeps URLs and originals unchanged.

Default is a filesystem-only dry run. --apply explicitly writes copies to the
configured Mongo database. Does not update or delete existing business records.
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings
from app.db.mongodb import close_mongo_connection, connect_to_mongo
from app.services import upload_store


def upload_files(root: Path):
    root = root.resolve()
    for kind in ("items", "payment-proofs", "knowledge-base"):
        for path in (root / kind).rglob("*"):
            if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root):
                yield path, path.relative_to(root).as_posix()


async def main(apply: bool) -> None:
    files = list(upload_files(Path(settings.local_upload_dir)))
    result = {"mode": "apply" if apply else "dry-run", "files": len(files), "bytes": sum(path.stat().st_size for path, _ in files)}
    if apply:
        await connect_to_mongo()
        try:
            upload_store.settings = settings.model_copy(update={"upload_storage_provider": "gridfs"})
            bucket = upload_store.upload_bucket()
            copied = skipped = 0
            for path, file_id in files:
                if await bucket.find({"filename": file_id}).to_list(length=1):
                    skipped += 1
                    continue
                await upload_store.store_upload_bytes(file_id, await asyncio.to_thread(path.read_bytes))
                copied += 1
            result.update(copied=copied, alreadyPresent=skipped)
        finally:
            await close_mongo_connection()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Explicitly copy local uploads into the configured MongoDB GridFS")
    args = parser.parse_args()
    asyncio.run(main(args.apply))
