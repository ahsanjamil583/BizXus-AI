# Centralized Atlas and cross-device setup

This change keeps the existing MongoDB Atlas connection, `bizxus_ai` database, business collections, and tenant authorization model. It does not create a replacement production database or migrate production records. Your private `backend/.env` is not edited by this change.

## Problems corrected

1. The original Compose file always set `MONGODB_URI=mongodb://mongo:27017`, overriding the working Atlas URI in `backend/.env`. It also always started a local database and published port 27017. Cloud Compose now preserves the private environment file and starts no Mongo container. Local Mongo is an explicit, unexposed override.
2. Missing/placeholder development JWT keys generated a different temporary key in each backend process. Accounts could share Mongo while tokens and signed upload links failed between instances. `MULTI_INSTANCE_MODE=true` now requires a configured private key and remote database; every instance must use the same key and algorithm. No existing key was changed.
3. Mongo connection failures were logged and startup continued with database-backed features unavailable. Startup now fails with a credential-safe actionable error, uses a configurable Atlas-friendly connection timeout, and never switches to another database.
4. Uploads and Chroma vectors were local to a computer. GridFS now provides shared uploads through the existing Mongo connection. Chroma can use one configurable HTTP service; Mongo-backed knowledge retrieval also works when a local/shared vector index is absent or unavailable. Source hashes prevent another instance quoting a stale vector excerpt after a Mongo content update.
5. The Docker frontend embedded a localhost API address. It now defaults to the existing same-origin `/api/v1` reverse proxy. The Vite development proxy target is configurable too.
6. A marketplace tab loaded results on mount/filter changes only. It now refreshes when the window regains focus and has an explicit refresh button. Marketplace HTTP responses use `Cache-Control: no-store`.

The marketplace already queried the centralized database correctly. Its existing requirements remain: `status=active`, `websiteStatus=published`, `settings.publicVisibility=true`, and the `customer_portal` module enabled. Business creation alone does not satisfy publication: owners request publication and the existing admin approval workflow controls release. This fix does not bypass that workflow or make private/draft businesses public.

## Configure both computers

Keep each computer's existing private Atlas URI. Both URIs must identify the same cluster and both backend environments must select:

```dotenv
MONGODB_DB_NAME=bizxus_ai
MULTI_INSTANCE_MODE=true
JWT_ALGORITHM=HS256
UPLOAD_STORAGE_PROVIDER=auto
```

Set `JWT_SECRET_KEY` to the **same existing private value** on both computers. If the current value is missing/a published placeholder, generate one once in your own terminal:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Store that value privately in both backend environments. Do not generate a separate value on each computer, commit it, or paste it into chat. Configuring/changing a key invalidates sessions signed with the previous key; sign in again afterward. The application refuses multi-instance startup until this is configured. Database credentials are not changed by this step.

Each computer must already be permitted by Atlas Network Access and use a database user authorized for the intended database. Add only the required client/server IP addresses; a public `0.0.0.0/0` allowlist is not needed for this design. Keep the database URI and any existing TLS options intact.

From each computer's `backend` directory, run the read-only check:

```powershell
python scripts/check_shared_database.py
```

Expected fields: `connected=true`, `database=bizxus_ai`, `remoteDatabase=true`, `multiInstanceMode=true`, and `sharedSigningConfigured=true`. Compare `databaseTarget` on both computers. It fingerprints only the configured host/database identity, excluding credentials. Equivalent cluster connection strings written with different seed hosts can produce different fingerprints; verify the Atlas target privately if needed. The signing boolean confirms a suitable key exists, not that two keys are equal.

This command opens two connections and pings them. It does not seed, update, or delete business records. It prints no URI or key.

## Run locally against Atlas

On each computer, start its own backend:

```powershell
cd backend
python -m uvicorn app.main:app --reload --port 8000
```

In a separate terminal:

```powershell
cd frontend
npm.cmd run dev
```

Use `frontend/.env` settings:

```dotenv
VITE_API_BASE_URL=/api/v1
API_PROXY_TARGET=http://127.0.0.1:8000
```

Each browser talks to its own local API, and both APIs talk to the same Atlas database. The computers do not need to reach each other's development servers for platform data sharing. If both frontends instead use one hosted API, set `VITE_API_BASE_URL` to that API's HTTPS `/api/v1` URL and allow the exact frontend origins in backend `CORS_ORIGINS`.

For production, use same-origin reverse proxying or reachable HTTPS addresses. Set `FRONTEND_BASE_URL`, `BACKEND_PUBLIC_URL`, and any bridge public URL to their actual public addresses. Never use a visitor's localhost as a production API/receipt/bridge URL.

## Docker

Default cloud mode reads the existing `backend/.env`, forces shared-instance validation, and starts only the backend and frontend:

```powershell
docker compose up --build
```

There is no cloud-mode Mongo container or published Mongo port. Compose no longer overrides `MONGODB_URI` or `MONGODB_DB_NAME`. Set the secure shared JWT configuration first. The frontend uses its same-origin Nginx API proxy.

For intentional isolated local development instead:

```powershell
docker compose -f docker-compose.yml -f docker-compose.local.yml up --build
```

The local override selects Mongo on the private Compose network and disables shared-instance validation. It does not publish the database port. This mode intentionally does not share Atlas data. Do not use it when testing cross-device Atlas synchronization. Existing local volumes are not deleted by this change.

## Shared files and vectors

`UPLOAD_STORAGE_PROVIDER=auto` selects GridFS for Atlas/remote MongoDB or multi-instance mode, and disk for standalone local MongoDB. `gridfs` and `local` can also be selected explicitly. GridFS uses the same configured database, adding standard `uploads.files` and `uploads.chunks` collections when a new file is stored. Existing business documents and relative upload URLs keep their shape.

New item images, payment proofs, and knowledge upload originals are therefore readable through either backend. Private proofs and original knowledge documents require short-lived path-scoped signed links. Knowledge-owner API responses supply these links only after the existing tenant access checks. Editing document metadata cannot change its server-owned storage identity or redirect deletion to another tenant's file.

Old files already on disk are still available on their original backend. They do not become shared merely because Atlas is connected. On the computer holding those originals, inspect a filesystem-only migration plan:

```powershell
cd backend
python scripts/migrate_uploads_to_gridfs.py
```

Only when you explicitly choose to copy those files into the configured database, run:

```powershell
python scripts/migrate_uploads_to_gridfs.py --apply
```

The apply operation writes file copies to GridFS, skips filenames already present, preserves relative URLs, and leaves local originals and business records unchanged. It is not run automatically. Run one migration operator at a time. Existing hardcoded absolute URLs pointing at an inaccessible host still need to be replaced with reachable URLs or the files reuploaded; this change does not rewrite production records.

Alternatively, select `UPLOAD_STORAGE_PROVIDER=local` and mount the same durable shared filesystem at `LOCAL_UPLOAD_DIR` on every API host. Independent local folders or separate Docker named volumes are not shared storage.

For shared semantic vectors, configure the same service on every backend:

```dotenv
CHROMA_MODE=http
CHROMA_HOST=your-reachable-vector-host
CHROMA_PORT=443
CHROMA_SSL=true
CHROMA_AUTH_TOKEN=your-private-proxy-token
```

Keep the token private and use an authenticated TLS proxy/private network for the vector service. HTTP client configuration is implemented and unit-tested; this change does not provision an external Chroma server. Configure the same embedding provider/model on all instances, then reindex through the existing owner knowledge-base UI if required. Do not mix embedding spaces in an existing collection.

`CHROMA_MODE=persistent` remains supported. Each backend has its own local vector cache; MongoDB text provides keyword retrieval across devices, with current tenant/activity/content checks. Keyword retrieval is not equivalent to shared semantic indexing. Vector failures are logged and represented by `embeddingProvider=keyword-only`, so the core business write is not made dependent on another computer's local index. Docker persists its local vector cache across container replacement.

WhatsApp account/integration metadata is in MongoDB, but Baileys device credentials remain in the bridge's private authentication directory. Run one authoritative bridge/session per tenant and configure reachable bridge/API URLs. Do not run two processes against the same linked-device credentials or copy active session files between computers. Sharing Atlas does not centralize a physical WhatsApp session. No bridge code or paired session was changed by this fix.

## Two-computer acceptance check

Use new, explicitly identified test accounts/businesses and follow the existing publication approval workflow. Never alter a real business to test visibility.

1. Run the read-only configuration check on both computers; verify the database target and shared signing settings.
2. Register Owner A on computer A and Owner B on computer B. Create a new test business under each account.
3. Confirm a new draft business is hidden from customer discovery.
4. Complete each business's formation requirements, request publication, and have an administrator approve it. Keep public visibility and the customer portal enabled.
5. Log in as a customer on either computer. Open the Businesses tab and click **Refresh marketplace**, or return focus to the window. Both approved businesses should appear. Search/filter by their names and cities.
6. Update A's description/product price on A, then refresh on B. Repeat B to A. Upload an image on one computer and open the product on the other.
7. Place a test order from one backend and verify its owner sees it through the other backend. Only use COD/test methods; do not initiate a real payment for a connectivity check.
8. Sign in with the same account through each backend. For JWT portability, a token obtained from A must authorize that same user's permitted requests through B; no token should authorize another owner's private tenant/items/orders/documents.
9. Hide/unpublish one test business using its owner/admin workflow and verify it disappears from discovery on both devices after refresh.

This is refresh-based discovery, not a new WebSocket subscription system. Centralized data does not make every record public: owners see their tenants, customers see their own orders and public businesses, and administrators retain their existing privileges.

## Automated verification

New two-process integration tests start real independent Uvicorn processes with different upload/vector directories, a shared signing key, and a uniquely named disposable database. They register owners through HTTP, create businesses in both directions, exercise search/visibility, cross-instance login and refresh tokens, products, carts/orders, file delivery, private grants, stale vector content, and unauthorized tenant access. Publication/customer identity are isolated fixtures, so these tests do not send OTP email or bypass production approval. Test database names respect Atlas's short-name limit.

Local Mongo test commands from `backend` (the environment changes apply only to this terminal):

```powershell
$env:MONGODB_URI='mongodb://127.0.0.1:27017'
$env:MULTI_INSTANCE_MODE='false'
$env:RUN_MONGO_TESTS='1'
$env:RUN_CROSS_INSTANCE_TESTS='1'
python -m unittest discover -s tests -p 'test_*.py'
```

Do not use that terminal to start the Atlas application afterward; close it or remove the temporary environment overrides first.

The two-process test module accepts a separately configured private `CROSS_INSTANCE_TEST_URI` when explicitly testing Atlas. It creates and drops only its own `bizxus_xinst_test_*` database; it never selects `bizxus_ai` for writes. The test database user must have permission to create/index/drop that disposable database. No production URI or secret is hardcoded in the tests.

Verification results for this implementation are recorded in `shared-atlas-verification.md`.
