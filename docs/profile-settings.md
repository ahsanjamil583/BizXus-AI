# Profile and business settings — 17 November 2026

This follow-up extends the existing application. It does not reset accounts, alter
real Atlas business records, enable payment providers or change publication status.

## Access

| Role | Personal settings | Business management |
| --- | --- | --- |
| Owner | Settings → My Profile, `/dashboard/profile` | Settings → Business Settings, `/dashboard/business` |
| Customer | Profile Settings, `/customer/profile` | Saved and default delivery addresses on the same page |
| Platform admin | Configuration → My Profile, `/admin/profile` | Business Review, `/admin/tenants` |

Personal settings support full name, phone, sanitized profile photo, verified email
replacement and password change. The existing auth contexts refresh after saving;
avatars appear in the corresponding workspace header/sidebar. The password flow
retains the existing policy, current-password requirement, recovery routes and session
rotation. Password or verified-email replacement invalidates other sessions and issues
a new session for the current tab. Typing a phone clears verification when it changes;
it cannot claim another person's guest orders.

The bootstrap admin seeder now checks for an existing platform admin as well as the
configured email. A verified admin email change therefore cannot recreate the old
bootstrap account or trigger a duplicate-phone failure on the next backend restart.

Email change requires the current password, a unique normalized new email and an
account-bound, expiring, single-use code sent to that address. The current email stays
active until successful confirmation. Challenges have atomic attempt limits and resend
cooldowns, are HMAC-hashed, and do not expose codes in API responses. Credential route
throttling covers both new email namespaces. Password/session changes invalidate old
challenges. A conflict at the unique email index leaves the old email intact.

**SMTP limitation:** email transport was mocked in these checks. Real SMTP delivery
was not attempted or verified. Demo OTP delivery is deliberately refused for email
changes, because it does not prove mailbox ownership and the existing demo sender logs
codes. Configure the existing SMTP transport and disable demo delivery privately to
use verified email changes. No `.env` values were changed for this implementation.

## Owner business settings and review

The existing business identity/contact/address/language editor remains in use. Sections
link to existing storefront appearance and COD/Stripe Test payment settings. The new
preferences form supports logo upload, opening hours, coordinates, HTTP(S) website/
social links and a subset of the category's allowed fulfillment options. Opening hours
are descriptive text, not an automatic opening/closing scheduler. Public contact pages
show hours, links and map coordinates, and the storefront header uses the business
logo when present. Preview keeps external action links disabled.

Fulfillment restrictions are enforced by the shared backend validator and reflected in
customer cart checkout configuration and the public request selector. Category rules
remain the upper limit; owners cannot grant themselves unsupported fulfillment types.
Catalog, inventory, orders and payment records remain in their existing screens.

For a business that is published, previously approved, or already has an identity
review, changes to name/category create an `identityReview` proposal. Approved fields
remain unchanged while the request is pending; routine details can save immediately.
Unpublishing cannot bypass review. Admin Business Review shows proposed values and
offers approve/reject with an owner-visible note. Decisions use the request id and
pending status as an atomic guard against stale or repeated decisions. Approval applies
only name/category, preserves the existing slug and publication state, refreshes category
hints, resets incompatible fulfillment overrides and updates the RAG index. Rejection
keeps approved fields intact. Decisions have audit records. A new identity save can
replace the pending proposal; ordinary preference/contact saves retain it.

Protected profile fields are rejected by strict request schemas. Business settings use
an explicit editable allowlist. Existing forms may echo unchanged protected settings,
but cannot alter plans, category rules or approval metadata through this endpoint.
The existing public response allowlist excludes identity review details and actors.

Uploads use existing disk/GridFS storage and stable upload URLs. Pillow verifies real
raster content, rejects oversized files/dimensions and re-encodes a thumbnail PNG with
metadata cleared. Supported inputs are JPEG/PNG/WEBP/GIF, up to 5MB and 16 megapixels;
animated images become a still photo. Pillow 13.0.0 is declared in requirements and was
installed in the working global Python interpreter. Older replaced files are retained;
automatic orphan-upload cleanup is not implemented.

## Main implementation files

- `backend/app/schemas/profile_schema.py`, `tenant_schema.py`, `customer_auth_schema.py`
- `backend/app/api/v1/profile_routes.py`, `tenant_routes.py`, `admin_routes.py`, `router.py`
- `backend/app/services/profile_service.py`, `tenant_service.py`, `storage_service.py`
- Existing auth/customer services, public views, fulfillment rules and credential limiter
- `frontend/src/features/account/PersonalProfileForm.jsx`
- `frontend/src/features/tenants/BusinessPreferences.jsx`, existing `BusinessProfile.jsx`
- Existing customer profile page and `SavedAddresses.jsx`
- `frontend/src/features/admin/BusinessIdentityReviews.jsx`, existing Business Review page
- Existing workspace layouts/router and public storefront components

## Newly executed verification

These results are from this implementation, separate from earlier handoff evidence:

- **14 new backend integration tests**, using hardcoded localhost MongoDB and unique
  `bizxus_profile_test_*` databases, with guarded cleanup. They cover all three roles,
  persistence, auth namespace/ownership restrictions, forbidden fields, phone collision/
  verification, saved addresses, email binding/expiry/attempts/replay/transport failure,
  password changes, published identity review/approval/rejection, fulfillment, valid
  uploads, forged image rejection and admin bootstrap safety after email replacement.
  Email sending and RAG indexing are mocked.
- **Full backend discovery: 809 tests, 807 passed, 2 skipped**, with local Mongo checks
  enabled, including existing preview, inventory and mocked Stripe integration tests.
  The two-process cross-instance tests remain opt-in and were skipped. This does not
  rerun official Stripe sandbox transactions, real SMTP or real admin sign-in.
- After tightening the public fulfillment response to an explicit field allowlist,
  the 14 profile and 8 existing preview tests were rerun together: **22 passed**.
- **5 isolated headless Edge browser tests**, with synthetic intercepted API responses:
  owner/customer/admin profile, photo, email and password forms, customer saved/default
  address, responsive mobile overflow checks, owner business preferences and admin review.
  These verify browser behavior; the separate real-local-Mongo tests verify persistence.
- Production frontend build passed. Scoped ESLint passed with zero errors; the existing
  unused `FileUp` warning in DashboardLayout remains.
- An initial full-suite attempt had one configuration test failure because the test
  runner exported a disposable database name, while that test asserts the class default.
  The corrected runner overrides only the runtime singleton's database name, keeps the
  URI local, and passes the configuration assertion without editing it.

The new backend integration suite can be run from `backend`:

```powershell
$env:RUN_PROFILE_MONGO_TESTS = '1'
python -m unittest tests.test_profile_settings -q
```

It hardcodes localhost and creates/drops only its uniquely named fixture databases.
Do not repoint it at Atlas. The browser suite from `frontend`:

```powershell
$env:PLAYWRIGHT_CHROMIUM_EXECUTABLE = 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
npx.cmd playwright test --config playwright.profile.config.mjs
```

It starts its own Vite on **15190** and intercepts API traffic; no real records are
modified. Existing preview/Stripe browser fixtures and their ports remain unchanged.

For full backend regression, force the URI to localhost, enable `RUN_MONGO_TESTS=1`
and `RUN_PROFILE_MONGO_TESTS=1`, and use a disposable runtime database name. The executed
runner (after setting the local URI) was:

```powershell
python -c "import unittest,uuid; from app.core.config import settings; settings.mongodb_db_name='bizxus_profile_regression_'+uuid.uuid4().hex; result=unittest.TextTestRunner(verbosity=0).run(unittest.defaultTestLoader.discover('tests')); raise SystemExit(not result.wasSuccessful())"
```

No shared Atlas connection, Atlas record mutations, real email messages or real-provider
payment transactions were used in these checks. Current normal-app health/login status
was not rechecked as part of this feature.
