import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Bot, Minus, Plus, RefreshCw, Send, ShoppingCart, X } from "lucide-react";
import { ProductImage } from "../common/ProductImage.jsx";
import { resolveUploadUrl } from "../../services/customerPortalApi.js";
import { chatCartCount, chatCartGroups } from "./chatCartState.js";
import { ChatMarkdown } from "./ChatMarkdown.jsx";

const money = (currency, value) => `${currency || "PKR"} ${Number(value || 0).toLocaleString("en-PK", { maximumFractionDigits: 2 })}`;

function CartContents({ cart, groups, business, blocked, onEdit, emptyBasketMessage }) {
  const count = chatCartCount(groups);
  const unavailable = cart.carts === null || Boolean(cart.error);
  return <div className="flex min-h-0 flex-1 flex-col">
    <div className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain p-3 sm:p-4">
      {cart.error && <div role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-700">{cart.error}</div>}
      {cart.loading && <p role="status" className="text-sm text-slate-500">Refreshing cart…</p>}
      {!count && !unavailable && !cart.loading && <div className="rounded-xl border border-dashed border-slate-200 p-5 text-center"><ShoppingCart className="mx-auto mb-3 text-slate-400" size={28} /><p className="font-semibold text-slate-800">No items added yet</p><p className="mt-1 text-xs text-slate-500">{emptyBasketMessage || (business ? `Ask about available items from ${business.name}, or browse the business catalog.` : "Find a product in the marketplace and select its business to continue shopping.")}</p></div>}
      {groups.map(group => <section key={group.tenantId} className="space-y-3 rounded-xl border border-slate-200 p-3">
        <h3 className="break-words font-semibold text-slate-900">{group.tenant?.name || business?.name || "Business"}</h3>
        {group.lines.map(line => {
          const ref = line.lineId || line.id;
          const disabled = blocked || cart.loading || cart.mutating || unavailable || !ref;
          const currency = line.currency || group.tenant?.settings?.currency || "PKR";
          return <article key={ref} className="border-t border-slate-100 pt-3">
            <div className="flex items-start gap-3">
              <ProductImage src={line.images?.[0]?.url ? resolveUploadUrl(line.images[0].url) : undefined} alt={line.name} className="h-12 w-12 shrink-0 rounded-lg object-cover" />
              <div className="min-w-0 flex-1"><p className="break-words text-sm font-semibold text-slate-900">{line.name}</p>{line.selectedVariantName && <p className="break-words text-xs text-slate-500">{line.selectedVariantName}</p>}<p className="mt-1 text-xs text-slate-500">{money(currency, line.unitPrice)} each</p></div>
            </div>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2"><button type="button" aria-label={`Decrease quantity of ${line.name}`} disabled={disabled || line.quantity <= 1} onClick={() => onEdit(ref, line.quantity - 1)} className="rounded-lg border border-slate-200 p-1.5 disabled:opacity-40"><Minus size={16} /></button><span aria-label="Quantity" className="min-w-5 text-center text-sm font-semibold">{line.quantity}</span><button type="button" aria-label={`Increase quantity of ${line.name}`} disabled={disabled || line.quantity >= 99} onClick={() => onEdit(ref, line.quantity + 1)} className="rounded-lg border border-slate-200 p-1.5 disabled:opacity-40"><Plus size={16} /></button></div>
              <span className="break-all text-sm font-semibold">{money(currency, line.quantity * line.unitPrice)}</span>
            </div>
            <button type="button" className="mt-2 text-xs font-semibold text-red-700 underline disabled:opacity-40" disabled={disabled} onClick={() => onEdit(ref, null)}>Remove {line.name}</button>
          </article>;
        })}
        {Object.entries(group.totals).map(([currency, total]) => <div key={currency} className="flex flex-wrap items-baseline justify-between gap-2 border-t border-slate-200 pt-3 text-sm"><span className="text-slate-500">Estimated subtotal</span><strong>{money(currency, total)}</strong></div>)}
      </section>)}
    </div>
    <div className="shrink-0 space-y-2 border-t border-slate-200 p-3 sm:p-4">
      <p className="text-xs text-slate-500">Prices, delivery charges and availability are verified at checkout. Orders remain separate for each business.</p>
      <Link to="/customer/cart" className="ui-btn-primary block text-center">{count ? "Review cart & checkout" : "Open Cart & Checkout"}</Link>
    </div>
  </div>;
}

function ResponsiveCart({ open, onClose, panelId, triggerRef, children }) {
  const [desktop, setDesktop] = useState(() => window.matchMedia("(min-width: 1024px)").matches);
  const dialog = useRef(null);
  useEffect(() => {
    const media = window.matchMedia("(min-width: 1024px)");
    const change = () => setDesktop(media.matches);
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, []);
  useEffect(() => {
    const element = dialog.current;
    if (!desktop && open && element && !element.open) element.showModal();
    return () => { if (element?.open) element.close(); };
  }, [open, desktop]);
  if (!open) return null;
  function close() { onClose(); triggerRef.current?.focus(); }
  const header = <div className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-200 p-3 sm:p-4"><h2 id={`${panelId}-title`} className="text-base font-bold">Your cart</h2><button type="button" onClick={close} aria-label="Close cart" className="rounded-lg p-2 hover:bg-slate-100"><X size={20} /></button></div>;
  if (desktop) return <aside id={panelId} aria-labelledby={`${panelId}-title`} className="flex min-h-0 w-[19rem] shrink-0 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white xl:w-[22rem]">{header}{children}</aside>;
  return <dialog ref={dialog} id={panelId} aria-labelledby={`${panelId}-title`} onCancel={event => { event.preventDefault(); close(); }} onClick={event => { if (event.target === event.currentTarget) close(); }} className="fixed inset-x-0 bottom-0 top-auto m-0 max-h-[85dvh] w-full max-w-none overflow-hidden rounded-t-2xl bg-white p-0 text-slate-900 shadow-2xl backdrop:bg-slate-900/60"><div className="flex h-[min(85dvh,680px)] min-h-0 flex-col">{header}{children}</div></dialog>;
}

export function CustomerChatWorkspace({ title, subtitle, business, contextControls, cart, onEdit, blocked, emptyBasketMessage, openCheckout = false, children }) {
  const [open, setOpen] = useState(Boolean(openCheckout));
  const trigger = useRef(null);
  const groups = chatCartGroups(cart.carts, business?.id);
  const count = chatCartCount(groups);
  const hadItems = useRef(null);
  // Do not force open a cart which already existed when entering chat. Reveal a
  // newly populated basket once and respect manual closure afterwards.
  useEffect(() => {
    if (cart.carts !== null && !cart.error) {
      if (count > 0 && hadItems.current === false) setOpen(true);
      hadItems.current = count > 0;
    }
  }, [count, cart.carts, cart.error]);
  useEffect(() => { if (openCheckout) setOpen(true); }, [openCheckout]);
  const panelId = "customer-chat-cart";
  return <section className="flex h-full min-h-0 min-w-0 flex-col gap-2 overflow-hidden" aria-label={title}>
    <header className="shrink-0 rounded-xl border border-slate-200 bg-white p-3 sm:p-4">
      <div className="flex min-w-0 items-center gap-3"><div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-brand-50 text-brand-700"><Bot size={23} /></div><div className="min-w-0 flex-1"><h1 className="break-words text-base font-bold leading-tight text-slate-950 sm:text-xl">{title}</h1><p className="mt-1 text-xs text-slate-500 sm:text-sm">{subtitle}</p></div><button ref={trigger} type="button" aria-label={cart.carts === null || cart.error ? "Open cart, count unavailable" : `Cart, ${count} ${count === 1 ? "item" : "items"}`} aria-expanded={open} aria-controls={open ? panelId : undefined} onClick={() => { setOpen(value => !value); if (!open) cart.refresh(); }} className="flex shrink-0 items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"><ShoppingCart size={18} /><span className="hidden sm:inline">Cart</span><span aria-label={cart.carts === null || cart.error ? "Cart count unavailable" : `${count} items in cart`} className="rounded-full bg-brand-50 px-2 py-0.5 text-xs text-brand-700">{cart.carts === null || cart.error ? "–" : count}</span></button></div>
      {contextControls && <div className="mt-2 max-h-24 overflow-y-auto border-t border-slate-100 pt-2 text-xs sm:text-sm">{contextControls}</div>}
    </header>
    <div className="flex min-h-0 min-w-0 flex-1 gap-2 overflow-hidden">
      <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white">{children}</div>
      <ResponsiveCart open={open} onClose={() => setOpen(false)} panelId={panelId} triggerRef={trigger}>
        <div className="flex shrink-0 items-center justify-between gap-2 px-3 pt-3 text-xs text-slate-500"><span>{business ? business.name : "All your businesses"}</span><button type="button" disabled={blocked || cart.mutating || cart.loading} onClick={cart.refresh} className="flex items-center gap-1 text-brand-700 disabled:opacity-40"><RefreshCw size={14} /> Refresh</button></div>
        <CartContents cart={cart} groups={groups} business={business} blocked={blocked} onEdit={onEdit} emptyBasketMessage={emptyBasketMessage} />
      </ResponsiveCart>
    </div>
  </section>;
}

export function CustomerChatMessage({ message, children }) {
  const customer = message.sender === "customer";
  return <div className={`flex ${customer ? "justify-end" : "justify-start"}`}><div className={`min-w-0 max-w-full rounded-2xl px-3 py-3 sm:px-4 ${customer ? "w-fit max-w-[85%] bg-brand-600 text-white" : "w-full border border-slate-200 bg-slate-50 text-slate-900"}`}><p className="mb-1 flex flex-wrap items-center gap-2 text-[11px] font-semibold uppercase tracking-wider opacity-70">{customer ? "You" : "AI Assistant"}{message.createdAt && !Number.isNaN(new Date(message.createdAt).getTime()) && <time dateTime={message.createdAt}>{new Date(message.createdAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>}</p>{customer ? <p className="whitespace-pre-wrap break-words text-sm [overflow-wrap:anywhere]">{message.messageText}</p> : <ChatMarkdown text={message.messageText} />}{children}</div></div>;
}

export function CustomerChatMessages({ messages, busy, children, label }) {
  const scroll = useRef(null);
  useEffect(() => { const node = scroll.current; if (node) node.scrollTop = node.scrollHeight; }, [messages?.length, busy]);
  return <div ref={scroll} className="min-h-0 min-w-0 flex-1 space-y-3 overflow-y-auto overscroll-contain p-3 sm:p-5" role="log" aria-label={label} aria-live="polite">{children}{busy && <p className="text-sm text-slate-500" role="status">Working on your request…</p>}</div>;
}

export function CustomerChatComposer({ text, setText, onSubmit, disabled, busy, error, notice, onRetry, prompts = [], placeholder = "Ask about products, services or availability…", hint }) {
  return <div className="shrink-0 border-t border-slate-200 bg-white p-2 sm:p-3">
    {error && <div role="alert" className="mb-2 max-h-24 overflow-y-auto rounded-lg bg-red-50 p-2 text-xs text-red-700">{error} {onRetry && <button type="button" disabled={busy} onClick={onRetry} className="ml-2 font-semibold underline">Refresh conversation</button>}</div>}
    {notice && <p role="status" className="mb-2 rounded-lg bg-emerald-50 p-2 text-xs text-emerald-700">{notice}</p>}
    {prompts.length > 0 && <div className="mb-2 flex gap-2 overflow-x-auto pb-1">{prompts.map(prompt => <button key={prompt} type="button" disabled={disabled} onClick={() => setText(prompt)} className="shrink-0 rounded-full border border-slate-200 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-50">{prompt}</button>)}</div>}
    <form className="flex items-end gap-2" onSubmit={onSubmit}><textarea aria-label="Message to AI assistant" rows={2} maxLength={1000} className="min-w-0 flex-1 resize-none rounded-xl border border-slate-300 p-2.5 text-sm focus:border-brand-500 focus:outline-none" value={text} placeholder={placeholder} disabled={disabled} onChange={event => setText(event.target.value)} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} /><button type="submit" aria-label="Send message" disabled={disabled || !text.trim()} className="ui-btn-primary flex shrink-0 items-center gap-2"><Send size={16} /><span className="hidden sm:inline">{busy ? "Sending…" : "Send"}</span></button></form>
    {hint && <p className="mt-1 text-[11px] text-slate-500">{hint}</p>}
  </div>;
}
