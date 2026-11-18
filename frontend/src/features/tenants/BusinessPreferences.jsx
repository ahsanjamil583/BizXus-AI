import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useTenant } from "../../context/TenantContext.jsx";
import { apiClient } from "../../services/apiClient.js";
import { updateTenant } from "../../services/tenantApi.js";
import { getApiErrorMessage } from "../../services/apiError.js";
import { resolveUploadUrl } from "../../services/publicWebsiteApi.js";
import { ProfileField } from "../account/PersonalProfileForm.jsx";

export function BusinessPreferences() {
  const { selectedTenant: tenant, selectTenant, refreshTenants } = useTenant();
  const [form, setForm] = useState({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const detailsSnapshot = JSON.stringify(tenant?.businessDetails || {});
  useEffect(() => { setForm(JSON.parse(detailsSnapshot)); }, [tenant?.id, detailsSnapshot]);
  const allowed = tenant?.settings?.categoryHints?.fulfillment?.allowedTypes || ["none"];
  async function run(action) {
    setBusy(true); setError(""); setMessage("");
    try { const saved = await action(); await refreshTenants(); selectTenant(saved); setMessage("Business settings saved."); }
    catch (err) { setError(getApiErrorMessage(err, "Unable to save business settings.")); } finally { setBusy(false); }
  }
  if (!tenant) return null;
  const review = tenant.identityReview;
  return <div className="space-y-5">
    <nav aria-label="Business settings sections" className="flex flex-wrap gap-3">
      <a className="ui-btn-secondary" href="#business-identity">Identity & contact</a>
      <a className="ui-btn-secondary" href="#business-preferences">Hours & service options</a>
      <Link className="ui-btn-secondary" to="/dashboard/public-website">Storefront appearance</Link>
      <Link className="ui-btn-secondary" to="/dashboard/payments">Payment settings</Link>
      <Link className="ui-btn-secondary" to="/dashboard/profile">My Profile</Link>
    </nav>
    {review && <div role="status" className="rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm">
      <strong>Business identity request: {review.status}</strong>
      <p>{review.changes?.name ? `Proposed name: ${review.changes.name}. ` : ""}{review.changes?.businessCategoryId ? "A category change was requested. " : ""}
        {review.status === "pending" ? "Your approved business identity stays public until an admin approves these changes." : review.note || "You can submit another change using the identity form below."}</p>
    </div>}
    {error && <p role="alert" className="rounded-xl bg-red-50 p-4 text-red-700">{error}</p>}
    {message && <p role="status" className="rounded-xl bg-emerald-50 p-4 text-emerald-700">{message}</p>}
    <div className="rounded-2xl border border-sky-100 bg-white p-6">
      <h2 className="mb-3 text-lg font-bold">Business logo</h2>
      {tenant.logo?.url && <img src={resolveUploadUrl(tenant.logo.url)} alt="Business logo" className="mb-3 h-20 w-20 rounded-xl object-cover" />}
      <label className="block text-sm">Choose a logo (up to 5MB)
        <input className="mt-3 block max-w-full" type="file" accept="image/jpeg,image/png,image/webp,image/gif" disabled={busy} onChange={(event) => {
          const file = event.target.files?.[0]; event.target.value = ""; if (!file) return;
          run(async () => {
            if (file.size > 5 * 1024 * 1024) throw new Error("Choose an image of 5MB or smaller.");
            const body = new FormData(); body.append("file", file);
            const response = await apiClient.post(`/tenants/${tenant.id}/logo`, body, { headers: { "Content-Type": "multipart/form-data" } });
            return response.data.data;
          });
        }} />
      </label>
    </div>
    <form id="business-preferences" className="space-y-4 rounded-2xl border border-sky-100 bg-white p-6" onSubmit={(event) => {
      event.preventDefault(); run(() => updateTenant(tenant.id, { businessDetails: {
        ...form,
        latitude: form.latitude === "" || form.latitude == null ? null : Number(form.latitude),
        longitude: form.longitude === "" || form.longitude == null ? null : Number(form.longitude),
        website: form.website || null, facebook: form.facebook || null, instagram: form.instagram || null,
      } }));
    }}>
      <h2 className="text-lg font-bold">Hours, location & service options</h2>
      <label className="block text-sm font-semibold">Opening hours<textarea className="mt-2 block w-full rounded-xl border p-3 font-normal" rows={3} maxLength={1000} placeholder="Monday–Saturday: 9am–8pm; Sunday: closed" value={form.openingHours || ""} onChange={(e) => setForm({ ...form, openingHours: e.target.value })} /></label>
      <div className="grid gap-4 sm:grid-cols-2">{[["latitude", "Latitude", -90, 90], ["longitude", "Longitude", -180, 180]].map(([key, label, min, max]) => <ProfileField key={key} label={label} type="number" step="any" min={min} max={max} value={form[key] ?? ""} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />)}</div>
      <div className="grid gap-4 sm:grid-cols-3">{["website", "facebook", "instagram"].map((key) => <ProfileField key={key} label={key[0].toUpperCase() + key.slice(1)} type="url" placeholder="https://" value={form[key] || ""} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />)}</div>
      <fieldset><legend className="mb-3 text-sm font-semibold">Fulfillment options supported by your category</legend><div className="flex flex-wrap gap-5">{allowed.map((type) => <label key={type} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={(form.fulfillmentTypes || allowed).includes(type)} onChange={(e) => {
        const current = form.fulfillmentTypes || allowed;
        setForm({ ...form, fulfillmentTypes: e.target.checked ? [...current, type] : current.filter((value) => value !== type) });
      }} />{type === "none" ? "In person / no delivery" : type === "pickup" ? "Pickup" : "Delivery"}</label>)}</div></fieldset>
      <button className="ui-btn-primary" disabled={busy}>Save business preferences</button>
    </form>
  </div>;
}
