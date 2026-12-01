import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Search } from "lucide-react";
import { getMarketplaceChatState, sendMarketplaceChatMessage, setCustomerChatContext } from "../../services/customerPortalApi.js";
import { getApiErrorMessage } from "../../services/apiError.js";
import { CustomerChatWorkspace, CustomerChatMessage, CustomerChatMessages, CustomerChatComposer } from "../../components/chat/CustomerChatWorkspace.jsx";
import { ShoppingResultCards } from "../../components/chat/ShoppingResultCards.jsx";
import { chatSuggestions } from "../../components/chat/shoppingPresentation.js";
import { useChatCart } from "../../components/chat/useChatCart.js";

export function CustomerMarketplaceChatPage() {
  const [chat, setChat] = useState(null);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [openCheckout, setOpenCheckout] = useState(0);
  const pending = useRef(false);
  const cart = useChatCart();
  const navigate = useNavigate();
  const mounted = useRef(false);

  async function load() {
    setLoading(true);
    setError("");
    try {
      const data = await getMarketplaceChatState();
      if (mounted.current) setChat(data);
    } catch (err) {
      if (mounted.current) setError(getApiErrorMessage(err, "Unable to load your shopping assistant."));
    } finally {
      if (mounted.current) setLoading(false);
    }
  }

  useEffect(() => {
    mounted.current = true;
    load();
    return () => { mounted.current = false; };
  }, []);



  async function send(value) {
    const message = value.trim();
    if (message.length < 2 || !chat?.context || pending.current || loading) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      const data = await sendMarketplaceChatMessage({ messageText: message, conversationId: chat.context.conversationId, contextRevision: chat.context.revision });
      if (mounted.current) { setChat(data); setText(""); if (data.messages?.at(-1)?.marketplaceResults?.cartReview) { setOpenCheckout(n => n + 1); cart.refresh(); } }
    } catch (err) {
      if (mounted.current) setError(getApiErrorMessage(err, "Unable to send your message. Refresh the conversation or try again."));
    } finally {
      pending.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  async function select(business, product, order = false) {
    if (!chat?.context || pending.current || loading) return;
    if (!business.chatEnabled) {
      navigate(product ? `/customer/businesses/${encodeURIComponent(business.slug)}/items/${encodeURIComponent(product.id)}` : `/customer/businesses/${encodeURIComponent(business.slug)}`);
      return;
    }
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await setCustomerChatContext({ mode: product ? "product" : "business", businessSlug: business.slug, ...(product ? { itemId: product.id } : {}), fromConversationId: chat.context.conversationId, fromRevision: chat.context.revision });
      // The destination GET restores the validated focus. Do not issue another switch.
      if (mounted.current) navigate(`/customer/businesses/${encodeURIComponent(business.slug)}/chat`, { state: { purchase: order } });
    } catch (err) {
      if (mounted.current) setError(getApiErrorMessage(err, "This listing may no longer be available. Refresh and try again."));
    } finally {
      pending.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  async function editCart(lineRef, quantity) {
    if (pending.current || loading) return;
    pending.current = true; setBusy(true);
    try { await cart.mutate(lineRef, quantity); }
    finally { pending.current = false; if (mounted.current) setBusy(false); }
  }

  const presentation = chat?.presentation;
  const suggestions = chatSuggestions(presentation);
  return (
    <CustomerChatWorkspace title="AI Shopping Assistant" subtitle="Discover products and businesses across BizXus AI" emptyBasketMessage={presentation?.emptyBasketMessage} cart={cart} openCheckout={openCheckout} blocked={busy || loading} onEdit={editCart}>
      <CustomerChatMessages messages={chat?.messages} busy={busy} label="Shopping conversation">
        {loading && <p className="text-sm text-slate-500">Loading conversation…</p>}
        {!loading && chat && !chat.messages?.length && <div className="mx-auto max-w-xl py-8 text-center"><Search className="mx-auto mb-4 text-blue-600" size={36} /><h2 className="text-xl font-semibold text-slate-900">{presentation?.title || "What are you looking for today?"}</h2><p className="mt-2 text-sm text-slate-600">{presentation?.welcome || "Ask in English or Roman Urdu about public listings."}</p><div className="mt-5 grid gap-2 sm:grid-cols-2">{suggestions.map((s) => <button key={s} disabled={busy} type="button" className="rounded-xl border border-slate-200 p-3 text-left text-sm hover:border-blue-400 disabled:opacity-50" onClick={() => { setText(s); if (s === "Show available businesses" || s === "Browse available products") send(s); }}>{s}</button>)}</div></div>}
        {chat?.messages?.map((message, i) => <CustomerChatMessage key={message.id || i} message={message}>
          {message.sender !== "customer" && <ShoppingResultCards results={message.marketplaceResults} blocked={busy || loading} onSelect={select} onLoadMore={i === (chat.messages.length - 1) ? () => send("Show more results") : undefined}/> }
        </CustomerChatMessage>)}
      </CustomerChatMessages>
      <CustomerChatComposer text={text} setText={setText} onSubmit={event => { event.preventDefault(); send(text); }} disabled={busy || loading || !chat} busy={busy} error={error} onRetry={load} prompts={chat?.messages?.length ? suggestions : []} placeholder="Ask about products, businesses, prices or availability…" hint="Search results reflect public catalog listings at the time of the reply. Select Order with AI on a product to choose quantity and options in its business chat." />
    </CustomerChatWorkspace>
  );
}
