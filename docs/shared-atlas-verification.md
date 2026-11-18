# Shared Atlas implementation verification

Date: 14 November 2026. Runtime: Windows, Python 3.14.3, Node 24.15.0. The actual Atlas URI and existing private `.env` values were not edited or printed.

## Executed checks

| Check | Actual result |
| --- | --- |
| Read-only diagnostic against configured Atlas `bizxus_ai` | Passed: two independent client connections pinged successfully; database reported `bizxus_ai` |
| New shared-configuration/security unit module | 12 tests passed |
| Two independent Uvicorn processes against disposable local Mongo database | Both integration tests passed |
| Full backend discovery with `RUN_MONGO_TESTS=1` and `RUN_CROSS_INSTANCE_TESTS=1`, local Mongo | **766 tests passed**, zero failures/skips, 32.604 seconds |
| Two independent Uvicorn processes against the configured Atlas cluster, using a new disposable database | **Both integration tests passed**, 132.018 seconds; database dropped successfully during cleanup |
| Frontend `npm run build` | Passed, 2,366 modules transformed |
| ESLint on changed marketplace component and Vite config | Passed, no errors or warnings |
| Ruff on upload-store/Mongo modules, new tests, and new scripts | Passed |
| Python AST parsing across application/tests/scripts | 217 files passed |
| Cloud Compose configuration validation | `docker compose config --quiet` passed |
| Local Compose override validation | `docker compose -f docker-compose.yml -f docker-compose.local.yml config --quiet` passed |
| Existing-upload migration dry run | Passed; zero existing local files found in the configured directory; no database writes |

The first full regression run exposed the previously known configured-admin fixture problem: the test expected an admin lookup without supplying the settings needed to reach it. The fixture now explicitly supplies test settings to verify that multiple backend starts never overwrite an existing configured admin. Application seeding behavior was not changed. The final full regression run passed.

The first Atlas attempt rejected an overly long disposable database name before running scenarios. The test now uses the shorter `bizxus_xinst_test_*` prefix to respect Atlas's 38-byte naming limit. The corrected Atlas run passed, including cleanup. There was no fallback to the production database.

## Integration scenarios covered

- Register Owner A through Backend A and Owner B through Backend B using real HTTP requests.
- Create Business A through A and Business B through B; retrieve both through the other backend using their respective owners' tokens.
- Log each owner in through the opposite backend; refresh an A-issued refresh token through B.
- Verify new draft businesses are absent from marketplace results.
- Set publication fixtures only in the disposable database; verify both active/public/published businesses appear through both backends.
- Exercise name search and case-insensitive city filtering; verify `Cache-Control: no-store`.
- Update business details and product prices through A and retrieve current values through B.
- Add a product to a customer cart through A, place its order through B, and read it through A as both customer and owner; validate authoritative total calculation.
- Reject another owner's tenant reads, updates, private item/order listings, and private knowledge document reads.
- Verify inactive, unpublished, and visibility-disabled businesses disappear from discovery; an inactive product cannot be retrieved publicly.
- Upload an image through A and retrieve identical bytes through B despite completely separate upload directories.
- Upload a knowledge original through A and retrieve it through B using a scoped signed link; reject unsigned and tenant-tampered links.
- Retrieve shared Mongo knowledge through B without A's local vector index.
- Build B's vector index, change the source content through A, and verify B quotes the latest Mongo content rather than a stale vector excerpt.
- Reject metadata-based storage identity replacement and delete the original through the other backend; verify the file is no longer served.

The tests use customer/publication fixtures in their own temporary database to avoid external OTP delivery and changes to production approval policy. They do not simulate real payment settlement or send real customer messages. Both API processes use distinct local vector/upload directories and a shared test signing key. The Atlas test uses shared-instance validation with an independently generated test key; no real signing key is required or changed.

## Production-data boundary

Only the read-only connection diagnostic selected `bizxus_ai`. HTTP write scenarios selected a new randomly named test database on the same cluster. Test cleanup asserts the database-name prefix and rejects `bizxus_ai`; successful cleanup is part of the test result. Existing production business collections, schemas, indexes, and records were not migrated or deleted. The upload migration's `--apply` mode was not executed.

## Remaining configuration and verification boundaries

The current private environment reports `multiInstanceMode=false` and `sharedSigningConfigured=false`. Set the same private `JWT_SECRET_KEY` and `JWT_ALGORITHM` on both computers, then enable `MULTI_INSTANCE_MODE=true`. This is intentionally left to the operator rather than changing existing credentials. The cloud Compose configuration will reject startup until its required private signing key is configured.

Both real API processes ran on this computer. This verifies independent backend instances against the actual Atlas service, but it does not prove a second computer's Atlas IP permissions, environment values, firewall, or browser setup. Follow the two-computer acceptance steps in [shared-atlas-setup.md](shared-atlas-setup.md).

An external shared Chroma HTTP server was not provisioned or contacted; HTTP client construction was unit-tested. Missing/stale local vector behavior was exercised with real local Chroma stores against shared Mongo data. A live WhatsApp bridge was not paired or moved. Docker configuration was validated; container image builds/deployment were not executed. Project-wide pre-existing lint findings outside the changed surfaces were not represented as resolved.

## Files changed

| Area | Files |
| --- | --- |
| Database/shared policy | `backend/app/core/config.py`, `backend/app/db/mongodb.py`, `backend/.env.example` |
| Shared uploads/private access | `backend/app/services/upload_store.py` (new), `backend/app/services/storage_service.py`, `backend/app/core/private_uploads.py`, `backend/app/services/knowledge_base_service.py` |
| Vector configuration/current shared knowledge | `backend/app/ai/rag/chroma_client.py`, `backend/app/services/rag_vector_service.py`, `backend/app/services/system_validation_service.py` |
| Marketplace freshness | `backend/app/core/middleware.py`, `frontend/src/features/customer/CustomerMarketplace.jsx` |
| Frontend connectivity | `frontend/vite.config.js`, `frontend/.env.example`, `frontend/Dockerfile` |
| Docker modes | `docker-compose.yml`, `docker-compose.local.yml` (new) |
| Operator tools | `backend/scripts/check_shared_database.py` (new), `backend/scripts/migrate_uploads_to_gridfs.py` (new) |
| Tests | `backend/tests/test_shared_configuration.py` (new), `backend/tests/test_cross_instance_mongo.py` (new), configured-admin fixture in `backend/tests/test_audit_regressions.py` |
| Instructions/evidence | `README.md`, `backend/README.md`, `docs/shared-atlas-setup.md` (new), this verification record (new) |
