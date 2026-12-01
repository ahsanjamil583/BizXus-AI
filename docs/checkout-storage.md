# Customer cart and checkout storage

Customer cart checkout uses MongoDB transactions to commit the cart, order, and inventory reservation together. The backend requires a replica set or sharded cluster for this checkout flow. MongoDB Atlas already supports transactions. For local Compose, the existing local override starts a single-node replica set inside the Compose network. For development outside Compose, use a local replica set and point your private `MONGODB_URI` at it. A standalone server returns HTTP 503 for transactional checkout.

## Upgrade an existing database

1. Back up the database and stop every previous backend or worker that can write customer carts.
2. Verify the configured cluster supports MongoDB transactions. For an existing standalone local deployment, follow MongoDB's standalone-to-replica-set procedure using the same data directory. Keep the backup and existing private connection settings available.
3. From `backend`, run `python -m scripts.reconcile_active_carts --database YOUR_DATABASE` for a read-only count. Review the duplicate groups in a restored copy first.
4. During the maintenance window, run the same command with `--apply` after approving the reviewed merges. The script retains every valid line and quantity, gives duplicate line IDs new IDs, and records the canonical cart on the donor documents. Donor documents remain available under status `merged`, with their original selections and checkout drafts. A malformed group needs manual review. If multiple carts contain checkout details, the canonical cart retains its settings and the donor settings remain in the archived documents.
5. Start the corrected backend and verify startup created the unique partial active-cart and cart-order indexes. Keep older writers stopped because they do not participate in the new checkout protocol.

The merge handles duplicate active carts. A historical Phase 8 checked-out cart without a linked order marker or an order with a legacy `inventoryOperation` requires separate reconciliation against the actual order, payments and inventory movements. Missing historical markers cannot prove that stock was untouched. Preserve those records until an operator confirms the right outcome.

## Regression tests

Point `BIZXUS_TEST_MONGODB_URI` at a disposable loopback replica set and set `RUN_ATOMIC_CHECKOUT_TESTS=1`. From `backend`, run `python -m unittest tests.test_customer_checkout_atomicity`. The suite creates its own temporary databases. It terminates its own backend processes during checkout, restarts them, and checks committed carts, orders, and inventory independently.


Existing open AI reviews from Phase 8 need a fresh review after the upgrade. Current clients include the cart version or the previously displayed review or draft identifier on confirmation. Legacy callers that omit an identifier can still check out a current cart. They must reconcile uncertain responses in order history before submitting a new cart.

## Correction Phase 1 source map

Paths below are relative to the root of the corrected Phase 8 source.

| Area | Changed files |
| --- | --- |
| Database transactions and indexes | `backend/app/db/atomic_checkout.py`, `backend/app/db/indexes.py` |
| Cart, checkout and stock | `backend/app/services/customer_cart_store.py`, `customer_portal_service.py`, `chat_checkout_service.py`, `inventory_service.py`, `smart_order_service.py`, `transaction_number_service.py`, `whatsapp_ordering_service.py` in the same directory |
| Chat and API validation | `backend/app/ai/agents/basket.py`, `backend/app/ai/agents/orchestrator_agent.py`, `backend/app/services/ai_chat_service.py`, `backend/app/schemas/customer_portal_schema.py` |
| Customer frontend | `frontend/src/features/customer/CustomerBusinessChatPage.jsx`, `frontend/src/features/customer/CustomerCartPage.jsx`, `frontend/src/components/chat/chatCartState.js`, `frontend/tests/customer-chat-ui.test.mjs` |
| Migration and verification infrastructure | `backend/scripts/reconcile_active_carts.py`, `docker-compose.local.yml`, `.github/workflows/customer-ai-verification.yml`, `docs/checkout-storage.md` |
| Backend integration and regression tests | `backend/tests/test_customer_checkout_atomicity.py`, `checkout_fault_app.py`, `local_mongo.py`, `test_chat_cart_edit.py`, `test_chat_checkout.py`, `test_customer_ai_final_regressions.py`, `test_shopping_context.py`, `test_stripe_checkout_integration.py`, `test_whatsapp_ordering.py`, `test_phase41_order_messages.py` in the same directory |

