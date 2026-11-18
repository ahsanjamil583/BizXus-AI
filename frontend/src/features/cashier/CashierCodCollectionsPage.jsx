import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Alert, Card } from "../../components/ui/index.jsx";
import { CodCashReceiptForm } from "../../components/payments/CodCashReceiptForm.jsx";
import { getCashierCodCollections, receiveCashierCod } from "../../services/cashierApi.js";
import { getApiErrorMessage } from "../../services/apiError.js";
import { useAuth } from "../../context/AuthContext.jsx";
import { formatMoney, StatusPill, paymentStatusTone, orderStatusTone } from "./cashierShared.jsx";

export function CashierCodCollectionsPage() {
  const { user } = useAuth();
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState(params.get("search") || "");
  const [rows, setRows] = useState([]);
  const [meta, setMeta] = useState({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [selected, setSelected] = useState(null);
  const generation = useRef(0);
  const load = useCallback(async () => {
    const request = ++generation.current;
    setLoading(true); setError("");
    try {
      const data = await getCashierCodCollections({ search: params.get("search") || "", state: params.get("state") || "pending", page: params.get("page") || 1, limit: 20 });
      if (generation.current === request) { setRows(data.items); setMeta(data.meta); }
    } catch (err) {
      if (generation.current === request) { setRows([]); setMeta({}); setError(getApiErrorMessage(err, "Unable to load COD collections.")); }
    } finally { if (generation.current === request) setLoading(false); }
  }, [params]);
  useEffect(() => { load(); return () => { generation.current += 1; }; }, [load]);
  function update(changes) {
    const next = new URLSearchParams(params);
    next.delete("page"); Object.entries(changes).forEach(([key, value]) => next.set(key, String(value))); setParams(next);
  }
  return <section className="space-y-5">
    <header><h1 className="text-2xl font-extrabold text-ink">COD Collections</h1><p className="mt-2 text-sm text-muted">Receive cash handed back to the store for website and customer-portal orders.</p></header>
    {error && <Alert tone="red">{error}</Alert>}{message && <p role="status" className="rounded-xl bg-emerald-50 p-4 text-emerald-800">{message}</p>}
    <Card><form className="flex flex-wrap gap-3" onSubmit={(e) => { e.preventDefault(); update({ search }); }}>
      <input aria-label="Search order number" className="form-input min-w-0 flex-1" placeholder="Search order number" value={search} onChange={(e) => setSearch(e.target.value)} />
      <button className="ui-btn-secondary">Search</button>
      <select aria-label="Collection filter" className="form-input w-auto" value={params.get("state") || "pending"} onChange={(e) => update({ state: e.target.value })}><option value="pending">Pending / partial</option><option value="collected">Collected</option><option value="all">All</option></select>
      <button className="ui-btn-secondary" type="button" disabled={loading} onClick={load}>Refresh</button>
    </form></Card>
    {loading ? <p className="text-sm text-muted">Loading COD collections…</p> : !rows.length && !error ? <Card>No matching COD orders.</Card> : null}
    {rows.map((order) => <Card key={order.id}>
      <div className="flex flex-wrap items-start justify-between gap-4"><div><h2 className="font-bold text-ink">{order.transactionNumber}</h2><p className="mt-1 text-sm text-muted">{order.customerName}</p></div><div className="flex gap-2"><StatusPill tone={orderStatusTone(order.status)}>{order.status?.replaceAll("_", " ")}</StatusPill><StatusPill tone={paymentStatusTone(order.paymentStatus)}>{order.paymentStatus?.replaceAll("_", " ")}</StatusPill></div></div>
      <dl className="my-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-3"><div><dt className="text-muted">Order total</dt><dd className="font-bold">{formatMoney(order.paymentSummary.total, order.currency)}</dd></div><div><dt className="text-muted">Received / net paid</dt><dd className="font-bold">{formatMoney(order.paymentSummary.paid, order.currency)}</dd></div><div><dt className="text-muted">Outstanding</dt><dd className="font-bold">{formatMoney(order.paymentSummary.balance, order.currency)}</dd></div></dl>
      <p className="text-sm text-muted">{order.collectionMessage}</p>
      {order.canCollectCash && <button type="button" className="ui-btn-primary mt-4" onClick={() => setSelected(order)}>Confirm cash received</button>}
    </Card>)}
    <div className="flex items-center justify-between gap-3 text-sm"><span>{meta.total || 0} matching orders · Page {meta.page || 1}</span><div className="flex gap-2"><button className="ui-btn-secondary" disabled={loading || !(meta.page > 1)} onClick={() => update({ page: meta.page - 1 })}>Previous</button><button className="ui-btn-secondary" disabled={loading || !(meta.page < meta.totalPages)} onClick={() => update({ page: meta.page + 1 })}>Next</button></div></div>
    {selected && <CodCashReceiptForm key={selected.id} order={selected} storageKey={`cod-receipt-${user.id}-${selected.id}`} submitReceipt={(payload) => receiveCashierCod(selected.id, payload)} onClose={() => setSelected(null)} onSaved={() => { setSelected(null); setMessage("Cash receipt recorded. The remaining balance has been updated."); load(); }} />}
  </section>;
}
