# COD and Stripe test payments

Implemented in the existing FastAPI/React payment architecture on 14 November 2026. No existing Atlas business/order/payment records or private environment values were edited. No real-money payment was initiated.

## Findings and implementation

The project already created Stripe Checkout sessions, maintained payment records, verified webhook HMAC signatures, displayed receipts and orders, and protected customer/owner API routes. These foundations are reused.

The previous implementation had important gaps:

- Customer payment availability included wallet demos and bank transfer. Historical order snapshots could continue offering retired methods.
- Stripe live keys were accepted. The provider described some live sessions as test transactions.
- Reconciliation filled missing identity metadata instead of requiring the provider response to match the stored payment attempt.
- Settlement could substitute a missing amount, cap an incorrect payment amount, or create a paid record when no matching attempt existed.
- Duplicate event claims existed, but an abandoned processing claim could remain stuck after a process crash. Expiry and asynchronous failure events were ignored.
- Simultaneous session creation could create multiple attempts. A timeout could lead to a new attempt instead of safely recovering the first one.
- Generic owner payment updates could manually approve Stripe. COD recording treated paid cash as a COD expectation rather than a collected payment.
- Public Stripe endpoints relied on an order ID without an additional order-specific capability.

The final behavior is:

1. Customer checkout supports only `cod` and `stripe_test`. Retired method codes are rejected by the backend, even if legacy settings enable them. Historical records/integration adapters remain available for reading; new customer wallet/OTP/proof flows are rejected.
2. Enabled methods appear normally. Disabled/unconfigured methods appear unavailable. COD remains independent of Stripe credentials. Owners retain per-business COD/Stripe enable settings.
3. Only `sk_test_...` or `rk_test_...` keys are accepted. A live/unknown key fails configuration validation. Runtime checks also reject live sessions and webhook events. Hosted Checkout is restricted to card payments in test mode.
4. One Stripe lifecycle serves signed-in checkout and guest storefront checkout, through existing service entry points and the existing Stripe provider.
5. Each attempt stores tenant, order, customer where applicable, exact amount/currency, provider, test environment, session/payment-intent references, timestamps, and verification information.
6. MongoDB order leases serialize session creation and settlement across instances. Stripe idempotency keys are tied to the persisted attempt. A session-creation timeout retains that attempt so retry recovers the same Stripe operation.
7. Existing open sessions are retrieved from Stripe before reuse. A still-processing payment cannot be replaced. An expired session permits a fresh attempt. A changed balance while an existing checkout remains open requires reconciliation/expiry rather than silently charging the old balance.
8. Every settlement retrieves the session under the platform's configured test API key. Exact session, tenant, order, attempt, customer binding, environment, mode, amount and currency must match. No metadata or paid amount is invented. No orphan paid record is created.
9. Webhooks verify the raw body signature and timestamp. Only supported platform test Checkout events are processed. Event leases recover after crashes; duplicate and out-of-order events do not duplicate or downgrade a verified payment.
10. Failed/expired attempts do not become paid. A declined card or browser cancellation may leave Stripe's hosted session open and unpaid: returning to a cancellation URL does not itself establish a provider-side failure. The attempt remains pending until Stripe reports a terminal state or payment succeeds.
11. Customer **Check Stripe payment status** and owner **Sync Stripe** reconcile missed/delayed callbacks. Order details refresh every 10 seconds; the owner's Payments page refreshes payment data every 15 seconds without replacing unsaved settings.
12. Stripe records cannot be manually approved, and Stripe orders cannot be manually changed to paid through the generic owner transaction/payment controls. The dashboard labels verified Stripe payments **Paid (Test)** and pending attempts **Stripe pending (Test)**.
13. **Mark cash collected** is available for COD after order completion. The server verifies ownership, COD preference, order completion, outstanding balance and pending Stripe attempts. Collection is idempotent, requires no proof/reference/gateway credentials, and recovers if a process stops after the record write but before summary synchronization.
14. Payment and fulfillment status remain separate. Paying does not complete or deliver an order. Existing reservation, stock deduction/restoration, receipts and tracking are reused.
15. Guest order creation returns a one-hour, order-specific `paymentAccessToken`. Guest checkout sends it in the request body; it is never placed in a URL. Guest return reconciliation requires the exact unguessable Stripe session reference already associated with that order. Existing customer/business JWT settings and token storage remain unchanged.

The platform-level account simulates payments for separate tenants. This implementation does not send money to business owners or introduce Stripe Connect.

## Configuration

Set these privately in `backend/.env`; existing credentials were not overwritten:

| Variable | Purpose and source |
| --- | --- |
| `STRIPE_SECRET_KEY` | Stripe Dashboard test/sandbox API secret key. Must start with `sk_test_` or `rk_test_`; a restricted key needs Checkout Session read/write permissions. |
| `STRIPE_WEBHOOK_SECRET` | Signing secret from the running local Stripe CLI listener, or the corresponding test webhook endpoint. CLI and Dashboard endpoint secrets differ. |
| `STRIPE_CURRENCY=pkr` | Must match the order currency; no implicit currency conversion is performed. This project prices payments in two-decimal units, including PKR. |
| `FRONTEND_BASE_URL=http://localhost:5173` | Actual frontend origin used for safe return URLs. Override it for the isolated server described below. |
| `STRIPE_PUBLISHABLE_KEY` | Existing optional test publishable key. Hosted redirect Checkout does not require Stripe.js or a frontend secret. |

Get API keys from the [Stripe API keys dashboard](https://dashboard.stripe.com/test/apikeys) in the same test account/sandbox used by the CLI. Set signing secrets privately; never paste them in chat. Enable **Card payments (Stripe test)** and COD in each business's Payments settings. Existing businesses are not automatically modified.

For the ordinary application, a free local listener is:

```powershell
stripe login
stripe listen --events checkout.session.completed,checkout.session.async_payment_succeeded,checkout.session.async_payment_failed,checkout.session.expired --forward-to http://localhost:8000/api/v1/payments/stripe/webhook
```

Copy the displayed `whsec_...` into `STRIPE_WEBHOOK_SECRET` privately and restart the backend. The listener must stay running. No public callback URL or paid tunnel is needed when using the CLI. For a hosted webhook endpoint, Stripe requires a publicly reachable HTTPS URL.

An ordinary application test creates orders in that application's configured database. Use the isolated setup below to avoid your real business data.

## Isolated manual official-sandbox setup

This fixture uses the **real Stripe test API**, with a new LOCAL disposable database and synthetic accounts. It has no mock payment result endpoint. The database is deleted on normal server shutdown. Never deploy a test fixture app.

In a fresh backend PowerShell terminal, with local MongoDB running and the test key configured privately in `backend/.env`:

```powershell
cd C:\Users\ahsan\Desktop\latest-bizxus\fyp-bizxus-main\backend
$env:BIZXUS_PREVIEW_BROWSER_TEST='1'
$env:BIZXUS_STRIPE_SANDBOX_TEST='1'
$env:MONGODB_URI='mongodb://127.0.0.1:27017'
$env:MONGODB_DB_NAME='bizxus_preview_test_' + [guid]::NewGuid().ToString('N').Substring(0,16)
$env:MULTI_INSTANCE_MODE='false'
$env:APP_ENV='test'
$env:FRONTEND_BASE_URL='http://127.0.0.1:15189'
python -m uvicorn tests.stripe_sandbox_app:app --host 127.0.0.1 --port 18189
```

In another fresh frontend terminal:

```powershell
cd C:\Users\ahsan\Desktop\latest-bizxus\fyp-bizxus-main\frontend
$env:API_PROXY_TARGET='http://127.0.0.1:18189'
npm run dev -- --host 127.0.0.1 --port 15189 --strictPort
```

For this isolated server, forward the CLI to **18189**, not the Atlas-backed application:

```powershell
stripe listen --events checkout.session.completed,checkout.session.async_payment_succeeded,checkout.session.async_payment_failed,checkout.session.expired --forward-to http://127.0.0.1:18189/api/v1/payments/stripe/webhook
```

Set this listener's signing secret privately and restart the isolated backend if necessary. Use the same test account/sandbox as `STRIPE_SECRET_KEY`.

Synthetic accounts at `http://127.0.0.1:15189`:

- Customer: `preview-customer@example.com` at `/customer/login`.
- Business A owner: `preview-owner@example.com` at `/login`.
- Business B owner: `preview-other@example.com` at `/login`.
- Test-only password for these seeded users: `7!kRxZ9pL2wQv5sNd8`.

Manual verification:

1. As the customer, open Preview Workshop, add Preview Widget, and open Cart & Checkout. Only COD and Stripe (Test) should be present.
2. Select Stripe. Confirm that the hosted page is on Stripe's domain and the session is a test session.
3. Use official test card `4242 4242 4242 4242`, a future expiry and a test CVC. Never use real card details.
4. Confirm the CLI shows successful webhook forwarding. Customer tracking and the owner's Payments page should show **Paid (Test)** while fulfillment remains pending.
5. Repeat with another order, complete the payment and close the checkout tab before returning. Verify the owner still receives the paid update through the webhook.
6. Use official declined test card `4000 0000 0000 0002` for another order. It must not become paid. Cancel/retry checkout and verify the same open session can be reused.
7. Temporarily stop forwarding, make a test payment, then use **Check Stripe payment status** / **Sync Stripe**. Restart forwarding and verify the later duplicate event does not credit twice.
8. For COD, place an order without online payment. The order remains unpaid. In the owner Orders & Sales workflow, mark the order completed after delivery, then open Payments and click **Mark cash collected**. Confirm one cash record and zero online gateway calls for that order.
9. Sign in as the other owner and verify the first business's payments are inaccessible.

Close these fresh terminals afterward so local test environment overrides do not affect normal Atlas startup.

## Executed verification

| Check | Actual result |
| --- | --- |
| Focused real local MongoDB + ASGI HTTP integration with mocked Stripe network | **20 tests passed**, 29.183 seconds |
| Full backend regression, local Mongo and cross-instance tests enabled | **793 passed**, 78.862 seconds |
| Node payment policy and storefront preview utility tests | **10 passed** (4 payment policy + 6 preview) |
| Standalone headless Edge checkout walkthrough, mocked Stripe API/result | **1 passed**, 31.3 seconds test / 50.2 seconds total |
| Existing standalone owner/admin private-preview + publication browser regression | **1 passed**, 36.8 seconds test / 1.4 minutes total |
| Frontend production build | Passed, 2,371 modules, 22.63 seconds |
| Scoped frontend ESLint | 0 errors, 23 warnings in screen code and hook dependencies |
| New backend service/test/fixture Ruff checks | Passed |
| Modified backend runtime files, Ruff F checks | Passed |
| Actual Stripe API account lookup using configured test key | HTTP 200; read-only, no payment/session created |
| Official Stripe sandbox API + real hosted checkout + signed CLI webhooks, 15 November 2026 | **4 passed**, 4.6 minutes; success, decline/cancel, expiry, and browser-close-before-return |

The mocked tests cover correct totals, stock reservation, duplicate cart checkout, COD without keys, tenant/customer/cashier access, collection/reconciliation, retired-method rejection, real HTTP provider request construction through MockTransport, timeout recovery, simultaneous creation, missing/wrong metadata, wrong amount/currency/environment, invalid signatures, replay, failed/expired attempts, retry, delayed callbacks, stale/active event leases, legacy-attempt binding, guest capabilities, receipts, tracking, and owner isolation. The UI test closes the mock checkout before return and verifies a webhook update reaches the owner's open page and the customer's orders.

Mocks establish application behavior; they are not Stripe sandbox transactions. All automated writes used synthetic records in disposable local databases. An unrelated lint backlog was not represented as fixed.

Reproduce backend checks in a fresh `backend` terminal:

```powershell
$env:MONGODB_URI='mongodb://127.0.0.1:27017'
$env:MULTI_INSTANCE_MODE='false'
$env:RUN_MONGO_TESTS='1'
$env:RUN_CROSS_INSTANCE_TESTS='1'
python -m unittest discover -s tests -p 'test_*.py'
```

From `frontend`:

```powershell
npm ci
node --test tests/payment-method-policy.test.mjs tests/storefront-preview-paths.test.mjs
$env:PLAYWRIGHT_CHROMIUM_EXECUTABLE='C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
npx playwright test --config playwright.stripe.config.mjs
npx playwright test --config playwright.preview.config.mjs
npm run build
```

The Playwright fixtures use ports 18189/15189, mocked Stripe, and disposable local MongoDB; they refuse Atlas. Close the manual sandbox servers before running those fixtures. Other browser engines were not tested.

## Files modified

Backend runtime:

- `backend/app/core/config.py`
- `backend/app/integrations/payments/providers.py`
- `backend/app/services/stripe_checkout_service.py` (new)
- `backend/app/services/payment_service.py`
- `backend/app/services/customer_portal_service.py`
- `backend/app/services/public_website_service.py`
- `backend/app/services/transaction_service.py`
- `backend/app/api/v1/payment_routes.py`
- `backend/app/api/v1/public_website_routes.py`
- `backend/app/schemas/payment_schema.py`

Frontend:

- `frontend/src/components/payments/CustomerPaymentInstructions.jsx`
- `frontend/src/components/payments/PaymentStatusBadge.jsx`
- `frontend/src/components/payments/paymentMethods.js`
- `frontend/src/services/paymentApi.js`
- `frontend/src/services/paymentRedirect.js`
- `frontend/src/features/customer/CustomerCartPage.jsx`
- `frontend/src/features/customer/CustomerOrderDetailPage.jsx`
- `frontend/src/features/customer/CustomerOrdersPage.jsx`
- `frontend/src/features/dashboard/PaymentsPage.jsx`
- `frontend/src/features/dashboard/TransactionsPage.jsx`
- `frontend/src/features/public/PublicBusinessPage.jsx`
- `frontend/src/features/public/PublicItemPage.jsx`
- `frontend/src/features/public/publicWebsiteShared.jsx`

Tests and documentation:

- `backend/tests/test_stripe_checkout_integration.py` (new)
- `backend/tests/stripe_browser_app.py` (new, mocked Stripe fixture)
- `backend/tests/stripe_sandbox_app.py` (new, real test API manual fixture)
- `backend/tests/test_payment_gateways.py`
- `backend/tests/test_phase25_stock_payments.py`
- `backend/tests/test_phase39_mock_otp_payments.py`
- `frontend/playwright.stripe.config.mjs` (new)
- `frontend/playwright.stripe-sandbox.config.mjs` (new, opt-in official sandbox)
- `frontend/tests/stripe-sandbox/sandbox.spec.mjs` (new)
- `frontend/tests/stripe-sandbox/expiry.spec.mjs` (new)
- `frontend/tests/stripe-checkout/stripe.spec.mjs` (new)
- `frontend/tests/payment-method-policy.test.mjs` (new)
- This document (new)

Existing dependencies were sufficient; no new paid service, SDK subscription, Atlas/JWT configuration change, ZIP, credential replacement or historical-record deletion was introduced.

## Remaining limits

- Official sandbox verification completed on 15 November 2026 with real Stripe test Checkout Sessions and signed webhook deliveries. More complex scenarios such as duplicated/out-of-order delivery, wrong identity/amount/currency and crash recovery remain covered by the isolated mocked integration suite rather than fabricated live gateway outcomes.
- Without a running/configured webhook destination, closing Checkout cannot trigger an immediate local callback. Manual API-backed reconciliation remains available when the application is opened.
- MongoDB order/event leases are 90 seconds and reclaimable. Keep worker operations bounded; operationally investigate a payment flagged for reconciliation rather than overriding its status.
- An unexpected successful late payment against an already settled/cancelled order is flagged for review and rejected for additional credit. This project does not implement automatic Stripe refunds or production payout routing.
- Guest payment capability expires after one hour. The exact Stripe return session reference still permits reconciliation. A guest who loses both references cannot retrieve private payment information by guessing an order ID.
- Legacy paid records/receipts remain readable. An old pending attempt can be reconciled only if its stored session and original creator/order/tenant metadata can still be verified; missing identity is not fabricated.

Official references: [Checkout fulfillment](https://docs.stripe.com/checkout/fulfillment), [webhooks and local CLI forwarding](https://docs.stripe.com/webhooks), [test payment methods](https://docs.stripe.com/testing).


## Official sandbox verification completed ? 15 November 2026

The user configured the Stripe CLI listener to forward to the isolated server on port 18189. The new opt-in suite used the actual test key from the private backend environment, the real Stripe API and Stripe-hosted payment form. No provider responses or payment-success actions were mocked.

Final executed result: **4 passed (4.6 minutes)** in headless Microsoft Edge:

1. Created an official test Checkout Session, expired it through Stripe's supported API, verified a signed `checkout.session.expired` event was processed, and checked that the order remained unpaid.
2. Completed hosted Checkout with official test card `4242 4242 4242 4242`; verified the customer saw Paid (Test), the stored order/payment were paid, and the corresponding real webhook was processed.
3. Submitted official declined test card `4000 0000 0000 0002`; verified Stripe's decline message, no paid record, then cancelled through Stripe's Back link and verified the application remained unpaid.
4. Completed another official test-card payment while blocking the application return navigation, then closed the checkout tab. Verified that the real webhook alone settled the order/payment and the owner dashboard displayed Paid (Test).

The browser checks were adapted to Stripe's current iframe-based form and current field/button names. Early automation attempts failed on outdated selectors and response-body capture during navigation; those were test-harness failures. The final four checks above actually executed and passed. No application payment-success shortcut, challenge bypass or production runtime patch was used to make them pass.

The local fixture database was removed by the test teardown. Stripe retains the generated test-environment sessions/payments in its sandbox history. No real money moved, no existing Atlas records were modified, and no private credentials were printed or overwritten. The user's listener process was left running.

To repeat these actual-provider checks, configure the private test API key and the current CLI listener signing secret, keep the listener forwarding to 18189, and run from `frontend` with local MongoDB running and both fixture ports free:

```powershell
$env:BIZXUS_RUN_REAL_STRIPE_TESTS='1'
$env:PLAYWRIGHT_CHROMIUM_EXECUTABLE='C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
npx playwright test --config playwright.stripe-sandbox.config.mjs
```

This starts and stops its own isolated backend and Vite servers. The config refuses to run without the explicit opt-in, and the backend fixture refuses Atlas or live keys. The real-provider test files and config also passed scoped ESLint with zero errors/warnings.

For the ordinary application running its backend on port 8000, forward the CLI to `http://localhost:8000/api/v1/payments/stripe/webhook` instead of the fixture port. If the listener signing secret changes, set the new value privately in `STRIPE_WEBHOOK_SECRET` and restart that backend. Testing in the normal application creates test orders in its configured database; use the isolated fixture to keep those out of existing business data.


On 16 November 2026, the customer new-tab checkout adjustment was reverted at the user?s request. Stripe Checkout and order-payment retries again navigate in the same tab. Earlier payment verification and security fixes remain in place.


## Payment-return contention message fixed ? 16 November 2026

The customer order return page no longer treats the temporary order-update lock response as a failed payment. Confirmation uses up to four verification attempts, with one-, two- and four-second backoffs. During these attempts it displays ?Confirming your payment??. Each attempt also reads the authenticated order, allowing a completed webhook to resolve the page immediately. Verified paid data clears the confirmation/pending notice without a manual refresh. A redirect flag alone cannot produce a paid message, and COD paid data is not presented as a successful Stripe test payment.

If the bounded attempts are exhausted, the page shows ?Payment confirmation is pending? and enables the Check Stripe payment status button. Existing order polling can resolve this pending state when a delayed webhook completes. Invalid session/authorization errors remain actual errors. Stripe confirmation notices are separate from receipt/reorder errors, so a payment update does not erase unrelated failures. Navigation and unmount cancel the backoff and ignore stale verification results; React StrictMode remounts are handled. Stripe continues to navigate in the same tab.

Only frontend code and tests changed; backend leases, signatures, settlement rules and credentials were not changed. Files:

- `frontend/src/features/customer/CustomerOrderDetailPage.jsx`
- `frontend/src/utils/stripeConfirmation.js` (new)
- `frontend/tests/stripe-confirmation.test.mjs` (new)
- `frontend/tests/stripe-checkout/stripe.spec.mjs`
- This report.

Executed results: **13 Node tests passed** (9 confirmation cases and 4 payment-policy cases); **3 isolated Edge browser checks passed** in 1.4 minutes, including temporary-lock retries and prolonged-lock recovery through a later webhook without refresh; the production build passed in 17.79 seconds. Scoped ESLint reported zero errors and three existing hook-dependency warnings. These browser cases use mocked Stripe responses with disposable local MongoDB records. Actual official Stripe transactions were not rerun for this frontend-only fix; the previous official sandbox results remain recorded above.


## Owner payment entry separated from Stripe ? 16 November 2026

The reported screenshot, `ORD-20261114-00001`, was inspected read-only. Its stored method was `manual_bank`, with a pending manual proof and an unpaid balance; it was not a verified Stripe payment. No historical record was reclassified or marked paid.

The owner Payments page no longer exposes the generic received-payment form. Stripe orders use automatic verification with an authorized status-check action for outstanding attempts. COD has only **Mark cash collected**, offered after completion/delivery and when money remains due. Historical payment methods are labelled and retained in the existing records without the new-payment form. Paid Stripe entries remain in payment history/receipts.

Outstanding-payment responses now use the current payment ledger to calculate balances, so a paid record cannot retain a manual-entry card merely because the order snapshot is stale. The server provides tenant-scoped action metadata and checks actual active/paid Stripe records when rejecting manual payment recording, including orders with a legacy preference label. Ledger reads are batched for the displayed candidates and do not rewrite historical records.

Files changed:

- `backend/app/services/payment_service.py`
- `backend/tests/test_stripe_checkout_integration.py`
- `backend/tests/stripe_browser_app.py` (local synthetic UI fixtures only)
- `frontend/src/features/dashboard/PaymentsPage.jsx`
- `frontend/tests/stripe-checkout/stripe.spec.mjs`
- This report.

Executed checks: **22 focused backend payment tests passed**; **795 full backend tests passed** in 85.724 seconds with local Mongo/cross-instance checks enabled; **4 isolated Edge browser checks passed** in 1.4 minutes, including owner COD-only collection, historical bank form removal, Stripe automatic handling, and the prior verification-contention fixes. The production build passed in 18.95 seconds. Scoped frontend lint had zero errors and eight existing unused-icon/hook warnings; backend F checks and updated test/fixture Ruff checks passed.

Automated writes used disposable local records and mocked Stripe responses. No real business, order, payment, credential or Atlas configuration was modified for this correction. The prior official sandbox verification remains recorded above; no real-provider transaction was needed for this owner-dashboard change.
