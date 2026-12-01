// Only backend-validated, structured catalog data is actionable. No reply parsing.
export const stockLabels = { in_stock: "In stock", low_stock: "Low stock", out_of_stock: "Out of stock", not_tracked: "Stock not tracked" };
export function displayPrice(product) {
  if (typeof product?.price !== "number" || !Number.isFinite(product.price)) return "Price not listed";
  return `${product.priceFrom ? "From " : ""}${product.currency || "PKR"} ${product.price.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}
export function productPath(product) {
  return `/customer/businesses/${encodeURIComponent(product.business.slug)}/items/${encodeURIComponent(product.id)}`;
}
export function safeImageSource(value) {
  // eslint-disable-next-line no-control-regex -- deliberately reject control characters in untrusted URLs.
  return typeof value === "string" && /^(https?:\/\/|\/uploads\/)/i.test(value) && !/[\u0000-\u001f\\]/.test(value) ? value : "";
}
export function chatSuggestions(presentation, fallback = []) {
  const raw = Array.isArray(presentation?.suggestions) ? presentation.suggestions : fallback;
  return [...new Set(raw.filter(v => typeof v === "string" && v.trim()).map(v => v.trim()))];
}
export function canShowPurchase(product) {
  return product?.canAddToCart === true && product?.isSellable === true && ["in_stock", "low_stock", "not_tracked"].includes(product.availability);
}
