# BIZXUS AI - start here

Updated: **20 November 2026**, Asia/Karachi.

This is the short entry point requested for the next chat. The maintained project
context is [full-context.md](full-context.md); the detailed conversation summary is
[chat-summary.md](chat-summary.md).

Read the **Current state and handoff - 17 November 2026** section of full-context.md
first. It overrides conflicting September material preserved later in that file.
Then read chat-summary.md for the chronology, exact user preferences, completed fixes,
authorization boundaries, evidence, and outstanding limitations.

Essential facts:

- Latest follow-up: WhatsApp cart/order correction on November 20. Saved basket state
  controls cart confirmations and checkout; conservative typo matching, recent product
  references, labelled delivery details and native explicit order confirmation are now
  implemented. Long chats use the latest 50 messages. Trusted summaries/payment links
  are kept complete; voice replies send tappable links as text too. See
  `docs/whatsapp-ordering-fix.md` for scope, safeguards and verification limits.
  Fresh November 20 checks: 30 new ordering tests passed; full backend 865 run,
  863 passed, two cross-instance tests skipped; bridge 30/30 passed. No existing Atlas
  records were edited or contacts messaged. Real-phone ordering remains unverified by
  the agent; restart backend/bridge to load changes. No commit or push was performed.

- Existing React/Vite + FastAPI multi-tenant project; application data remains on Atlas.
- Local MONGODB_URI intentionally uses a standard remote Atlas connection string with
  TLS after SRV/TXT DNS failures. It is not a localhost fallback.
- Backend startup can take about a minute. Wait for startup complete and verify health.
- Admin uses /login, email bizxusai@gmail.com. An explicitly authorized password reset
  to DEFAULT_ADMIN_PASSWORD was completed and hash-verified. Read its value privately;
  do not reproduce it here. A final successful admin UI login has not been confirmed.
- Customer checkout is COD + Stripe Test only; Stripe opens in the same tab.
- Private storefront preview remains authenticated, read-only and approval-preserving.
- Show more/less: owner and marketplace product grids use three-row batches; owner
  orders/payments use six-record batches; public menu uses four-row batches.
- Storefront header includes Back to BIZXUS with a destination based on available auth.
- Profile editing is now implemented for owners, customers and admins. Owners have
  separate personal/business settings; published identity changes require admin review.
  See `docs/profile-settings.md` for the implementation and newly executed checks.
- Real SMTP delivery remains unverified; email changes require real email verification
  and refuse demo delivery. No existing Atlas records were modified for this feature.
- Cashier COD Collections is implemented at `/cashier/cod-collections`. Owners must
  explicitly enable **Collect COD cash** under Cashier & POS; existing cashiers are
  not granted it automatically. Partial/full handovers use the existing payment ledger
  and durable submission references. See `docs/cashier-cod-collections.md`.
- WhatsApp voice notes now use backend Whisper, the existing tenant assistant and
  OGG/Opus voice replies. Only voice-related ZIP code was adapted; live calls and the
  archive's standalone chatbot were excluded. See `docs/whatsapp-voice-integration.md`.
  New checks: 24 bridge tests passed; backend 835 run/833 passed/two skipped. Synthetic
  English/Urdu provider checks passed; actual WhatsApp phone playback remains unverified.
  Restart the bridge/backend to load changes. Existing private configuration and Atlas
  records were not modified. November 17 results below remain historical.

## Codebase analysis - 1 December 2026 (read-only, no application code changed)

Source of truth is `D:\comsats\fyp\BizxusAI\fyp-bizxus-main`. It has **no `.git`**.
`C:\Users\ahsan\Desktop\latest-bizxus\fyp-bizxus-main` is a *different, older* Git
checkout (`main` @ `94376a76`, 26 Nov 2026, 22 modified + 2 untracked). D: is strictly
ahead: it alone contains `feature_access.py`, `atomic_checkout.py`,
`chat_checkout_service.py`, `marketplace_ai_service.py`, `customer_cart_store.py`,
`knowledge_visibility.py`, `shopping_presentation_service.py`, `shopping_references.py`,
`BusinessSetupGuide.jsx`, `CustomerMarketplaceChatPage.jsx`, `PHASE2_IMPLEMENTATION.md`
and `.github/workflows/customer-ai-verification.yml`. Do not work from the Desktop copy.
There is no `CLAUDE.md`/`AGENTS.md`; this file is the agent handoff.

### Verified by execution on 1 December 2026

- Backend suite, no live DB (`pytest tests`): **825 passed, 9 failed, 177 skipped**.
- Backend suite with loopback Mongo (`RUN_MONGO_TESTS=1`, standalone mongod, excluding
  `tests/test_inventory_mongo_regressions.py`): **901 passed, 13 failed, 87 skipped**.
- Frontend `node --test tests/*.test.mjs`: **35/35 passed**. `npm run build`: **passed**.
- WhatsApp bridge `npm run check` + `npm test`: **30/30 passed**.
- `python -m compileall app tests scripts`: passed.
- Live backend on `127.0.0.1:8000` answers `/api/v1/health` with mongodb connected
  (Atlas, db `bizxus_ai`) and chroma connected. It was not modified. No Atlas writes were
  made; `RUN_MONGO_TESTS` was never set for the one test file that uses the real Atlas URI.

### Confirmed problems (evidence, not hypotheses)

1. **8 stale tests fail and would break `ci.yml`.** Not environment-specific: reproduced
   with `MONGODB_URI=mongodb://localhost:27017` and under the `unittest` runner CI uses.
   - `tests/test_phase41_order_messages.py::WhatsAppReachabilityTests` (5 tests) and
     `tests/test_phase22_whatsapp_agent.py::BridgeTenantDiscoveryTests` (2 tests):
     production code now calls `ensure_tenant_module_enabled`
     (`app/services/order_message_service.py:166`, `app/services/whatsapp_service.py:686`),
     which resolves `get_database` through `app/core/module_guard.py:11`. The tests patch
     `get_database` only on the *service* module, so the real one raises
     "MongoDB connection has not been initialized."
   - `tests/test_phase36_data_integrity.py::DuplicateItemTests::test_duplicate_insert_becomes_a_409_with_guidance`:
     the test's `Payload` stub lacks `customFields`, which `app/services/item_service.py:389`
     now reads. Raises `AttributeError` instead of the expected 409.
2. **1 further failure is an artifact of the local `.env` only.**
   `tests/test_audit_regressions.py::AuditRegressionTests::test_private_upload_requires_a_valid_grant`
   fails here because the Atlas URI makes `settings.effective_upload_storage_provider`
   resolve to `gridfs` (`app/core/config.py:354-358`), so `upload_store.upload_bucket()`
   needs a live DB. It passes with a local `MONGODB_URI`, and passes in CI (no `.env`).
3. **`npm run lint` fails: 1 ESLint error.**
   `frontend/src/features/dashboard/BusinessSetupGuide.jsx:92:88` -
   `react/no-unescaped-entities`. `ci.yml`'s frontend job only builds, so main CI is
   unaffected, but `customer-ai-verification.yml` runs lint and would fail. Plus 129 warnings.
4. **Cart/chat checkout cannot work on a standalone MongoDB.** `app/db/atomic_checkout.py:30-32`
   turns `OperationFailure` code 20 into `503 "Order checkout requires a MongoDB replica
   set or a sharded cluster."` The 4 extra failures under loopback Mongo are all this. Atlas
   satisfies it; a local standalone mongod does not. Playwright suites therefore need the
   replica set that `customer-ai-verification.yml` starts in Docker.

### Documentation discrepancies

- This file's earlier "full backend 865 run, 863 passed, two cross-instance tests skipped"
  is historical. The tree now collects ~1011 tests and 9 fail.
- `PHASE2_IMPLEMENTATION.md` says "Existing frontend Node unit suite: 19 passed"; it is now 35.
- `docs/architecture.md` says vector RAG is incomplete. Still accurate in effect:
  `OPENAI_API_KEY` is empty, so `app/services/rag_embedding_service.py:54-80` always
  returns the 384-dim `local-hash-v1` character-n-gram hash vector. "Vector" retrieval is
  lexical, not semantic. Setting `OPENAI_API_KEY` later changes embedding dimensionality
  (1536) against collections built at 384 - re-index per tenant, or Chroma rejects the
  query and `rag_vector_service.py:194-196` silently falls back to Mongo keyword search.
- README Phase 41 does not mention that WhatsApp order confirmations now additionally
  require the `whatsapp_agent` module, which `app/core/feature_access.py:8` leaves
  **disabled by default** (`EXPLICIT_ENABLE_MODULES`). `ai_calling` in that set is dead -
  no such module is seeded.
- README and docs call the owner assistant an "Owner AI assistant";
  `app/services/owner_agent_service.py` contains **no LLM call at all** - it is fully
  rule-based (`_build_owner_reply`).

### Durable architecture facts

- Entry points: `backend/app/main.py:49` (`create_app`), lifespan `:26-46` (connect,
  `create_indexes`, seed admin/modules/categories, optional report scheduler + Stripe
  reconciler); routers `backend/app/api/v1/router.py:41-77`;
  frontend `frontend/src/app/router.jsx:82`.
- Backend config reads **`backend/.env` only** (`app/core/config.py:222`). The root `.env`
  is for docker-compose. Active providers here: Groq set, OpenAI empty, Stripe test keys
  set, SMTP set, `WHATSAPP_PROVIDER=baileys`, JazzCash/Easypaisa `simulator`,
  `SMS_PROVIDER=mock`.
- Three customer AI surfaces, three different pipelines:
  - Marketplace (`/customer/chat/messages`) -> `ai_chat_service.py:444` ->
    `marketplace_ai_service.run_marketplace_discovery`. `tenant=None`. **Read-only**: no
    cart or order writes (`marketplace_ai_service.py:807` only reads carts for a guidance
    line). No module gate and no AI budget cap, because there is no tenant to charge.
  - Business (`/customer/businesses/{slug}/chat/messages`) -> `ai_chat_service.py:504` ->
    `orchestrator_agent.run_customer_agent`. Gated by `ai_chat`
    (`shopping_context_service.py:95`) and `ensure_tenant_ai_budget` (`:524`). Holds a
    5-minute `shoppingLease` and requires a matching `contextRevision`.
  - Public website (`/public/businesses/{slug}/chat/messages`) -> `ai_chat_service.py:704`
    -> same orchestrator. Gated by `website_builder` + `ai_chat`. **No lease and no
    revision check** - plain `update_one`. Double-apply is still prevented by the atomic
    proposal claim at `ai_chat_service.py:222-259`.
- **Saved history is not the context used.** `load_conversation_messages` keeps the newest
  50 (`ai_chat_service.py:111-116`); `sanitize_customer_messages`
  (`app/services/knowledge_visibility.py:125`) drops AI turns whose cited knowledge is now
  private, withdrawn or unverifiable; business chat then filters to
  `contextRevision == context.revision` (`:573-577`) and marketplace to the same (`:456`);
  `build_llm_messages` finally sends only the **last 6** (`app/ai/agents/tools.py:1191`).
  Changing focus or comparison bumps the revision and so discards earlier turns.
- Provider order is OpenAI -> Groq -> deterministic `rule_based_fallback`
  (`app/ai/agents/tools.py:1463-1469`), `temperature=0.2`. With no OpenAI key the first
  hop always returns `None`. Price and availability questions bypass the LLM entirely and
  are answered from the live catalog (`tools.py:1453-1454`, source `live_catalog`).
- **The model never writes.** `orchestrator_agent._run_basket_step:235` proposes; only an
  affirmative answer to the previous turn's question reaches `execute_basket_actions`.
  Real checkout is explicit HTTP (`app/services/chat_checkout_service.py`); the review id
  *is* the transaction `_id`, so a replay returns the existing order.
- Duplicate-order defences: unique active cart per (customer, tenant) and unique
  `cartCheckout.cartId` (`app/db/indexes.py:167-174`); 90-second fingerprint claim
  (`app/services/smart_order_service.py:156`); draft claim
  (`customer_portal_service.py:790`); unique `(transactionId, event, channel)` for
  confirmations and unique Stripe `eventId` (`indexes.py:139,159`).
- Tenant visibility: `MARKETPLACE_TENANT_QUERY` requires
  `status=active` + `websiteStatus=published` + `settings.publicVisibility` +
  `enabledModuleCodes:customer_portal` (`customer_portal_common_service.py:7-12`), but
  public website and public chat require only the first three plus the `website_builder`
  module (`ai_chat_service.py:191-203`). A business can therefore be reachable on its
  storefront yet absent from the marketplace. Registration leaves `status=draft`; only
  admin approval sets active+published and forces `publicVisibility=True`
  (`app/services/admin_service.py:108-157`).
- Token storage differs by role: business/cashier/admin tokens in `sessionStorage`,
  customer tokens in `localStorage`; the axios interceptor picks by URL prefix
  `/customer/` (`frontend/src/services/apiClient.js:37-46`).

### Not verified / open

- Admin UI login, real SMTP delivery, live WhatsApp phone send and receive, a real Stripe
  redirect, any Playwright browser suite (needs a loopback replica set; the local mongod
  is standalone), and `ruff check` (ruff is not installed in `backend/.venv`).
- `whatsapp-bridge/.env` and `.baileys_auth` exist only in the Desktop copy, so the bridge
  in this folder is unconfigured and unpaired. The bridge is not running (port 3005 closed).
- `REPORT_SCHEDULER_ENABLED` is unset, so the daily report loop is off here.

Suggested instruction for the new chat:

> Read context.md, the November 17 current-state section of full-context.md, and
> chat-summary.md. Inspect the current code when needed. Preserve the completed work,
> do not expose secrets or modify real Atlas records without authorization, and ask
> me what I want to work on next.
