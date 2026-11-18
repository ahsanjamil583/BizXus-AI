import { useEffect, useRef, useState } from "react";
import { getApiErrorMessage } from "../../services/apiError.js";

export function CodCashReceiptForm({ order, storageKey, submitReceipt, onSaved, onClose }) {
  const [draft, setDraft] = useState(() => {
    try { const saved = JSON.parse(sessionStorage.getItem(storageKey)); if (saved?.idempotencyKey) return saved; } catch { /* Ignore invalid local drafts. */ }
    return { idempotencyKey: crypto.randomUUID(), amount: String(order.paymentSummary.balance), riderReference: "", note: "", uncertain: false };
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const firstInput = useRef(null);
  useEffect(() => { firstInput.current?.focus(); }, []);
  function change(key, value) {
    const next = { ...draft, [key]: value, idempotencyKey: crypto.randomUUID() };
    setDraft(next); sessionStorage.setItem(storageKey, JSON.stringify(next));
  }
  return <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4">
    <section role="dialog" aria-modal="true" aria-labelledby="cod-receipt-title" className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-2xl bg-white p-6 shadow-xl">
      <h2 id="cod-receipt-title" className="text-xl font-bold text-ink">Confirm cash received</h2>
      <p className="mt-2 text-sm text-muted">Order {order.transactionNumber} · Outstanding: {order.currency || order.pricing?.currency || "PKR"} {order.paymentSummary.balance.toFixed(2)}</p>
      <p className="mt-2 text-sm text-muted">Confirm only cash physically handed to the store. A short handover leaves the remaining balance outstanding.</p>
      {error && <p role="alert" className="mt-3 rounded-xl bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      {draft.uncertain && <p role="status" className="mt-3 text-sm text-amber-800">The previous submission may have been recorded. Retry these same details to check it safely.</p>}
      <form className="mt-4 space-y-4" onSubmit={async (event) => {
        event.preventDefault(); setBusy(true); setError("");
        const submission = { ...draft, uncertain: true };
        sessionStorage.setItem(storageKey, JSON.stringify(submission)); setDraft(submission);
        try {
          await submitReceipt({ idempotencyKey: draft.idempotencyKey, amount: draft.amount, riderReference: draft.riderReference, note: draft.note });
        } catch (err) {
          const uncertain = !err.response || err.response.status >= 500;
          const failed = { ...submission, uncertain };
          sessionStorage.setItem(storageKey, JSON.stringify(failed)); setDraft(failed);
          setError(getApiErrorMessage(err, "Unable to confirm cash receipt.")); setBusy(false); return;
        }
        sessionStorage.removeItem(storageKey); setBusy(false); onSaved();
      }}>
        <fieldset disabled={busy || draft.uncertain} className="space-y-4">
          <label className="block text-sm font-semibold">Amount actually received<input ref={firstInput} className="form-input mt-2" required type="number" min="0.01" step="0.01" max={order.paymentSummary.balance} value={draft.amount} onChange={(e) => change("amount", e.target.value)} /></label>
          <label className="block text-sm font-semibold">Rider name / handover reference (optional)<input className="form-input mt-2" maxLength={120} value={draft.riderReference} onChange={(e) => change("riderReference", e.target.value)} /></label>
          <p className="text-xs text-muted">This is a descriptive reference, not a verified rider account.</p>
          <label className="block text-sm font-semibold">Handover note (optional)<textarea className="form-input mt-2" maxLength={500} value={draft.note} onChange={(e) => change("note", e.target.value)} /></label>
        </fieldset>
        <div className="flex flex-wrap justify-end gap-3"><button type="button" disabled={busy} className="ui-btn-secondary" onClick={onClose}>Close</button><button type="submit" disabled={busy} className="ui-btn-primary">{busy ? "Recording…" : draft.uncertain ? "Retry same receipt" : "Confirm cash received"}</button></div>
      </form>
    </section>
  </div>;
}
