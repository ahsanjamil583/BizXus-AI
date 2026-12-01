import { useRef, useState } from "react";
import { cancelPublicChatPayment, createPublicStripeCheckout, syncPublicStripeCheckout } from "../../services/publicWebsiteApi.js";
import { getApiErrorMessage } from "../../services/apiError.js";
import { forgetGuestChatPayment, stripeHostedUrl } from "../../utils/chatPayment.js";

export function GuestChatPaymentPanel({ slug, payment, onResolved }) {
  const busyRef = useRef(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [permanentBlocked, setPermanentBlocked] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(false);
  if (!payment) return null;
  async function act(action) {
    if (busyRef.current) return;
    busyRef.current = true; setBusy(true); setError(""); setNotice("");
    try {
      const payload = { orderAccessToken: payment.token };
      if (action === "retry") {
        const data = await createPublicStripeCheckout(slug, payment.id, payload);
        window.location.assign(stripeHostedUrl(data.checkoutUrl));
      } else if (action === "check") {
        const data = await syncPublicStripeCheckout(slug, payment.id, payload);
        if (data.providerStatus === "paid" && data.transaction?.paymentStatus === "paid") {
          forgetGuestChatPayment(slug, payment.id); onResolved("Stripe test payment confirmed. Your order is Paid (Test).");
        } else if (data.transaction?.status === "cancelled") {
          forgetGuestChatPayment(slug, payment.id); onResolved("Your order was cancelled.");
        } else setNotice("Payment is not confirmed. You can retry payment for this same order.");
      } else {
        await cancelPublicChatPayment(slug, payment.id, payload);
        forgetGuestChatPayment(slug, payment.id); onResolved("Unpaid order cancelled. Reserved stock was released if applicable.");
      }
    } catch (err) {
      if (action === "retry" && err?.response?.status === 422) {
        setPermanentBlocked(true);
      }
      setError(getApiErrorMessage(err, "Unable to check this order. Do not submit a duplicate order; contact the business if needed."));
    } finally { busyRef.current = false; setBusy(false); setConfirmCancel(false); }
  }
  return <section className="space-y-3 rounded-xl border border-brand-200 bg-white p-4" aria-label="Guest chat payment">
    <h2 className="font-semibold">Payment for {payment.number}</h2>
    <p className="text-sm">Your order has already been created. Stripe is in test mode; no real money is charged. Retry this order instead of placing another one.</p>
    {notice && <p role="status" className="text-sm">{notice}</p>}
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    <div className="flex flex-wrap gap-2">
      {!permanentBlocked && <button type="button" className="ui-btn-primary" disabled={busy} onClick={() => act("retry")}>Open Stripe test checkout</button>}
      <button type="button" className="ui-btn-secondary" disabled={busy} onClick={() => act("check")}>Check payment status</button>
      {payment.type === "order" && payment.canCancel !== false && <button type="button" className="ui-btn-secondary" disabled={busy} onClick={() => setConfirmCancel(v => !v)}>Cancel unpaid order</button>}
    </div>
    {confirmCancel && <div className="space-y-2 text-sm"><p>Cancel this order and release its reserved items? Any payment must first be verified as unpaid.</p><button type="button" className="ui-btn-secondary" disabled={busy} onClick={() => act("cancel")}>Confirm cancellation</button></div>}
    <p className="text-xs text-slate-500">Keep this browser tab for your private payment reference. If it expires, contact the business with your order number.</p>
  </section>;
}
