import { useId, useState } from "react";
import { boundedChatQuantity } from "./chatCartState.js";

const money = (currency, amount) => `${currency || "PKR"} ${Number(amount || 0).toLocaleString("en-PK", { maximumFractionDigits: 2 })}`;

export function FocusedProductPurchase({ product, blocked, onAdd }) {
  const variantSelectId = useId();
  const [quantity, setQuantity] = useState(1);
  const [selected, setSelected] = useState("");
  if (!product?.isSellable) return null;
  const variants = product.variants || [];
  const variant = variants.find(v => String(v.index) === selected);
  const price = variant ? Number(variant.price || product.price || 0) : Number(product.price || 0);
  const unavailable = variants.length ? !variant || variant.stockStatus === "out_of_stock" : product.stock?.status === "out_of_stock";
  return <section className="rounded-xl border border-brand-200 bg-white p-3 space-y-2" aria-label="Add focused product to cart">
    <h3 className="text-sm font-semibold">Choose {product.name}</h3>
    {variants.length > 0 && <div className="text-xs"><label htmlFor={variantSelectId} className="block">Variant</label><select id={variantSelectId} className="form-input mt-1" value={selected} onChange={e => setSelected(e.target.value)} disabled={blocked}><option value="">Select a variant</option>{variants.map(v => <option key={v.index} value={v.index} disabled={v.stockStatus === "out_of_stock"}>{v.name} {Object.values(v.optionValues || {}).join(" / ")} — {money(product.currency, v.price || product.price)}{v.stockStatus === "out_of_stock" ? " (Unavailable)" : ""}</option>)}</select></div>}
    <label className="block text-xs">Quantity<input type="number" min="1" max="99" className="form-input mt-1" value={quantity} onChange={e => setQuantity(e.target.value)} disabled={blocked}/></label>
    <p className="text-xs">Unit price: {money(product.currency, price)} · Estimated subtotal: {money(product.currency, price * boundedChatQuantity(quantity))}</p>
    <button type="button" className="ui-btn-primary w-full" disabled={blocked || unavailable || !Number.isInteger(Number(quantity)) || Number(quantity) < 1 || Number(quantity) > 99} onClick={() => onAdd({itemId: product.id, quantity: Number(quantity), expectedUnitPrice: price, selectedVariantIndex: variant?.index ?? null, selectedVariantName: variant?.name || "", selectedOptions: variant?.optionValues || {}, variantSku: variant?.sku || ""})}>Confirm add to cart</button>
    <p className="text-xs text-slate-500">Adds only the chosen item and quantity. No order or payment is created.</p>
  </section>;
}
