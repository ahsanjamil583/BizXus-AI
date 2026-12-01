"""Loopback-only endpoint for disposable Mongo integration tests."""

import os
from urllib.parse import urlsplit


def local_test_mongo_uri():
    uri = os.environ.get("BIZXUS_TEST_MONGODB_URI", "mongodb://127.0.0.1:27017")
    parsed = urlsplit(uri)
    if parsed.scheme != "mongodb" or parsed.hostname not in {"127.0.0.1", "localhost"} or parsed.username or parsed.password or parsed.path not in {"", "/"}:
        raise RuntimeError("Only a loopback MongoDB server without an existing database is allowed for these tests.")
    return uri

