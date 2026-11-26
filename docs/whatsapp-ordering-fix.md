# WhatsApp cart and checkout correction — 20 November 2026

The WhatsApp agent now distinguishes a proposed cart change, a saved cart and a
confirmed order. It retains the existing business agent, basket identity rules,
inventory reservations, COD/Stripe Test policy and voice-note integration.

## Confirmed causes

Four disposable-local regression tests initially failed against the original code:
the `peracetamol` typo did not match Paracetamol; a deliberately misleading mocked
model response could claim an add on `.`; “add this product to the cart” became a cart
view with no product reference; labelled address details were not saved. This reproduced
the failure paths without calling a model or touching the real business's records.
It does not establish what the live model internally did during the reported chat.

Inspection and subsequent tests found three further gaps:

- WhatsApp checkout ended at the web-oriented “Confirm below” instruction. It did not
  have a native chat path to submit the saved basket.
- The WhatsApp reply formatter clipped long lines and responses, removing checkout
  instructions, delivery details and potentially payment links.
- History retrieval returned the first 50 messages indefinitely. Long conversations
  could therefore supply stale drafts to the model rather than the latest messages.

## Corrected conversation

1. `Order 1 peracetamol` suggests an actual matching catalog product and asks the
   customer to reply yes/no. No cart write occurs before confirmation.
2. `yes` applies the existing basket action, revalidates the item and shows saved
   quantities, current prices and total. Failed writes cannot produce a success reply.
3. Choose an allowed fulfillment type. Delivery accepts explicit labels, for example:

   ```text
   City: Attock
   Street: 1
   Landmark: Mehria
   Name: Test Buyer
   Phone: 03001234567
   ```

4. Choose a currently enabled method: Cash on Delivery or Stripe Test. Invalid or
   unsupported details keep checkout incomplete and are explained to the customer.
5. Review the saved cart, contact, address and payment choice. Only a subsequent
   explicit confirmation such as `CONFIRM ORDER` creates the order.
6. COD remains unpaid. Stripe Test provides a hosted payment link and remains pending
   until the existing provider verification settles it. Voice replies also send a text
   copy when the reply contains a URL so the link remains tappable.

A `.` does not change the cart or invent a draft. It declines an outstanding cart
proposal under the existing write gate; the customer can recover with an explicit
product request. An unambiguous “add this product” uses recent structured catalog IDs,
not names or claims invented by the model. Expired, foreign or unavailable references
are not accepted. Ambiguous products/strengths trigger clarification. Minor typo
suggestions use a conservative one-letter fallback on long ASCII product-name words;
they do not fuzzy-match doses, prices or short drug names, and still need confirmation.

Existing conversations need no migration. A historical model-generated “draft” is not
treated as a saved basket. If a conversation predates structured product references,
the customer may need to name the product again.

## Implementation and safety

- `tools.py`: conservative typo suggestions and a complete-response option for trusted
  operational text; ordinary model prose keeps its existing WhatsApp formatting.
- `actions.py`: unmatched explicit adds ask for a product instead of showing the cart;
  similarly ranked ambiguous products ask for clarification.
- `orchestrator_agent.py`: WhatsApp references and deterministic checkout responses;
  storage-backed draft lines; general model replies cannot supply the cart operation.
- `ai_chat_service.py`: latest 50 messages in chronological order; passes conversation
  context to the existing agent.
- `whatsapp_ordering_service.py`: labelled details, saved-cart review, scoped checkout
  claims, validation, order submission and payment-link delivery. General model prose
  that claims cart/order operations is replaced by the saved-cart response.
- `whatsapp_service.py`: persists structured catalog references and cancels an unacted
  checkout review when handoff or disabled automation interrupts it.
- Existing public/customer order builders accept internal-only optional transaction ID,
  WhatsApp conversation marker and expected subtotal. HTTP request schemas do not expose
  these fields. Existing callers retain their original behavior.
- Guest WhatsApp orders reuse the existing `website` order pipeline; verified account
  orders use `customer_portal`. An internal `channel: whatsapp` and conversation marker
  record provenance while preserving existing order/COD-collection workflows. No new
  payment ledger or parallel inventory implementation was added.
- Guest Stripe authorization accepts these specifically marked orders while retaining
  published-tenant and order-bound payment-token checks. A URL cannot mark payment paid.

Product references expire after 30 minutes. Checkout reviews also expire and only the
immediate confirmation can submit them; an unrelated question cancels the old review.
Changed cart, identity, details or prices require a fresh review. Submission atomically
claims the reviewed state and assigns one durable transaction ID. Linked carts are
claimed before building an order and restored on a definite failure. Guest baskets are
cleared only after success and only if their stored lines still match.

An uncertain failure after an order persists leaves checkout blocked for store review;
it does not re-arm the cart or blindly create another order. A process interruption
during submission may similarly require manual review. This conservative recovery path
preserves duplicate-order protection without attempting to guess whether stock/order
work completed. No recovery job or production-record mutation was introduced.

## Verification

Newly executed on November 20: **30 new ordering integration tests passed**. Final full
backend discovery: **865 run, 863 passed, two existing cross-instance tests skipped**
in 124.536 seconds. Existing cart/write-gate, checkout, profile, COD, preview, mocked
Stripe and voice checks were included. Bridge syntax checks and **30/30 Node tests
passed**, including the new tappable-link voice test. Ruff passed for the new service
and test file; changed production Python files compiled successfully. Git diff whitespace
checks passed. No fresh frontend build/browser check was run because frontend code is
unchanged. These results supersede the intermediate runs made while developing the fix.

All write checks use uniquely named `bizxus_whatsapp_order_test_*` databases on local
MongoDB port 27017. Cleanup refuses the application database. Model, WhatsApp sending,
order-message sending and Stripe session creation are mocked; real local basket/order
persistence, stock reservation, identity resolution and payment-token authorization are
exercised. No real WhatsApp message, email, Stripe session or Atlas order was created.

Focused checks:

```powershell
cd backend
$env:RUN_WHATSAPP_ORDER_TESTS='1'
python -m unittest discover -s tests -p test_whatsapp_ordering.py
python -m ruff check app/services/whatsapp_ordering_service.py tests/test_whatsapp_ordering.py
```

From `whatsapp-bridge`, run `npm.cmd run check` and `npm.cmd test`.

The full backend check runs from `backend` in a separate PowerShell process with
these test-only environment overrides (do not put them in the application `.env`):

```powershell
$env:MONGODB_URI='mongodb://127.0.0.1:27017'
Remove-Item Env:MONGODB_DB_NAME -ErrorAction SilentlyContinue
$env:MULTI_INSTANCE_MODE='false'
$env:DEFAULT_ADMIN_EMAIL=''
$env:DEFAULT_ADMIN_PASSWORD=''
$env:REPORT_SCHEDULER_ENABLED='false'
$env:RUN_PROFILE_MONGO_TESTS='1'
$env:RUN_MONGO_TESTS='1'
$env:RUN_COD_MONGO_TESTS='1'
$env:RUN_VOICE_MONGO_TESTS='1'
$env:RUN_WHATSAPP_ORDER_TESTS='1'
python -c "import unittest,uuid; from app.core.config import settings; settings.mongodb_db_name='bizxus_order_regression_'+uuid.uuid4().hex; result=unittest.TextTestRunner(verbosity=0).run(unittest.defaultTestLoader.discover('tests')); raise SystemExit(not result.wasSuccessful())"
```

Final executed results are recorded in the current project handoff. November 17 and
November 19 counts in older reports remain historical. The user-provided November 19
bridge log reached `voice-sent`; the agent has not independently tested phone playback
or real-phone ordering during this correction. Frontend code and UI are unchanged.

Restart the backend (or wait for the existing Uvicorn reloader to finish) and restart
the bridge with `npm.cmd run dev`. Existing pairing credentials and private environment
configuration remain in place. No commit or push was performed.
