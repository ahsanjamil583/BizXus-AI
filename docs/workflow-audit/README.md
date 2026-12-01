# BizXusAI workflow audit

Reviewed on 1 December 2026 at commit `2228977`.

See the [chat response audit](chat-response-audit.md) for the follow-up review of prompts, catalog answers, and WhatsApp reply handling.

Part 2 also addresses the guest chat total mismatch and overlapping draft and basket flow described in CHAT-01 and CHAT-04. The findings below describe the original behavior at the audited commit.

Signed-in cart checkout now sends the `checkoutQuote` returned by the cart API. The quote covers each reviewed line and its price. If the live catalog changes, checkout asks the customer to review the cart again. When a saved variant no longer matches the catalog, the customer must remove that line and add the desired variant.

## Order fixes after the audit

- The public product and request pages submit the chosen variant and fulfillment method. An unchanged retry reuses the same order, and the page keeps the order number and a Stripe retry button after the order has been saved.
- WhatsApp validates required checkout fields before asking for confirmation. It saves the guest order, stock reservation, and cart cleanup together. Customers can ask for a fresh link by sending `PAYMENT LINK`. A required file field sends the customer to the storefront or the business.
- The cashier saves the sale, inventory changes, and payment entry together. Retrying the same sale opens its original receipt, including after refreshing the same browser tab.
- Owner updates keep status, inventory, and the payment ledger in sync. Completed orders cannot move back to pending. Orders with ambiguous inventory left by the old workflow still need reconciliation before editing.

- Spreadsheet imports use receipt numbers to identify sales across files. With duplicate skipping enabled, reimporting the same parsed sheet skips its unnumbered rows while identical sales on separate rows are saved individually. Use receipt numbers to identify orders across edited sheets. Check any unnumbered orders imported before this change against order history before reimporting. Imported orders and their payment records now commit together.

These checkout writes require a MongoDB replica set or sharded cluster. The regression tests use a disposable replica set and simulated provider responses. [Backend order tests](../../backend/tests/test_order_commits.py) ? [WhatsApp tests](../../backend/tests/test_whatsapp_ordering.py) ? [Browser tests](../../frontend/tests/customer-chat/chat.spec.mjs)

## Verdict

Signed-in shopping chat can hand off to the cart in the browser fixtures. Guest checkout has reproducible pricing and payment-recovery defects. Backend source also shows ways to select the wrong variant, block a valid WhatsApp order, and leave stock, payment, and transaction status out of sync after a failure. Production chat accuracy and live checkout reliability remain unverified.

**Evidence** in this report comes from browser runs with intercepted APIs, isolated execution of existing Python functions, or source tracing. The verification section gives the coverage of each.

## How the flows work

| Flow | Route and processing | Audit result |
| --- | --- | --- |
| Marketplace chat | Signed-in discovery searches across businesses. Product cards lead into a business or product context. Business-specific cart edits belong to that context. | Desktop and mobile fixture coverage passed. [Marketplace discovery](../../backend/app/services/marketplace_ai_service.py#L1425) · [Chat routes](../../backend/app/api/v1/customer_portal_routes.py#L138) |
| Signed-in business and product chat | The agent uses the tenant catalog, recent context, and eligible knowledge. A conversation revision guards stale actions. The customer reviews the tenant cart and enters fulfillment and payment details there. | Fixture add, edit, remove, comparison, and COD submission passed. Live search, storage, and stock changes remain unverified. [Business chat](../../backend/app/services/ai_chat_service.py#L505) · [Cart page](../../frontend/src/features/customer/CustomerCartPage.jsx#L105) |
| Public website chat | A browser-stored guest session loads messages. The agent can produce a basket proposal and a separate draft card. The card collects contact, delivery, and payment details and submits an order. | The displayed total can disagree with the submitted quantity. The draft can also fail to reflect the confirmed basket. [Public chat](../../frontend/src/features/public/PublicBusinessChatPage.jsx#L14) · [Guest order creation](../../backend/app/services/public_website_service.py#L203) |
| Public request form and product page | Anonymous visitors can submit an order, quote, booking request, or inquiry. The backend determines the initial status from the transaction type. | The request form omitted variant selection in the browser. Both entry points can lose payment recovery. The product page hardcodes fulfillment. [Request form](../../frontend/src/features/public/publicWebsiteShared.jsx#L550) · [Product page](../../frontend/src/features/public/PublicItemPage.jsx#L53) · [Transaction types](../../backend/app/services/transaction_workflow_service.py#L12) |
| Signed-in cart, reorder, and chat review API | The cart is grouped by business. Normal checkout consumes the cart and reserves stock in a MongoDB transaction. Reorder builds a cart from currently eligible items. The dedicated chat review API snapshots cart version, lines, and checkout details before confirmation. | The normal checkout submits a version and provides payment recovery. Real persistence, concurrency, and stock behavior need replica-set coverage. [Cart checkout](../../backend/app/services/customer_portal_service.py#L793) · [Reorder](../../backend/app/services/customer_portal_service.py#L1024) · [Chat review](../../backend/app/services/chat_checkout_service.py#L123) |
| WhatsApp text and voice | The bridge forwards the message or voice transcription to the agent. A verified phone can link the signed-in cart. Guest orders use conversation storage. The final confirmation uses a checkout snapshot. | The bridge suite passed. Required custom fields and interrupted guest checkout expose gaps described below. Real WhatsApp delivery and transcription remain unverified. [Inbound processing](../../backend/app/services/whatsapp_service.py#L383) · [Checkout](../../backend/app/services/whatsapp_ordering_service.py#L282) |
| Cashier sales and COD collection | A paid counter sale deducts stock. An unpaid sale reserves it. COD collection uses the order balance and requires delivery or completion. | COD guards are visible in code. A counter sale can survive a later error that prevents the cashier from receiving its receipt. [Cashier sale](../../backend/app/services/cashier_order_service.py#L265) · [COD collection](../../backend/app/services/cod_collection_service.py#L86) |
| Owner processing, payment, and receipts | Owners update transaction status, track payment and inventory, and configure confirmation messages. The application verifies Stripe Test results server-side. COD and any configured manual, wallet, or gateway flows use their own payment handlers. | Stripe helper tests passed. Refund, cancellation, inventory, and live provider behavior remain unverified. The owner workflow has state and recovery gaps below. [Owner updates](../../backend/app/services/transaction_service.py#L115) · [Payment service](../../backend/app/services/payment_service.py) · [Stripe webhook](../../backend/app/services/stripe_checkout_service.py#L405) · [Order receipts](../../backend/app/api/v1/order_receipt_routes.py#L24) |
| Historical order import | The owner previews spreadsheet rows and confirms them into the shared transaction collection. The importer reports skipped and failed rows. | Duplicate detection can hide legitimate history or miss simultaneous duplicates. [Import preview and confirm](../../backend/app/services/order_import_service.py#L443) |
| Accounts, setup, storefront preview, and reporting | Owner, customer, and admin profile screens handle account settings. Onboarding controls launch readiness. Owners have a storefront preview, analytics, reports, and a separate assistant. | Five profile and identity-review browser fixtures passed. Preview, launch, report delivery, and owner assistant were traced at their entry points. Live delivery and data behavior remain unverified. [Onboarding](../../backend/app/api/v1/onboarding_routes.py) · [Preview](../../backend/app/api/v1/storefront_preview_routes.py) · [Owner assistant](../../backend/app/api/v1/owner_agent_routes.py) · [Report delivery](../../backend/app/api/v1/report_delivery_routes.py) |

## Bugs and their impact

### CHAT-01 · Guest chat displays an outdated total · High

**Browser reproduced.** Editing a PKR 350 item from one unit to three changed the line total to PKR 1,050 and sent quantity three. The order panel still displayed an estimated total of PKR 350. The quantity input and line total use the edited quantity. The estimated total reads the original draft pricing. Quantity overrides also use only the item ID, so two variant lines of the same product share an override if both appear in the draft.

**Impact.** A guest can submit a different quantity or amount from what the review leads them to expect. Compute totals and payment eligibility from the same variant-specific lines sent to the backend, and refresh the review when commercial details change. [Line total](../../frontend/src/components/chat/BusinessAiChatExperience.jsx#L133) · [Draft summary](../../frontend/src/components/chat/BusinessAiChatExperience.jsx#L293) · [Order payload](../../frontend/src/features/public/PublicBusinessChatPage.jsx#L120)

### CHAT-02 · The current message is sent to the model twice · Medium

**Isolated Python reproduction.** Signed-in business chat, public chat, and WhatsApp save the current customer message before loading recent history. The model prompt builder then adds that history and appends the current message again. With a saved turn asking about blue shirts, the resulting model prompt held two consecutive copies.

**Impact.** The duplicate takes a slot in a short history window and gives the current turn extra weight, which can make follow-ups less consistent. Keep one copy when assembling the model prompt while preserving the cart agent's existing reference to prior turns. Live model output was outside this reproduction. [Prompt builder](../../backend/app/ai/agents/tools.py#L1190) · [Signed-in save](../../backend/app/services/ai_chat_service.py#L527) · [Guest save](../../backend/app/services/ai_chat_service.py#L712) · [WhatsApp save](../../backend/app/services/whatsapp_service.py#L435)

### CHAT-03 · Guest and WhatsApp chat can miss items in larger catalogs · Medium

**Source traced.** The initial catalog read takes up to 150 active sellable or bookable items. The extra database search for names and prices outside that window runs only when the agent has a signed-in shopping context. Website and WhatsApp turns call the agent without that context.

**Impact.** A customer can see a valid product in the storefront and still get an incomplete or irrelevant answer from guest or WhatsApp chat. Use a tenant-scoped targeted lookup before ranking on those channels and test with a product beyond the initial window. [Initial catalog read](../../backend/app/ai/agents/tools.py#L776) · [Context-dependent search](../../backend/app/ai/agents/orchestrator_agent.py#L580)

### CHAT-04 · Guest draft and basket can disagree · High

**Source traced.** The guest agent can build a confirmable draft separately from the basket step that asks permission to add items. The form submits the draft lines. The backend uses the conversation token to find the session and attempts cleanup after order creation. It does not bind the submitted lines and total to a reviewed version of that session's basket.

**Impact.** A customer can see a basket confirmation prompt and an active order action for the same request. Later cart changes can leave a different draft ready for submission, and a live price change can alter the final charge from the displayed draft. Give guest checkout one review tied to a specific basket revision, variant identity, quantity, and price. [Draft generation](../../backend/app/ai/agents/orchestrator_agent.py#L694) · [Guest confirmation](../../frontend/src/features/public/PublicBusinessChatPage.jsx#L67) · [Session validation](../../backend/app/services/public_website_service.py#L239) · [Basket cleanup](../../backend/app/services/public_website_service.py#L350)

### ORDER-01 · Public storefront forms lose the customer's variant or fulfillment choice · High

**Browser reproduced and Python checked.** A product with two variants appeared in the request form, but the submitted line contained only its product ID and quantity. The separate product page sends the same fields and hardcodes fulfillment to `none`. The backend variant resolver chose the default variant when available and returned the base item for multiple variants with no default. For a pickup-only or delivery-only tenant, validation rejects the product page's hardcoded fulfillment.

**Impact.** Guests cannot select the required size or color from either form. They can receive the default variant, get base pricing or availability, or hit a checkout rejection. Add variant controls and use the tenant's fulfillment rules on both forms. [Request payload](../../frontend/src/features/public/publicWebsiteShared.jsx#L594) · [Product payload](../../frontend/src/features/public/PublicItemPage.jsx#L68) · [Variant resolution](../../backend/app/services/smart_order_service.py#L48) · [Fulfillment validation](../../backend/app/services/category_config_service.py#L215)

### ORDER-02 · Stripe startup can fail after the public order has already been saved · High

**Browser reproduced on the request page.** The test returned a saved order and then failed the Stripe startup request. The page showed the payment error, hid the saved order's reference, and left the original Submit action enabled. The product page uses the same create-then-redirect pattern. The signed-in cart and guest chat already have order-specific recovery paths.

**Impact.** The customer cannot retry payment for the saved order from these public forms. Retrying the form can hit duplicate protection or create a second order later. The first unpaid order may hold stock until expiry or reconciliation. Save the order reference as soon as creation succeeds and provide a retry action scoped to that order. [Request form](../../frontend/src/features/public/publicWebsiteShared.jsx#L593) · [Product form](../../frontend/src/features/public/PublicItemPage.jsx#L67) · [Guest chat recovery](../../frontend/src/features/public/PublicBusinessChatPage.jsx#L139) · [Stripe reconciliation](../../backend/app/services/stripe_checkout_service.py#L658)

### ORDER-03 · A stale variant index can select a different SKU · High

**Isolated Python reproduction.** The request carried index `0` and the name Blue. When Red occupied index `0`, the resolver returned Red immediately. A supplied SKU, name, or option combination is considered only if the index was absent.

**Impact.** A catalog reorder between selection and confirmation can attach the wrong variant and affect price, fulfillment, and stock on paths that call this resolver without an independent commercial snapshot check. Use a stable variant identifier and return a conflict when the stored and submitted identities disagree. [Variant resolver](../../backend/app/services/smart_order_service.py#L48) · [Guest checkout payload](../../frontend/src/features/public/PublicBusinessChatPage.jsx#L124)

### ORDER-04 · Public duplicate protection can reject a new order or a valid retry · Medium

**Source traced.** The short-lived claim uses phone, email, subtotal, and item IDs with quantities. It omits the variant, fulfillment mode, and request type, and stays in place if a later stock reservation fails and the transaction is deleted.

**Impact.** Two same-price variants or distinct requests can be treated as one submission. A stock or infrastructure error can also leave a retry reporting that an order already exists when no order was saved. Use an attempt identifier tied to a canonical payload and the result of that attempt. [Claim inputs](../../backend/app/services/public_website_service.py#L245) · [Stock rollback](../../backend/app/services/public_website_service.py#L312) · [Claim storage](../../backend/app/services/smart_order_service.py#L156)

### WA-01 · Required checkout fields stop WhatsApp orders after review · High

**Source traced.** WhatsApp readiness handles fulfillment, address, contact, and payment. Both submit branches pass empty transaction custom fields. Both transaction builders validate required form fields.

**Impact.** A store that requires a form field such as a pickup instruction or registration number can give the customer a ready-to-confirm WhatsApp review that ends in a validation error. Ask for supported required fields before review, or give the customer a checkout link that preserves their basket. [Readiness](../../backend/app/services/whatsapp_ordering_service.py#L323) · [Linked submission](../../backend/app/services/whatsapp_ordering_service.py#L209) · [Guest submission](../../backend/app/services/whatsapp_ordering_service.py#L239) · [Custom field validation](../../backend/app/services/custom_field_service.py#L286)

### WA-02 · An interrupted guest submission can leave the conversation stuck · High

**Source traced.** Guest checkout sets its state to `creating` before order creation. If a worker stops there, or if the order exists but the basket cleanup or final state write fails, later messages go through the same `creating` guard. That guard has no expiry or automatic reconciliation.

**Impact.** The bot can repeatedly ask the customer to wait even when an order number exists. A worker should reconcile an interrupted attempt against its assigned order ID and finish the checkout or release the abandoned claim. [Guest creation and cleanup](../../backend/app/services/whatsapp_ordering_service.py#L229) · [Creating guard](../../backend/app/services/whatsapp_ordering_service.py#L297)

### OPS-01 · Counter checkout can report failure after booking the sale · High

**Source traced.** The cashier flow inserts the transaction and deducts or reserves stock before writing the payment record, synchronizing the customer, and sending the notification. These later operations can raise after the first writes have succeeded. The request has no per-attempt identifier that returns the existing sale.

**Impact.** A failed receipt redirect or error response can lead the cashier to re-enter a sale. Stock can move twice or the payment ledger can disagree with a paid transaction. Commit the sale, stock, and payment record as a unit when supported, attach a per-attempt ID, and handle optional notifications after the committed result. [Cashier stock and payment writes](../../backend/app/services/cashier_order_service.py#L357) · [Cashier submission UI](../../frontend/src/features/cashier/CashierNewOrderPage.jsx#L180)

### OPS-02 · Owner status updates allow backward transitions and can leave locks behind · High

**Isolated validation check and source trace.** The status validator receives the transaction type and requested status only. It accepted `pending` for an order with no way to evaluate whether the order was already completed. The inventory transition keeps deducted stock when an order is moved back to a reservable status. The workflow sets its lock together with the requested status and relies on a process-local cleanup to remove it.

**Impact.** A completed order can appear pending while stock remains deducted. A hard stop after the write can leave owner updates or Stripe operations blocked. Define permitted transitions and recover expired workflow operations using their saved state. [Status validation](../../backend/app/services/transaction_workflow_service.py#L92) · [Inventory transition](../../backend/app/services/inventory_service.py#L323) · [Workflow operation](../../backend/app/services/transaction_service.py#L169) · [Stripe lease](../../backend/app/services/stripe_checkout_service.py#L54)

### OPS-03 · Historical import can skip a distinct order or import the same order twice · Medium

**Isolated Python reproduction and source trace.** Two unnumbered orders with the same date, customer, phone, and total produced identical signatures even though they contained different items. The importer also checks for an existing signature before inserting, and the signature indexes are non-unique.

**Impact.** Import can leave out legitimate sales, or parallel confirmations can create duplicate historical rows. Both can distort reports and customer history. Use reliable source identifiers where available, let owners resolve ambiguous matches, and enforce atomic duplicate detection when the skip option is enabled. [Import signature](../../backend/app/services/order_import_service.py#L395) · [Import confirmation](../../backend/app/services/order_import_service.py#L493) · [Indexes](../../backend/app/db/indexes.py#L134)

### QA-01 · Frontend check fails before reaching the build · Low

**Command reproduced.** ESLint reports one error for an unescaped apostrophe in the business setup guide and 127 warnings. `npm run check` stops at lint. The standalone Vite production build passes. [Lint location](../../frontend/src/features/dashboard/BusinessSetupGuide.jsx#L92) · [Check command](../../frontend/package.json#L6)

## Why chat accuracy varies

The shopping agent combines catalog matching, variant and cart rules, visible knowledge, and a text response. Some replies come from deterministic rules. In the model path it tries OpenAI, then Groq, then a rules-based fallback. Both model keys default to empty. If a provider fails, the code logs the failure and moves to the next option. In this checkout, provider configuration and real language quality remain unverified. The source retains the assistant response source on the conversation, which can help distinguish a model reply from a fallback when investigating a real transcript. [Provider selection](../../backend/app/ai/agents/tools.py#L1459) · [Provider defaults](../../backend/app/core/config.py#L81) · [Saved response source](../../backend/app/services/ai_chat_service.py#L735)

The older audit lists a chat-only delivery and guest checkout dead end, plus overlapping draft and basket ordering. In this commit the signed-in browser path collects delivery details on the cart page, the guest chat has a checkout form, and WhatsApp code parses labeled delivery and contact details. The overlapping public guest draft and basket remain relevant in CHAT-04. [Historical audit](../../BUG-AUDIT.md#L1261) · [Signed-in delivery fixture](../../frontend/tests/customer-chat/chat.spec.mjs#L119) · [Guest delivery fields](../../frontend/src/components/chat/BusinessAiChatExperience.jsx#L342) · [WhatsApp details parser](../../backend/app/services/whatsapp_ordering_service.py#L100)

## Verification

| Check | Result |
| --- | --- |
| Frontend unit tests with `node --test tests/*.test.mjs` | 35 passed. |
| Browser chat and profile fixtures | 4 chat and 5 profile tests passed with a locally available Chromium executable. The fixtures intercept API calls. |
| Targeted public browser checks | Reproduced guest total drift, missing request-form variant selection, and the saved-order Stripe failure with intercepted responses. |
| Frontend build and lint | Vite build passed. Lint failed with one error and 127 warnings. |
| WhatsApp bridge syntax and unit tests | Syntax passed and 30 tests passed, including synthetic audio conversion. |
| Backend compilation and isolated probes | Compile passed. Isolated Python execution reproduced duplicate prompt input, variant selection behavior, permitted status values, and import signature collisions. These probes exercised selected functions without starting FastAPI. |
| Full backend suite | Blocked locally. The available Python 3.10 environment could not install the pinned `Pillow==13.0.0`. The repository's Dockerfile and CI use Python 3.12. The local Docker engine was unavailable, and there was no MongoDB listener for the integration runs. |
| Live integrations | OpenAI, Groq, WhatsApp, Stripe Test, wallet and notification providers, and actual database writes remain unverified. |

For the next verification pass, start with a disposable replica set and check the same order ID from chat through payment, inventory, notifications, and receipt. Cover pickup and delivery, explicit variants, low stock, a stale review, repeated submission, provider failure, and cancellation. Then test English and Roman Urdu shopping transcripts with the configured providers and compare product choices and prices against the seeded catalog.
