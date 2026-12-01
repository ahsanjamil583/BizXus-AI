"""Commit cart, transaction and inventory as one majority-acknowledged unit."""

import inspect

from fastapi import HTTPException
from pymongo import ReadPreference
from pymongo.errors import DuplicateKeyError, OperationFailure
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern


async def atomic_checkout(db, callback):
    try:
        starter = db.client.start_session()
        session = await starter if inspect.isawaitable(starter) else starter
        async with session:
            # Concurrent first orders for a tenant can both upsert its daily sequence.
            # Recent MongoDB versions can report that race as a plain duplicate key.
            for attempt in range(3):
                try:
                    return await session.with_transaction(
                        callback,
                        read_concern=ReadConcern("snapshot"),
                        write_concern=WriteConcern("majority"),
                        read_preference=ReadPreference.PRIMARY,
                    )
                except DuplicateKeyError:
                    if attempt == 2:
                        raise
    except OperationFailure as exc:
        if exc.code == 20:
            raise HTTPException(503, "Order checkout requires a MongoDB replica set or a sharded cluster.") from exc
        raise

