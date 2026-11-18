export function CodCollectionStatus({ order }) {
  if (order?.paymentPreference?.method !== "cod") return null;
  const summary = order.paymentSummary || {};
  const cash = Number(summary.cashReceived || 0);
  const balance = Number(summary.balance ?? order.pricing?.total ?? 0);
  const currency = order.pricing?.currency || order.currency || "PKR";
  const text = order.paymentStatus === "refunded" ? "Payment refunded. Contact the business for details."
    : cash > 0 && balance <= 0 ? "Cash received by the store. No further payment is needed."
      : cash > 0 ? `Cash partly received by the store. Remaining balance: ${currency} ${balance.toFixed(2)}.`
        : order.paymentStatus === "paid" ? "Payment recorded. No further payment is needed."
          : "COD collection pending. Delivery and receipt of cash are recorded separately.";
  return <p className="mt-3 rounded-xl bg-sky-50 p-3 text-sm text-sky-900">{text}</p>;
}
