# Secure storefront preview

Implemented and verified on 14 November 2026.

## Root cause and behavior

Owner and admin preview links previously opened the anonymous published-store URL. The public backend correctly requires an active, published, publicly visible business, so pending businesses returned the same generic unavailable response as nonexistent businesses. A second issue was that normal links opening a new tab do not reliably carry the business authentication held in sessionStorage.

The application now provides a separate private route:

```text
/preview/businesses/{slug}
/preview/businesses/{slug}/items
/preview/businesses/{slug}/services
/preview/businesses/{slug}/items/{itemId}
/preview/businesses/{slug}/about
/preview/businesses/{slug}/contact
```

These routes reuse the existing storefront pages, design model, catalog components, and customer-facing item projections. They fetch current saved records through authenticated read-only endpoints:

```text
GET /api/v1/storefront-preview/businesses/{slug}
GET /api/v1/storefront-preview/businesses/{slug}/items
GET /api/v1/storefront-preview/businesses/{slug}/items/{itemId}
```

Owners can read only their own storefronts. Active platform admins with business-account access can review storefronts under the existing platform-admin policy. Missing authentication, customer/cashier accounts, other owners, and deleted businesses are rejected server-side. Nonexistent and unauthorized businesses return the same 404 detail. Existing session-version and forced-password-reset checks remain in force.

Draft, pending-review, rejected, unpublished, and published storefronts can be previewed without changing status. Only active sellable/bookable catalog entries are displayed, matching the public catalog. Preview item payloads use an explicit field allowlist; business responses reuse the public business projection. Owner IDs/notes, payment settings/credentials, customer/order records, supplier notes, cost prices, and exact stock counts are not preview payload fields.

Private responses have `Cache-Control: private, no-store`, `Referrer-Policy: no-referrer`, and `X-Robots-Tag: noindex, nofollow`.

## Read-only navigation and publication

Unpublished previews display **Preview — not published**. An explicitly opened preview of an already live store displays **Preview — read-only**. Navigation stays in the preview namespace; loading, catalog search, detail views, About, Contact, and refresh use preview reads rather than published-only services.

Order/request forms, checkout, payment initiation/synchronization, live WhatsApp actions, and AI chat actions are disabled. Direct preview `/request` or `/chat` navigation renders a read-only notice without opening a customer conversation or calling a write service. Appending a payment-return query to a preview does not trigger payment synchronization. Preview API routes provide no mutation methods and do not initialize payment settings or chat state.

The existing anonymous public URL and its permission conditions are unchanged. Previewing does not approve, publish, or activate a business. Admin approval/rejection remains the existing workflow. After approval, active/public/published businesses use **View live store** at the updated entry points. Future public links copied from the dashboard remain public links, not grants to private content.

## New tabs and expired sessions

All relevant owner/admin entries use `StorefrontLink`. For a private preview, a normal click synchronously opens a same-origin blank tab, allowing the browser's native sessionStorage copy, then clears the new tab's opener before navigating. No token is placed in a URL or message, no localStorage-based sharing is introduced, and the new tab retains no reverse-tab access to its opener. If a popup is blocked, preview navigation falls back to the current tab.

Published-store links use ordinary noopener/noreferrer navigation. Independently opened/bookmarked private URLs may require sign-in because sessionStorage remains scoped to each tab. That is expected: the preview provides a sign-in link, and successful owner/admin login returns only to a validated local preview path. External destinations, URL credentials, query-token handoffs, and traversal paths are not accepted by the preview-opening helper. Expired/revoked sessions use the existing refresh checks or return to sign-in.

## Executed verification

All write tests used uniquely named disposable local MongoDB databases. The browser fixture server refuses to start against Atlas or `bizxus_ai`. Cleanup validates the database prefix. No existing business was published, changed, or deleted for these tests. Atlas credentials, JWT configuration, payment/SMS/email keys, and production records were not changed. No real customer messages or payments were initiated.

| Check | Result |
| --- | --- |
| New backend preview integration module, real local MongoDB and ASGI HTTP requests | 8 tests passed |
| Full backend regression suite with Mongo and cross-instance tests enabled | **774 tests passed**, no failures/skips; 76.114 seconds |
| Frontend preview path/session-opening utility tests | **6 passed** |
| Real standalone browser walkthrough, headless Microsoft Edge/Chromium, isolated backend/Vite servers | **1 comprehensive end-to-end test passed** |
| Final frontend production build | Passed; 2,371 modules transformed |
| ESLint across changed frontend modules, entry points, and scoped test files | 0 errors, 9 warnings in existing screen code |
| Ruff on the new preview API and Python test/fixture modules | Passed |
| Python syntax across app/tests/scripts | 221 files passed |

The browser walkthrough verified owner/admin new-tab authentication, opener removal, saved content, catalog search, item details, services, About, Contact, refresh, direct read-only action routes, absence of public endpoint/customer mutation calls during preview, credential-free URLs, another owner's denial, anonymous public denial before approval, revoked-session sign-in recovery, admin approval through the UI, and normal public access afterward. The final rerun also covers the Business Profile preview entry.

Backend tests independently checked every preview endpoint's roles, all saved publication states, catalog filtering and private-field stripping, disabled mutation methods, no database changes from preview requests, expired sessions/password-reset enforcement, deleted records, saved-content freshness, existing public write restrictions, and actual admin approval gating.

The connected Browser integration was unavailable, so the UI check ran through the standalone Playwright test against a separate headless browser. The user's signed-in browser was not accessed. Other browser engines were not tested. The project-wide unrelated lint backlog was not represented as fixed.

## Reproduce automated tests

From `backend`, use a fresh terminal with local MongoDB running:

```powershell
$env:MONGODB_URI='mongodb://127.0.0.1:27017'
$env:MULTI_INSTANCE_MODE='false'
$env:RUN_MONGO_TESTS='1'
$env:RUN_CROSS_INSTANCE_TESTS='1'
python -m unittest discover -s tests -p 'test_*.py'
```

Close that terminal afterward so its temporary environment overrides do not affect an Atlas application start.

From `frontend`:

```powershell
npm ci
npm run test:preview:unit
npx playwright install chromium
npm run test:preview:browser
npm run build
```

To use an existing Edge installation instead of downloading Chromium, the executed Windows test used:

```powershell
$env:PLAYWRIGHT_CHROMIUM_EXECUTABLE='C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
npm run test:preview:browser
```

The browser test requires Python backend dependencies, a local MongoDB on `127.0.0.1:27017`, and free ports `18189` and `15189`. It supplies its own synthetic credentials, database, and environment, starts both test servers, and removes its database afterward. No preview-specific application `.env` setting is needed.

## Manual verification with your store

1. Restart the backend if it is not already running with reload. Refresh the frontend so its route changes load. Other checkouts should run `npm ci` after receiving the updated lockfile.
2. Sign in as the owner. Open Website & Storefront for **Loaded**, save any design changes, then click **Preview Storefront**. It should open `/preview/businesses/loaded` in a new tab with the saved storefront and unpublished-preview banner.
3. Verify the Business Profile, dashboard header/sidebar, and dashboard preview buttons open the same private preview. Try catalog search, an item detail, Services, About, Contact, and refresh. Customer submission/payment/chat controls should be absent or disabled by a read-only notice.
4. Open `/businesses/loaded` in a separate signed-out browser before approval. It should remain generically unavailable. Another owner's authenticated preview request must also be denied.
5. Sign in as the platform admin. In Business Review, click the pending business's **Preview store** link and review it without publishing.
6. If ready, use the existing **Approve & publish** action yourself. Refresh the owner dashboard. Its entry should now say **View live store**, and `/businesses/loaded` should become publicly accessible when active and public.

Manual approval changes a real business; it is intentionally left to you. The implementation and automated tests did not approve Loaded or any other existing business.

## Files changed

| Area | Files |
| --- | --- |
| Protected reads and shared catalog logic | `backend/app/api/v1/storefront_preview_routes.py` (new), `backend/app/api/v1/router.py`, `backend/app/services/public_website_service.py`, `backend/app/core/middleware.py` |
| Preview mode, paths, API client, and new-tab link | `frontend/src/utils/storefrontPaths.js` (new), `frontend/src/components/common/StorefrontLink.jsx` (new), `frontend/src/features/public/StorefrontPreview.jsx` (new), `frontend/src/features/public/storefrontPreviewContext.jsx` (new), `frontend/src/services/storefrontPreviewApi.js` (new) |
| Route/login integration | `frontend/src/app/router.jsx`, `frontend/src/features/auth/BusinessLogin.jsx` |
| Reused storefront pages | `frontend/src/features/public/publicWebsiteShared.jsx`, `PublicBusinessPage.jsx`, `PublicBusinessCatalogPage.jsx`, `PublicBusinessContactPage.jsx`, `PublicItemPage.jsx` in that same directory |
| Owner/admin entry points | `frontend/src/features/public-website/PublicWebsiteSettings.jsx`, `frontend/src/features/tenants/BusinessProfile.jsx`, `frontend/src/features/dashboard/DashboardHome.jsx`, `frontend/src/components/layout/DashboardLayout.jsx`, `frontend/src/features/admin/AdminTenantsPage.jsx` |
| Backend tests and isolated fixtures | `backend/tests/test_storefront_preview.py`, `backend/tests/preview_fixtures.py`, `backend/tests/preview_browser_app.py` (all new) |
| Scoped frontend test tooling | `frontend/tests/storefront-preview-paths.test.mjs`, `frontend/playwright.preview.config.mjs`, `frontend/tests/storefront-preview/preview.spec.mjs`, `frontend/tests/storefront-preview/cleanup.mjs` (all new), `frontend/package.json`, `frontend/package-lock.json` |
| Documentation/generated-test exclusions | This document (new), `.gitignore` |
