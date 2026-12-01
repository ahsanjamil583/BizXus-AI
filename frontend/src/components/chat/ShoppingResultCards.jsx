import { Link } from "react-router-dom";
import { Store } from "lucide-react";
import { ProductImage } from "../common/ProductImage.jsx";
import { resolveUploadUrl } from "../../services/customerPortalApi.js";
import { canShowPurchase, displayPrice, productPath, safeImageSource, stockLabels } from "./shoppingPresentation.js";

function Image({ value, name }) {
  const safe = safeImageSource(value);
  return <ProductImage src={safe ? resolveUploadUrl(safe) : undefined} alt={name} className="h-20 w-20 shrink-0 rounded-lg object-contain sm:h-24 sm:w-24" />;
}
function Stock({ value }) {
  return <span className={`text-xs font-medium ${value === "out_of_stock" ? "text-red-700" : value === "low_stock" ? "text-amber-700" : value === "in_stock" ? "text-emerald-700" : "text-slate-500"}`}>{stockLabels[value] || "Availability not specified"}</span>;
}
function ProductActions({ product, blocked, onSelect }) {
  const path = productPath(product);
  return <div className="mt-3 flex flex-wrap gap-2">
    <Link to={path} className="ui-btn-secondary !py-1.5 !text-xs">View details</Link>
    {canShowPurchase(product) && <Link to={`${path}#purchase`} className="ui-btn-primary !py-1.5 !text-xs">Choose &amp; add to cart</Link>}
    {canShowPurchase(product) && product.business.chatEnabled && onSelect && <button type="button" disabled={blocked} onClick={() => onSelect(product.business, product, true)} className="ui-btn-primary !py-1.5 !text-xs">Order with AI</button>}
    {product.business.chatEnabled && onSelect && <button type="button" disabled={blocked} onClick={() => onSelect(product.business, product)} className="ui-btn-secondary !py-1.5 !text-xs">Chat about item</button>}
  </div>;
}
function ProductCard({ product, blocked, onSelect }) {
  return <article className="min-w-0 rounded-xl border border-slate-200 bg-white p-3">
    <div className="flex items-start gap-3"><Image value={product.imageUrl} name={product.name}/><div className="min-w-0 flex-1"><h3 className="break-words font-semibold">{product.name}</h3><p className="break-words text-xs text-slate-500">{[product.business.name, product.business.city].filter(Boolean).join(" · ")}</p><p className="mt-1 font-bold text-brand-700">{displayPrice(product)}{product.priceChanged && product.snapshotPrice != null ? <span className="ml-2 text-[11px] font-normal text-amber-700">(Updated from {displayPrice({ price: product.snapshotPrice, currency: product.currency })})</span> : null}</p><Stock value={product.availability}/></div></div>
    {product.description && <p className="mt-2 whitespace-pre-wrap break-words text-xs text-slate-600">{product.description}</p>}
    {product.unit && <p className="mt-1 text-xs text-slate-600">Unit: {product.unit}</p>}
    {product.durationMinutes > 0 && <p className="mt-1 text-xs text-slate-600">Duration: {product.durationMinutes} min</p>}
    {product.variants?.length > 0 && <details className="mt-2 text-xs text-slate-600"><summary className="cursor-pointer font-semibold">Listed options ({product.variants.length})</summary><ul className="mt-2 space-y-1">{product.variants.map((v, i) => <li key={i} className="break-words">{v.name} · {displayPrice({ price: v.price, currency: product.currency })} · <Stock value={v.stockStatus}/>{Object.entries(v.optionValues || {}).map(([k,val]) => ` · ${k}: ${val}`).join("")}</li>)}</ul></details>}
    <ProductActions product={product} blocked={blocked} onSelect={onSelect}/>
  </article>;
}
function BusinessCard({ business, blocked, onSelect }) {
  const path = `/customer/businesses/${encodeURIComponent(business.slug)}`;
  return <article className="min-w-0 rounded-xl border border-slate-200 bg-white p-3"><div className="flex items-start gap-3">{safeImageSource(business.imageUrl) ? <Image value={business.imageUrl} name={business.name}/> : <span className="grid h-14 w-14 shrink-0 place-items-center rounded-lg bg-brand-50 text-brand-700"><Store size={24}/></span>}<div className="min-w-0"><h3 className="break-words font-semibold">{business.name}</h3><p className="break-words text-xs text-slate-500">{[business.category, business.city].filter(Boolean).join(" · ")}</p>{business.openingHours && <p className="mt-1 break-words text-xs">Hours: {business.openingHours}</p>}</div></div>{business.description && <p className="mt-2 break-words text-xs text-slate-600">{business.description}</p>}{business.offerings?.length > 0 && <div className="mt-2 text-xs"><p className="font-semibold text-slate-700">Listed offerings</p><ul className="mt-1 space-y-1">{business.offerings.map(item => <li key={item.id}><Link className="break-words text-brand-700 underline" to={productPath({ ...item, business })}>{item.name}</Link></li>)}</ul></div>}<div className="mt-3 flex flex-wrap gap-2"><Link to={path} className="ui-btn-secondary !py-1.5 !text-xs">View business</Link>{business.chatEnabled && onSelect && <button type="button" disabled={blocked} onClick={() => onSelect(business)} className="ui-btn-primary !py-1.5 !text-xs">Chat with AI</button>}</div></article>;
}
function Comparison({ products }) {
  const rows = [
    ["Business", p => p.business.name], ["Price", displayPrice], ["Availability", p => stockLabels[p.availability] || "Not specified"],
    ["Unit", p => p.unit || "Not listed"], ["Options", p => p.variants?.map(v => `${v.name} (${displayPrice({ price: v.price, currency: p.currency })})`).join("; ") || "No options listed"],
    ["Description", p => p.description || "Not listed"],
  ];
  return <div className="min-w-0 overflow-x-auto rounded-lg border border-slate-200 bg-white" tabIndex={0} aria-label="Product comparison, scroll horizontally if needed"><table className="w-full border-collapse text-left text-xs"><caption className="p-2 text-left font-semibold text-slate-700">Compare catalog listings</caption><thead><tr><th className="p-2" scope="col">Feature</th>{products.map(p => <th scope="col" className="min-w-32 break-words border-l border-slate-100 p-2" key={p.id}>{p.name}</th>)}</tr></thead><tbody>{rows.map(([label, get]) => <tr key={label} className="border-t border-slate-100"><th scope="row" className="p-2 font-semibold">{label}</th>{products.map(p => <td key={p.id} className="break-words border-l border-slate-100 p-2 align-top">{get(p)}</td>)}</tr>)}</tbody></table></div>;
}
export function ShoppingResultCards({ results, blocked, onSelect, onLoadMore }) {
  const products = (results?.products || []).filter(p => p?.id && p?.business?.slug);
  const businesses = (results?.businesses || []).filter(b => b?.id && b?.slug);
  if (!products.length && !businesses.length) return null;
  return <section aria-label="Catalog results" className="mt-3 space-y-3">
    {results.comparison && products.length >= 2 && <Comparison products={products}/>}
    {products.length > 0 && <div className="grid min-w-0 gap-3 sm:grid-cols-2">{products.map(p => <ProductCard key={p.id} product={p} blocked={blocked} onSelect={onSelect}/>)}</div>}
    {businesses.length > 0 && <div className="grid min-w-0 gap-3 sm:grid-cols-2">{businesses.map(b => <BusinessCard key={b.id} business={b} blocked={blocked} onSelect={onSelect}/>)}</div>}
    {results.hasMore && onLoadMore ? <button type="button" disabled={blocked} onClick={onLoadMore} className="ui-btn-secondary !py-1.5 !text-xs">Show more results</button> : null}
    <p className="text-[11px] text-slate-500">Prices, options, and availability are revalidated from live catalog records when loaded.</p>
  </section>;
}
