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

Suggested instruction for the new chat:

> Read context.md, the November 17 current-state section of full-context.md, and
> chat-summary.md. Inspect the current code when needed. Preserve the completed work,
> do not expose secrets or modify real Atlas records without authorization, and ask
> me what I want to work on next.
