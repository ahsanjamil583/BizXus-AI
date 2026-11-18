import { useState } from "react";
import { apiClient } from "../../services/apiClient.js";
import { getApiErrorMessage } from "../../services/apiError.js";

export function BusinessIdentityReviews({ tenants, categories, onReviewed }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notes, setNotes] = useState({});
  const pending = tenants.filter((tenant) => tenant.identityReview?.status === "pending");
  async function decide(tenant, status) {
    setBusy(true); setError("");
    try {
      await apiClient.post(`/admin/tenants/${tenant.id}/identity-request/decision`, { requestId: tenant.identityReview.requestId, status, note: notes[tenant.id] || "" });
      await onReviewed();
    } catch (err) { setError(getApiErrorMessage(err, "Unable to review this change.")); } finally { setBusy(false); }
  }
  return <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6">
    <h2 className="text-lg font-bold">Business identity changes ({pending.length})</h2>
    <p className="text-sm text-slate-500">Approval updates the business name/category while preserving its storefront address and publication state.</p>
    {error && <p role="alert" className="text-red-700">{error}</p>}
    {!pending.length && <p className="text-sm text-slate-500">No identity changes awaiting review.</p>}
    {pending.map((tenant) => <article key={tenant.id} className="space-y-3 rounded-xl border border-amber-200 bg-amber-50 p-4">
      <h3 className="font-bold">{tenant.name}</h3>
      <p className="text-sm">Owner: {tenant.owner?.fullName || "Unknown"}</p>
      {tenant.identityReview.changes.name && <p className="text-sm">Name: {tenant.name} → <strong>{tenant.identityReview.changes.name}</strong></p>}
      {tenant.identityReview.changes.businessCategoryId && <p className="text-sm">Category: {tenant.businessCategory?.name || "Unspecified"} → <strong>{categories.find((row) => row.id === tenant.identityReview.changes.businessCategoryId)?.name || "Requested category"}</strong></p>}
      <label className="block text-sm">Review note (visible to owner)<textarea className="mt-2 block w-full rounded-xl border p-3" maxLength={500} value={notes[tenant.id] || ""} onChange={(e) => setNotes({ ...notes, [tenant.id]: e.target.value })} /></label>
      <div className="flex gap-3"><button type="button" disabled={busy} className="ui-btn-primary" onClick={() => decide(tenant, "approved")}>Approve changes</button><button type="button" disabled={busy} className="ui-btn-secondary" onClick={() => decide(tenant, "rejected")}>Reject changes</button></div>
    </article>)}
  </section>;
}
