# Cashier COD cash handovers — 17 November 2026

This feature extends the existing COD/payment ledger. It does not add rider accounts,
delivery assignments, tracking, batch settlement, payouts or live Stripe payments.
No existing Atlas accounts, permissions, orders or payment records were changed during
implementation/testing. Private `.env` configuration was not modified.

## User workflow

1. The owner opens **Cashier & POS** (`/dashboard/cashiers`), edits the appropriate
   cashier and explicitly enables **Collect COD cash**. It is off by default, including
   for existing cashiers without the new permission. Existing permissions are not migrated.
2. Authorized cashiers get **COD Collections** (`/cashier/cod-collections`) in their
   workspace. This is separate from counter sales/receipts. It includes website,
   customer-portal and website AI orders with COD preference, scoped to their business.
3. Search by order number; filter pending/partial, collected or all; use server pagination.
   Cards show customer name, fulfillment/payment status, total, net received and balance.
   Phone, address, customer ids, provider details and internal notes are not exposed.
4. Only delivered/completed, outstanding COD orders offer **Confirm cash received**.
   Enter the actual cash amount and optional rider/reference and handover note. The rider
   text is descriptive, not an authenticated rider identity.
5. A short receipt records a paid ledger instalment and leaves the order `partially_paid`.
   The full remaining balance makes it `paid`. Fulfillment does not change. Delivery alone
   does not mark payment successful or prove that the rider collected anything.

The owner retains **Mark cash collected** in Payments (`/dashboard/payments`), now opening
the same confirmation form with the full remaining balance prefilled. Owners can accept
partial amounts too. Existing clients sending an empty owner request still collect the
full balance with a stable legacy submission reference; repeating that request reconciles
the same receipt rather than collecting again.

Customer details and order receipts show COD collection pending, partial receipt with a
remaining balance, or cash received by the store. A COD expectation is no longer labelled
Paid in the order receipt. The new `paymentSummary.cashReceived` comes from actual paid
COD ledger records; typed rider information never drives customer payment status.
Customer COD detail reads recompute the ledger summary so an interrupted summary update
does not falsely show payment still outstanding there. Owner COD totals subtract partial
receipts without rewriting the historical expectation records. Owner payment history
shows the receiving cashier/owner, descriptive handover reference and note.

## Security and consistency

- `canCollectCod` is a server-enforced cashier permission, default false. Both listing
  and submitting check the active cashier/profile, account tenant and enabled cashier/
  payment modules. No tenant id is accepted from the cashier form or route.
- Existing owner payment/settings/refund routes remain owner-protected. Customers,
  visitors and owners cannot use the cashier-only namespace. Cashiers cannot gain owner
  financial access through this feature.
- New receipts reject missing amount (cashier), zero/negative/nonfinite amounts, excess
  decimal precision, overpayment, non-COD orders, cancelled/unready orders, settled
  orders and active/paid Stripe conflicts. Refunded orders require the owner's existing
  correction workflow and are not silently recollected.
- Owner and cashier actions share the existing order payment lease. Balance and eligibility
  are checked inside it. Concurrent owner/cashier submissions cannot both consume the same
  outstanding balance. Lock contention returns the existing retryable 503 response.
- A submission key, scoped to the business, determines a payment-record ObjectId. The
  built-in Mongo `_id` uniqueness constraint is the durable idempotency guard; no new
  financial ledger or index migration is needed. A stored fingerprint binds the actor,
  order, requested amount, rider reference and note. Reusing a key with different details
  returns 409. A different key on an already settled order is rejected.
- The ledger record is saved before an idempotent audit event and payment-summary sync.
  Retrying the same submission reconciles a previously committed receipt after an
  interrupted response/write, with no extra credit. An already accepted receipt can be
  replayed for reconciliation; that is not a new collection against a cancelled/refunded
  order. The caller must still be authorized.
- Browser drafts preserve the submission key/details in the existing tab's sessionStorage.
  After a network/5xx error, fields are frozen and **Retry same receipt** is offered.
  Reload/reopening the form preserves this recovery path. Successful submissions clear
  the draft. Clearing browser session storage loses that local recovery reference; check
  the actual order/ledger before entering another handover.
- Payment/audit records include actor, cashier snapshot where applicable, amount,
  method/currency, order, business, timestamp and optional handover details. Customer
  payment serializers strip internal handover metadata, notes, actor ids and fingerprints.
  Existing authorized refunds/corrections remain; no deletion/edit shortcut was added.

## API and source map

| Endpoint | Access |
| --- | --- |
| `GET /api/v1/cashier/cod-collections?state=pending&search=...&page=1&limit=20` | Active cashier with explicit permission |
| `POST /api/v1/cashier/cod-collections/{transactionId}/receive` | Same; derives business from account |
| `POST /api/v1/tenants/{tenantId}/payments/transactions/{transactionId}/collect-cod` | Existing authorized owner/admin access |

Submission fields: `idempotencyKey` (16–100 letters/digits/underscores/hyphens),
`amount` (positive currency amount, at most two decimal places), `riderReference`
(optional, 120 characters) and `note` (optional, 500 characters). Unknown fields are
rejected. Only the owner endpoint accepts an omitted amount/body for full-balance collection.

Primary files:

- `backend/app/services/cod_collection_service.py`, `schemas/cod_collection_schema.py`
- Existing cashier service/schema/routes and payment routes/Stripe COD wrapper
- Existing payment summary, customer serializer, customer detail and order receipt services
- `frontend/src/features/cashier/CashierCodCollectionsPage.jsx`
- `frontend/src/components/payments/CodCashReceiptForm.jsx`, `CodCollectionStatus.jsx`
- Existing cashier layout/management, owner Payments and customer order detail screens
- Existing router, cashier API and payment API clients

## Verification

New backend tests are in `backend/tests/test_cod_collections.py`. They explicitly require
`RUN_COD_MONGO_TESTS=1`, hardcode localhost MongoDB and create unique
`bizxus_preview_test_cod_*` databases (compatible with the existing guarded preview seed).
Cleanup refuses application databases. Email notifications are mocked. The suite checks
permission grant/revocation, privacy, tenant/source scope, search, amount validation,
eligibility, Stripe/refund conflicts, full/partial receipts, owner compatibility, durable
replay, fingerprint conflicts, interrupted writes, concurrency, ledger-derived filters,
customer details, receipts and protected request fields.

From `backend` with local MongoDB running:

```powershell
$env:RUN_COD_MONGO_TESTS = '1'
python -m unittest tests.test_cod_collections -q
```

The persisted browser suite uses a real disposable local FastAPI/Mongo backend, existing
fixture authentication and headless Edge. Its fixture inherits strict local URI/database
guards and automatically drops its database. Ports are backend **18189**, frontend
**15189**; run separately from the existing preview/Stripe browser fixtures using those
ports. No actual riders, customers, businesses or provider transactions are involved.

```powershell
# From frontend
$env:PLAYWRIGHT_CHROMIUM_EXECUTABLE = 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
npx.cmd playwright test --config playwright.cod.config.mjs
```

The **15 new COD backend integration tests** passed as part of full backend discovery:
**824 tests, 822 passed, 2 cross-instance tests
skipped**, using localhost, disposable runtime database names and the existing local Mongo
plus profile/COD opt-ins. Existing mocked Stripe, preview and inventory checks were
included. Production frontend build passed; scoped ESLint had zero errors and 16 existing
warnings in the three touched owner/customer screens.

**Four new real-local-backend Edge browser tests passed:** partial/full handovers with
owner/customer/receipt agreement and mobile overflow checks; owner permission grant and
denied cashier access; a response deliberately lost after the backend committed, followed
by same-key recovery after reload; and the owner's prefilled full-balance confirmation.
The **four existing mocked Stripe browser tests also passed**, preserving same-tab
checkout, return reconciliation/retries/polling, manual-form restrictions and owner COD
collection. The latter test now confirms the new cash-receipt dialog before asserting
settlement. Initial new-browser failures used an incorrect receipt URL and owner UI
selector; those test mistakes were corrected, and the final full new-browser run passed.

No official Stripe sandbox transaction, real SMTP send,
normal-app health check or real admin sign-in was performed for this feature.
