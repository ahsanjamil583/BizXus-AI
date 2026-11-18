import { useEffect, useState } from "react";
import { useCustomer } from "../../context/CustomerContext.jsx";
import { updateCustomerProfile } from "../../services/customerAuthApi.js";
import { ProfileField } from "../account/PersonalProfileForm.jsx";
import { getApiErrorMessage } from "../../services/apiError.js";

export function SavedAddresses() {
  const { customerProfile, refreshCustomerMe } = useCustomer();
  const [rows, setRows] = useState([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  useEffect(() => { setRows(customerProfile?.savedAddresses || []); }, [customerProfile]);
  function change(index, key, value) { setRows((previous) => previous.map((row, i) => i === index ? { ...row, [key]: value } : row)); }
  async function save(defaultAddress = customerProfile?.defaultAddress || {}) {
    setBusy(true); setMessage(""); setError("");
    try {
      await updateCustomerProfile({ defaultAddress, savedAddresses: rows, preferences: customerProfile?.preferences || {} });
      await refreshCustomerMe(); setMessage("Saved addresses updated.");
    } catch (err) { setError(getApiErrorMessage(err, "Unable to save addresses.")); } finally { setBusy(false); }
  }
  return <form className="space-y-4 rounded-2xl border border-sky-100 bg-white p-6" onSubmit={(event) => { event.preventDefault(); save(); }}>
    <h2 className="text-lg font-bold">Saved delivery addresses</h2>
    {error && <p role="alert" className="text-red-700">{error}</p>}{message && <p role="status" className="text-emerald-700">{message}</p>}
    {rows.map((row, i) => <fieldset key={i} className="grid gap-3 rounded-xl border p-4 sm:grid-cols-2">
      <legend>Address {i + 1}</legend>
      {[['label', 'Label'], ['line1', 'Street address'], ['city', 'City'], ['province', 'Province']].map(([key, label]) => <ProfileField key={key} label={label} required={key === 'line1' || key === 'city'} value={row[key] || ''} onChange={(e) => change(i, key, e.target.value)} />)}
      <button type="button" className="ui-btn-secondary" disabled={busy} onClick={() => setRows(rows.filter((_, index) => index !== i))}>Remove address {i + 1}</button>
      <button type="button" className="ui-btn-secondary" disabled={busy || !row.line1?.trim() || !row.city?.trim()} onClick={() => save(row)}>Use address {i + 1} as default</button>
    </fieldset>)}
    <div className="flex flex-wrap gap-3"><button type="button" className="ui-btn-secondary" disabled={busy || rows.length >= 20} onClick={() => setRows([...rows, { label: "", line1: "", city: "", province: "", country: "Pakistan" }])}>Add address</button><button className="ui-btn-primary" disabled={busy}>Save addresses</button></div>
  </form>;
}
