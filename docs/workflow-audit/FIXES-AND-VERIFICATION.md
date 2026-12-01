# BizXusAI fixes and verification

Updated 2 December 2026. This report records the fixes made during the chat and ordering review, the checks that passed, and what still needs verification on the configured deployment.

This report includes work verified in the local working tree. Some referenced source and test files are pending publication.

## Chat and product search

| Severity | Original issue and impact | Fix and verification |
| --- | --- | --- |
| High | The prompt rounded prices, omitted important variant facts, and could imply the wrong currency or availability. The direct reply could also pick the first of several matching products. | The bot uses exact prices and currencies, checks variant availability against catalog stock and reservations, and asks for clarification when the product or variant is ambiguous. Regression tests covered an out-of-stock Blue Medium shirt priced at USD 24.95. `backend/tests/test_chat_response_quality.py` |
| Medium | The latest customer message could enter the model prompt twice, and a fixed shop language could override the customer's language. | The current message is identified by its saved message ID and included once. Clear language preferences and short follow-ups such as “haan” retain the conversation's language. `backend/tests/test_chat_response_quality.py` |
| Medium | Guest and WhatsApp chat could miss products beyond the initial 150 catalog results, especially with a spelling mistake. | All business chat channels use targeted catalog retrieval. The lookup can use product names, descriptions, tags, and SKU or variant information. A plausible typo match is offered as a suggestion, and an unresolved match cannot silently add an item. Tests covered items beyond the first page, typos, and ambiguous matches. [Catalog lookup](../../backend/app/ai/agents/tools.py) · [WhatsApp tests](../../backend/tests/test_whatsapp_ordering.py) |
| High | WhatsApp could replace a valid delivery or payment answer with a cart message, or cut off the end of a useful reply. Model wording could also claim a cart or order change before it was saved. | Policy answers are preserved. Cart and order claims depend on saved state, and long replies and checkout links remain intact. Tests covered an empty-cart policy question, an unsuccessful cart write, and a full Stripe link. `backend/tests/test_chat_reply_checkout.py` · [WhatsApp tests](../../backend/tests/test_whatsapp_ordering.py) |

## Order, payment, and inventory

| Severity | Original issue and impact | Fix and verification |
| --- | --- | --- |
| High | Guest chat could show a total from a different draft or offer order confirmation while an add-to-cart question was still pending. | Checkout now opens a review of the saved basket. Confirmation checks the reviewed lines, quantities, live prices, and variants. A retry can return the existing order for the same review. Backend and browser tests confirmed that the submitted items match the review. `backend/tests/test_chat_reply_checkout.py` · [Browser tests](../../frontend/tests/customer-chat/chat.spec.mjs) |
| High | A signed-in customer could submit a reviewed cart after a catalog change, including a variant moving to a different index or prices changing while the total stayed the same. | The cart sends a checkout quote covering the reviewed line details. Stale quotes are rejected before an order is written, and the customer reviews the updated cart. `backend/tests/test_signed_cart_quote.py` |
| High | The public product and request forms lost variant choices. The product page sent a fixed fulfillment value, and a stale variant index could point to another SKU. | Both pages use the same form. It submits the selected variant and the business's pickup or delivery choice. The server checks the submitted variant against the live catalog. Tests covered variant choice, pickup, delivery, and conflicting variant data. `backend/tests/test_order_commits.py` · [Browser tests](../../frontend/tests/customer-chat/chat.spec.mjs) |
| High | A saved storefront order could lose its reference when Stripe failed to open. Older duplicate detection could also block a distinct order or a valid retry. | The storefront keeps the saved order number and offers a payment retry for that order. Retrying an unchanged submission with the same attempt ID also returns the original order. Browser checks reproduced a Stripe startup error and retried after refresh. `backend/tests/test_order_commits.py` · [Browser tests](../../frontend/tests/customer-chat/chat.spec.mjs) |
| High | WhatsApp could ask for confirmation before collecting required fields, get stuck during guest submission, or offer no way to reopen a Stripe link for a saved order. | Required fields are checked before review. Guest orders, stock reservations, and cart cleanup commit together. A retry can recover a saved order or reuse its pending ID. `PAYMENT LINK` retries the saved order's Stripe checkout. Tests covered interrupted writes, lost responses, simultaneous confirmations, and link recovery. [WhatsApp tests](../../backend/tests/test_whatsapp_ordering.py) |
| High | A cashier retry could record an extra sale, and a failed write could leave stock and payment records inconsistent. | The sale, stock change, and payment record commit together. The same sale attempt opens the original receipt, even after refreshing the same browser tab. Tests also confirmed that two intentional identical sales can both be saved. `backend/tests/test_order_commits.py` · [Browser tests](../../frontend/tests/customer-chat/chat.spec.mjs) |
| High | The owner could reopen a completed order with already deducted stock. A failed update could leave status, inventory, or the payment ledger out of sync. | Completed orders cannot move back to pending. Status, stock, and ledger changes roll back together if a write fails. The owner update also checks for pending payments before cancellation. `backend/tests/test_order_commits.py` |
| High when used for reports | Spreadsheet imports could skip a legitimate duplicate-looking sale or create duplicates when two people uploaded the same sheet at the same time. | Receipt numbers identify sales across sheets. With duplicate skipping enabled, identical unnumbered rows are saved as separate sales on the first import and recognized when the same parsed sheet is uploaded again. Two simultaneous uploads of a three-sale sheet produced exactly three orders and three payment records. `backend/tests/test_order_commits.py` |

## Groq and NVIDIA settings

- Admin Settings supports separate API keys and model names. Groq is the default when both are available unless the admin selects NVIDIA. With one configured provider, the bot uses that provider. Live tests confirmed both choices and fallback in both directions. An isolated test confirmed the rules-based reply when both providers were unconfigured. `backend/app/services/model_settings_service.py` · `backend/tests/test_model_settings.py`
- NVIDIA's previous default returned HTTP 410. The app now defaults to `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`. Both providers recalled a detail from a saved guest conversation, and the NVIDIA response exposed only the customer-facing answer in that test. [Backend defaults](../../backend/app/core/config.py) · [NVIDIA model reference](https://build.nvidia.com/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning/apireference)
- The backend loaded both saved keys from the local `backend/.env`, and both providers answered again. Git ignores that file. The NVIDIA key shared in chat still needs rotation.

## Verification summary

| Check | Observed result |
| --- | --- |
| Order and payment regressions | 119 targeted backend tests passed in the ordering fix pass. The verification used a disposable MongoDB replica set for database-dependent tests. |
| Provider and checkout verification | 92 targeted backend tests and 9 browser tests passed during the provider verification pass, including the Admin Settings test. Both model providers were also tested with live requests using synthetic prompts. |
| Spreadsheet import fix | 78 targeted backend tests passed after the import change. Production frontend build and targeted import-page lint passed. |
| Stripe Test | A live PKR test checkout opened. A separate live test confirmed that retrying reused the same Stripe session. The test sessions were expired. Paid confirmation and webhooks passed in local simulations. |
| Test totals | The runs overlap. The counts represent separate verification passes. |

## Still open for live use

- The MongoDB configured in `backend/.env` timed out during the last check. Checkout, cashier, owner updates, and imports use MongoDB transactions and require a replica set or sharded cluster.
- The configured WhatsApp bridge was unreachable. WhatsApp ordering and retry behavior passed locally. Live delivery and voice transcription still need verification through the configured bridge.
- A paid Stripe Test checkout through the hosted page and webhook still needs an end-to-end sandbox run.
- Orders already affected by inconsistent stock or payments may need manual reconciliation. For edited spreadsheets and sheets imported before the fix, review unnumbered rows against order history before reimporting. Matching them across different sheets requires a stable receipt number.
- A targeted recheck confirmed the original lint error in the business setup guide. An unescaped apostrophe still blocks `npm run check` at the lint step. The standalone production build and targeted import-page lint passed. [Business setup guide](../../frontend/src/features/dashboard/BusinessSetupGuide.jsx#L92) · `docs/workflow-audit/README.md` · `docs/workflow-audit/chat-response-audit.md`
