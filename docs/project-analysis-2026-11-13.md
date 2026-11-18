# BizXusAI project analysis

Review date: 13 November 2026. Scope: the supplied workspace, its application code, configuration, tests, and documentation. No application source was changed during this review.

## Assessment

BizXusAI is a substantial multi-tenant business platform with working domain logic and a large regression suite. Its strongest foundation is the shared catalog/customer/transaction model, used across the public website, customer portal, cashier workspace, imports, and AI channels.

It is a credible FYP implementation with considerably more scope than its root version labels suggest. It still needs stabilization before use with real customer data and payments. The immediate issues are two React hook-order violations, unauthenticated access to original knowledge uploads, incompatible embedding fallback behavior, and incomplete chat checkout. Passing the production build does not establish that those flows work.

This is a broad architecture and implementation review, with focused executable checks. It is not a claim that every line or every possible user journey has been exhaustively verified. Live payment-provider acceptance, WhatsApp pairing, external message delivery, browser visual behavior, accessibility, and production load were not tested.

## Repository scale

Counts exclude installed dependencies and generated artifacts. Line counts include comments and blank lines.

| Area | Files | Lines | Purpose |
| --- | ---: | ---: | --- |
| `backend/app` Python | 160 | 31,054 | API, domain services, integrations, AI |
| `backend/tests` Python | 41 | 9,038 | 40 test modules plus package initializer |
| `frontend/src` JS/JSX/CSS | 145 | 37,006 | Public, owner, customer, admin, cashier UI |
| `whatsapp-bridge/src` JavaScript | 4 | 893 | Linked-device service and grant tests |

The backend contains 218 HTTP route decorators across its API modules. This counts route declarations, including aliases; it does not mean 218 independent product features. Across `app`, `tests`, and `scripts`, all 212 Python files parsed successfully.

The supplied folder has no `.git` directory, so commit provenance and a Git-based change baseline could not be established. The existing `BUG-AUDIT.md` refers to an older commit and is useful history, not current verification.

## Architecture and technology

The main application is a modular monolith, accompanied by a separate Node WhatsApp bridge.

```mermaid
flowchart LR
  UI[React browser application] --> API[FastAPI /api/v1]
  API --> Services[Business services and AI orchestration]
  Services --> Mongo[(MongoDB)]
  Services --> Chroma[(Local persistent Chroma)]
  Services --> Files[Local uploads]
  Services --> LLM[OpenAI / Groq]
  Services --> Payments[Payment providers]
  Services --> Email[SMTP / SMS adapters]
  WA[WhatsApp linked device] <--> Bridge[Node / Baileys bridge]
  Bridge <--> API
```

The frontend uses React 19, Vite 7, React Router 7, Tailwind 3, Axios, React Hook Form, Joi, Framer Motion, and Lucide. TanStack Query is configured globally, although many inspected screens manage server state through effects and local state instead.

The backend uses FastAPI, Pydantic 2, Motor, PyJWT, bcrypt, HTTPX, Chroma, OpenPyXL, pypdf, and python-docx. Business logic mostly lives in services rather than route functions. MongoDB documents are accessed directly; the `models` package is not an ODM layer. Pydantic request schemas provide boundary validation.

Chroma is an embedded persistent store. The presence of `CHROMA_HOST` and `CHROMA_PORT` settings does not mean the current client connects to a separate Chroma server: `app/ai/rag/chroma_client.py` constructs `chromadb.PersistentClient`.

The Node bridge uses Baileys companion-device sessions, one session per tenant, with discovery through the backend or explicit configuration. Its dependency is a pinned release candidate. The active router includes the bridge routes; the old Meta webhook URLs return 404 in the current test suite. Older Meta integration documents should therefore be read as historical material rather than proof of an active deployment path.

Important entry points:

- `backend/app/main.py`: application creation, middleware, startup, index creation, seeding, scheduler lifecycle.
- `backend/app/api/v1/router.py`: API module registration.
- `backend/app/core/security.py`: JWTs, active-user checks, session revocation version, role dependencies.
- `backend/app/db/indexes.py`: database uniqueness, query indexes, TTL retention.
- `frontend/src/app/router.jsx`: user-facing routes and lazy-loaded screens.
- `frontend/src/app/providers.jsx`: authentication, customer, tenant, module, query providers.
- `whatsapp-bridge/src/index.js`: device sessions, inbound relay, outbound polling, pairing pages.

## Product model and implemented features

| Workspace or subsystem | Implementation present | Practical boundary |
| --- | --- | --- |
| Platform administration | Users, businesses, categories, modules, payments, reports | Admin notifications route is a placeholder |
| Business owner | Multiple businesses, profile, modules, custom fields, catalog, CRM, transactions, analytics | Some screens are very large and currently have lint defects |
| Website builder | Branding/content settings, public business pages, catalog, contact/request/chat pages | Application-hosted pages; no complete custom-domain hosting system was established |
| Customer portal | Marketplace, business browsing, variant-aware cart, orders, payments, notifications, profile | Separate customer authentication state |
| Cashier | Owner-managed staff logins, counter orders, receipts | Separate account type and tenant-derived authorization |
| Imports | Catalog import and historical order-sheet import | Historical transactions share the main transaction model |
| Knowledge base | Text and document uploads, extraction, chunking, indexing, retrieval testing | Original uploads currently lack access protection |
| Customer AI | Intent/rule planning, catalog matching, RAG, basket actions, drafts, language handling | Chat-only guest/delivery checkout remains incomplete |
| Owner AI | Business insight/report tools and conversation history | Separate owner-side service and usage metric |
| WhatsApp | Multi-tenant bridge tokens, signed pairing grants, heartbeat status, inbound relay, outbound queue | Requires a paired external bridge; mock mode does not deliver |
| Payments | COD/manual records, proof review, Stripe, JazzCash/Easypaisa provider abstractions, mock OTP | Live settlement was not externally validated |
| Reports and notifications | Daily snapshots, scheduler, email/WhatsApp delivery, receipts | Recovery after failed delivery claims needs work |
| FYP tooling | Launch wizard, deployment readiness, QA, submission traceability/evidence | Self-reported readiness has a Chroma false-positive condition |

This is generalized beyond retail products: transactions support `order`, `quote_request`, `booking_request`, and `inquiry`. Business categories primarily supply configuration and suggested modules rather than requiring separate collections per industry. A booking request is not evidence of a complete calendar, resource allocation, or appointment-conflict engine.

## Data ownership and access

The central relationships are:

```text
users -> tenants.ownerUserId
tenants -> tenant_modules / custom fields / items / customers / transactions
customer user -> profile / carts / transactions / conversations
transaction -> payment_records / inventory_movements / receipts / delivery records
tenant -> knowledge_documents -> tenant-specific Chroma collection
tenant -> whatsapp_integrations -> messages and bridge state
```

Owner services commonly parse the tenant ID and call `get_owned_tenant_or_403`. Platform administrators receive an explicit ownership bypass. Customer orders are queried by `customerUserId`; cashier authorization takes the tenant from the authenticated cashier account.

These are meaningful server-side controls. Frontend route guards only control navigation; they do not replace backend authorization. Tenant isolation nevertheless remains a convention enforced across service methods, so new features require negative cross-tenant tests. There is no database-wide row-level security layer automatically enforcing it.

The index definitions protect identities, tenant slugs, module assignments, transaction-related identifiers, and message delivery claims. Sensitive rate-limit groups use shared Mongo counters, while ordinary dashboard traffic has an in-memory per-process limit. Unique-index creation failures are raised rather than silently ignored.

## Main workflows

Business onboarding creates/configures a tenant, applies category/module settings, builds its catalog and website, then publishes it. The launch/readiness screens summarize these settings.

A customer discovers a published business, chooses catalog items and variants, and checks out. The backend loads current item data, reconstructs authoritative transaction lines and totals, validates fulfillment, records the transaction, and reserves stock. Completion deducts reserved stock; cancellation and applicable refund paths restore it. Inventory uses compare-and-swap item updates, a persisted operation claim, and compensating rollback rather than a Mongo transaction spanning all collections.

Cashier and imported orders enter the same transaction system with source tags. Historical imports and counter sales intentionally do not send the online order confirmations. This is a sensible separation of recording history from initiating new customer communication.

Customer AI resolves the correct basket identity, classifies the message, retrieves live catalog and tenant knowledge, plans actions, applies confirmed actions, builds a response, and stores conversation state. The implementation is an explicit pipeline of functions and rule-based planning with LLM response generation. Names such as `rag_agent` and `order_agent` in trace events do not imply independently deployed agents.

The LLM response path tries OpenAI, then Groq, then a rule-based response. Retrieval happens earlier in the pipeline, which matters: a Chroma exception can stop the turn before the response fallback is reached.

Payment initiation reads the outstanding balance from the server-side order and writes a payment attempt. Gateway callbacks and Stripe webhooks verify their evidence and bind settlement to the intended record. The shared synchronization function derives transaction payment status from payment records. Receipt and confirmation sending are best effort, so a dead SMTP service should not destroy an already-created order.

## Verification performed

Environment: Windows PowerShell, Python 3.14.3, Node 24.15.0, npm 11.12.1. CI and Docker target Python 3.12 and Node 22, so this review does not establish identical behavior on those target runtimes. Installed versions of FastAPI, Pydantic, Motor, Chroma, HTTPX, PyJWT, and bcrypt matched their declared pins.

| Check | Result |
| --- | --- |
| Python syntax across application/tests/scripts | 212 files, zero syntax errors |
| `python -m ruff check app tests scripts` | Failed: 428 findings under the configured rules |
| `python -m unittest discover -s tests -p "test_*.py"` | 752 tests: 741 passed, one failed, ten skipped |
| Opt-in Mongo regression module with `RUN_MONGO_TESTS=1` | All ten previously skipped tests passed |
| Frontend dependency installation | Completed from lockfile with install scripts disabled |
| `npm run build` | Passed, 2,366 modules transformed |
| `npm run lint` | Failed: four errors and 153 warnings |
| Bridge pairing-grant tests | Five passed |
| Bridge entry point and tenant loader syntax checks | Passed |
| Anonymous request to a synthetic knowledge upload | HTTP 200 without credentials |
| Chroma mixed-dimension probe | Rejected 1,536-dimensional query against 384-dimensional collection |
| Checkout detail extraction probes | Address, city, name, and phone examples returned no fields |
| Urdu-script local embedding probe | All-zero embedding |
| Configured existing-admin seed probe | One lookup, zero account updates |

The Mongo integration tests use uniquely named disposable audit databases and delete only those databases in teardown. They covered concurrent reservations, duplicate lines, rollback, refunds preserving other reservations, variant stock, outbound claims, scheduled report claims, scheduler owner lookup, and report date filtering. Application business records were not used for these tests.

Some error logs in the unit run were deliberately triggered mocked failures. They are not additional test failures. The actual failing case was `AsyncAuditTests.test_existing_seed_admin_is_never_overwritten`: with no local `.env`, the seed function correctly returns before querying because its required admin settings are blank. The test does not populate those settings but insists the query ran. Its fixture needs correction; the configured probe did not reproduce an admin overwrite.

## Findings and priorities

### 1. High: conditional React hooks can crash two owner pages

Evidence: `frontend/src/features/customers/CustomersPage.jsx:231` and `frontend/src/features/dashboard/LaunchWizardPage.jsx:197` call `useMemo` after conditional returns. ESLint reports `react-hooks/rules-of-hooks` for both.

When a component transitions between a branch that returns early and a branch that calls the hook, its hook order changes. Loading a tenant or changing module state can expose this. Move hooks above every early return, or use a plain calculation where memoization is unnecessary. Add a component test that exercises the relevant transition.

The other two frontend lint errors are unescaped quotation marks at `ModuleMarketplace.jsx:522`. They are lower-impact lint failures. The 153 warnings include unused code and incomplete effect dependencies; they require inspection rather than automatic dependency insertion.

### 2. High: original knowledge uploads have public bearer URLs

Evidence: `backend/app/services/knowledge_base_service.py:224` stores originals under `/uploads/knowledge-base/...`. `backend/app/core/private_uploads.py:42` applies its grant check only to `payment-proofs` and otherwise delegates to public static serving.

A synthetic request through that same static handler returned HTTP 200 without authorization. The random filename reduces guessing but provides no expiration, ownership check, or protection after a URL leaks. Disabling a knowledge document does not make its original file private.

Decide whether these source files are owner-only or intentionally publishable. For owner-only files, keep them outside the public mount and serve them through an authorized download endpoint or short-lived scoped grants. RAG visibility should be a separate setting from permission to download the original source.

### 3. High: embedding fallback can break indexing and chat

Evidence: `rag_embedding_service.py:12` fixes local embeddings at 384 dimensions, while the hosted request returns the provider's vector unchanged. `rag_vector_service.py` writes both into the same `tenant_{id}` collection. There is no collection version tied to provider/model/dimension.

Switching embedding configuration, or a hosted request falling back during an outage, can therefore produce incompatible vectors. The local Chroma probe raised `InvalidArgumentError: Collection expecting embedding with dimension of 384, got 1536`. The 1,536-dimensional vector was synthetic; no external embedding request was made for this probe.

Choose one embedding space per index generation, persist its identity, and rebuild into a new collection when it changes. Equal dimensions alone are insufficient if two models have different vector spaces. Use a lexical-only retrieval fallback during provider/vector failure instead of mixing local vectors into a hosted index.

### 4. High product gap: delivery and guest basket checkout cannot collect all required chat fields

Evidence: `actions.py:1197` requires delivery address/city and guest name/phone, but `extract_checkout_details` at line 1385 only writes fulfillment and payment choices. Example messages supplying those other details returned `{}` in direct probes.

The basket can repeatedly ask for details that free text cannot fill. Structured forms and the legacy draft-order UI provide other paths, so this is specifically a chat-only basket checkout gap, not proof that all website checkout is broken.

Prefer a clearly linked structured checkout form, or implement explicit field collection with validation and confirmation. This corresponds to the older audit's open AI-09 issue and remains present.

### 5. Medium/high: two competing AI order surfaces remain

Evidence: `orchestrator_agent.py:570` builds a draft order independently of the pending basket confirmation. The frontend still renders `BusinessAiDraftOrderSummary`; the customer sidebar shows it when draft lines exist and basket lines do not. Draft confirmation creates a transaction through `confirm_customer_draft_order`.

A user can see a cart proposal and a separately confirmable order draft for the same intent. This does require a deliberate confirmation; it is not evidence of an unauthorized silent order. It does create inconsistent semantics and a route to duplicate intent across two flows. Choose a single authoritative basket/checkout model and make drafts feed it. This is the older audit's open AI-10 issue.

### 6. Medium: conversations load their first 50 messages forever

Evidence: `ai_chat_service.py:60` sorts `createdAt` ascending and then applies `limit(50)`. Once a conversation exceeds that limit, both restoration and the agent's recent-context input continue using the oldest window. The LLM helper then selects the last six entries of that stale window.

Fetch the newest bounded window with a deterministic timestamp/ID ordering, then reverse it for display and prompting. Provide separate pagination if the UI needs older history.

### 7. Medium/high operational risk: financial writes lack an order-wide concurrency claim

Evidence: `payment_service.py:1105` and `:1185` read a payment summary, validate an amount, then insert a record. No order-wide lock or atomic ledger reservation spans the check and insertion in these functions.

Two overlapping authorized requests can both observe the same allowance. For example, two refund requests may each pass a paid-balance check before either inserts. This is a code-level concurrency finding; a concurrent live-provider settlement test was not performed. Per-record callback idempotency does not establish order-wide accounting consistency.

Use an atomic order-level financial operation claim or a transactional ledger, and test parallel manual payments, refunds, proof approvals, and callbacks across different providers. Distinguish recording a refund from actually issuing a provider refund.

### 8. Medium: carts use read/modify/replace without version checks

Evidence: `customer_portal_service.py` modifies a loaded `items` array and replaces it; `CartBasket._write_lines` also replaces the full array without an expected version. The active-cart index in `db/indexes.py:160` is not unique.

Separate simultaneous cart operations can overwrite each other, and competing first writes can create multiple active carts. The proposal-claim guard protects one confirmation, not every write from every tab/channel. Add a cart version with compare-and-swap retries and a suitable unique partial index for one active customer/tenant cart.

### 9. Medium: failed message delivery has no complete recovery mechanism

Evidence: `order_message_service.py:317` claims a unique delivery row before sending. A failed attempt remains claimed/failed and later attempts lose the same uniqueness race. This prevents duplicate attempts, but it is not an exactly-once delivery guarantee.

Separately, `whatsapp_outbound_service.py:26` changes a message from `queued` to `sending`; its claim query never reclaims stale `sending` rows. A bridge crash between claim and acknowledgement can strand the message.

Add leased delivery claims, attempt counts, retry scheduling, reconciliation, and an explicit replay policy. Handle the ambiguity where the provider delivered a message but the acknowledgement was lost. Describe the current behavior as deduplicated best-effort delivery.

### 10. Medium: indexing is repeated on the chat request path

Evidence: `tools.py:787` calls `index_tenant_profile_for_rag` before every retrieval. That function always upserts its document and generates/writes vectors. `rag_vector_service.py:80` deletes existing document vectors before inserting replacements.

Unchanged profile content incurs embedding and storage work on each turn. Synchronous Chroma operations also execute inside async service functions, which can occupy the event loop. Concurrent delete/upsert operations create avoidable windows of missing or stale profile vectors.

Index on content changes using a content hash and a background worker. Offload blocking vector work and retain a stable readable index while building replacements.

### 11. Medium: local retrieval loses Urdu script

Evidence: `_normalize_text` in `rag_embedding_service.py` strips everything outside `[a-z0-9\s]`; lexical query tokenization uses the same ASCII family. A probe with Urdu-script text produced an all-zero local embedding.

English and Roman Urdu matching can still work. Urdu-script retrieval is a separate limitation and should not be described as covered merely because response language handling exists. Use Unicode-aware tokenization and an appropriate multilingual embedding strategy with retrieval-quality fixtures.

### 12. Medium: analytics day boundaries disagree with report boundaries

Evidence: `analytics_service.py:19` starts the day at UTC midnight, and its `$dateToString` grouping omits a timezone. `reporting_service.py` deliberately uses the business/report timezone, defaulting to Asia/Karachi.

At 02:00 in Karachi, a local same-day order belongs to the previous UTC date. Dashboard daily figures and the daily report can disagree. Share timezone-aware date-range helpers. Also define whether `grossRevenue` means non-cancelled order value or received money: the inspected analytics calculation includes unpaid orders, so it should not be presented as cash collected.

### 13. Medium: readiness can pass a disconnected Chroma store

Evidence: `system_validation_service.py:166` reports pass when Chroma is connected **or** its mode equals `persistent`. The client reports persistent mode even when its heartbeat fails.

An unavailable store can therefore appear green. Require a successful probe for the relevant readiness assertion, and test the disconnected persistent-store case. Keep basic process liveness separate from dependency readiness.

### 14. Medium: Docker needs deployment-specific corrections

Evidence: `docker-compose.yml:44` builds the frontend with `http://localhost:8000/api/v1`. For a remote visitor, localhost identifies the visitor's computer. Nginx already exposes an `/api/` proxy, so a relative `/api/v1` build URL is the natural deployment option.

Compose persists uploads and logs but not the embedded Chroma directory. Recreating the backend container can lose the vector index while Mongo retains knowledge records. Add a Chroma volume or a durable external vector service and a tested rebuild path.

The compose file also publishes unauthenticated MongoDB to the host, has no service health checks, and does not include the WhatsApp bridge. It is suitable as local scaffolding, not a finished production deployment. Restrict database exposure, define readiness/startup checks, and deploy/persist the bridge separately or add it explicitly.

### 15. Medium: customer session recovery is less robust than owner session recovery

Evidence: `CustomerContext.jsx:14` and `:18` use unguarded `JSON.parse` during provider initialization. A malformed saved user/profile value throws before any screen renders. The owner context already catches this case.

The API refresh-failure handler also removes customer storage keys without updating CustomerContext state. Router navigation shows the login page, but the mounted context can still consider the old token authenticated. Unify session storage and React state transitions; clear tenant/module state when the associated business session ends.

Customer refresh tokens persist in localStorage, while owner tokens use sessionStorage. Both are JavaScript-readable, so token theft through any future XSS remains an architectural consideration. No XSS exploit was established in this review.

### 16. Medium: CI does not cover the checks that caught current defects

The backend CI invokes Ruff and unittest. The configured Ruff check currently fails with 428 findings; the existing-admin fixture also fails without configured seed settings. Of the Ruff findings, 287 are the `datetime.UTC` modernization rule and 56 concern import ordering. The total is not a count of runtime bugs: the import-row closure warnings, for example, need context because the helper is immediately called inside its loop. Frontend CI runs build without lint, so the two hook-order violations can pass its current frontend job. Bridge CI checks syntax but does not execute its five pairing-grant tests. There is no declared frontend component/E2E test suite, and the real Mongo tests are opt-in with no Mongo service configured in CI.

Correct the fixture, run frontend `npm run check`, run bridge tests, and add a disposable Mongo service for integration checks. Add a small number of meaningful browser/component tests around authentication and the primary purchase flow.

### 17. Lower priority: complexity and documentation drift

`payment_service.py` is 2,684 lines; basket actions are 1,617; AI tools are 1,387. Several owner screens exceed 1,000 lines. The bridge entry point owns most of that service's behavior. These sizes make it easy to fix one path while missing another.

Split by behavior: payment ledger/reconciliation, checkout initiation, callback settlement, receipts, wallet OTP; catalog form/table/import; bridge session/pairing/outbound delivery. Preserve the shared primitives and public contracts while doing so.

The root README still identifies the package as Phase 32, backend settings report `0.32.0`, and some architecture text says vector retrieval is incomplete even though the current implementation contains it. Bridge health/root-page descriptions are also older than the privacy-restricted implementation. Keep one current capability/status document and clearly label historical phase plans.

The production build includes a roughly 1.47 MB logo PNG and 143 KB CSS before compression. Lazy route splitting is present and useful, but these assets deserve optimization, particularly for mobile connections. No measured browser performance budget or accessibility assessment was established.

## Security strengths already present

- Active-user lookup and session-version checks apply beyond merely validating a JWT signature.
- Logout revokes prior sessions through an incremented session version.
- Production rejects public/short JWT secrets, low bcrypt rounds, fixed demo OTP mode, and mock OTP wallet mode.
- Development without a suitable JWT secret uses an ephemeral process key instead of signing with a published placeholder.
- Public conversations use opaque tokens instead of exposing a walkable ObjectId as their credential.
- Cashier routes use a separate role dependency and account-derived tenant.
- Customer/public serializers explicitly remove several internal fields and stock details.
- Payment-proof uploads use short-lived scoped grants and private/no-store responses.
- Bridge pairing grants are tenant-scoped, time-limited, HMAC-signed, and tested.
- Upload code limits streamed file sizes, and document extraction is moved to a thread in the knowledge-upload path.
- Inventory claims and compare-and-swap operations have real Mongo concurrency coverage.

These strengths reduce concrete risks. They do not establish that every route has the same protection; the original-knowledge-upload exception illustrates why per-surface verification still matters.

## Recommended repair sequence

1. Restore trustworthy checks: fix both hook violations, the seed-test fixture, and remaining lint errors; make CI run the relevant checks.
2. Protect original knowledge files and define their publication policy.
3. Stabilize embedding/index identity, lexical failure fallback, and conversation history windows.
4. Choose one AI basket/checkout flow and complete structured collection of required fields.
5. Add cart versioning and order-wide financial concurrency tests/claims.
6. Implement recovery for stale inventory/workflow claims and failed/stranded message deliveries.
7. Align analytics timezones and clarify booked value versus received money.
8. Correct Docker API URLs, persistent storage, database exposure, bridge deployment, and readiness assertions.
9. Refactor the largest services/screens after behavior is protected, then optimize assets and verify browser accessibility/performance.

Keep the modular monolith for this stage. A rewrite or a microservice migration would increase moving parts while leaving the specific correctness problems unresolved.

## Boundaries of this review

No real payment was initiated or refunded. No customer email, SMS, or WhatsApp message was intentionally sent. No demo data was seeded. Mongo integration checks operated only in their disposable test databases. The source audit did not require reading real credentials; the workspace had example environment files rather than a configured backend `.env`.

Frontend dependencies and production output were generated for validation. Local Python tests also generated ignored cache/data/log artifacts. A separate temporary Chroma probe directory was cleaned up after its process released Windows file handles. The only authored project artifact from this review is this report.

Ruff was installed in the available Python environment to execute the configured backend lint check. No external vulnerability audit, provider documentation validation, or production deployment acceptance is implied by the local checks above.
