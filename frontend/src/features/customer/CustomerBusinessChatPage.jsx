import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams, useLocation } from "react-router-dom";
import { Bot } from "lucide-react";

import { FocusedProductPurchase } from "../../components/chat/ChatOrderControls.jsx";
import { CustomerChatWorkspace, CustomerChatMessage, CustomerChatMessages, CustomerChatComposer } from "../../components/chat/CustomerChatWorkspace.jsx";
import { ShoppingResultCards } from "../../components/chat/ShoppingResultCards.jsx";
import { chatSuggestions } from "../../components/chat/shoppingPresentation.js";
import { useChatCart } from "../../components/chat/useChatCart.js";
import { addChatCartItem, getCustomerChatState, sendCustomerChatMessage, setCustomerChatContext } from "../../services/customerPortalApi.js";
import { getApiErrorMessage } from "../../services/apiError.js";

const emptyReply = { tenant: null, conversation: null, messages: [], basket: {} };

export function CustomerBusinessChatPage() {
  const { tenantSlug } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const itemId = searchParams.get("item");
  const location = useLocation();
  const [openCheckout, setOpenCheckout] = useState(searchParams.get("checkout") === "1" ? 1 : 0);
  const [showPurchase, setShowPurchase] = useState(Boolean(location.state?.purchase));
  const businessEntry = searchParams.get("scope") === "business";
  const activeContext = useRef(null);
  const cart = useChatCart();
  const refreshCart = cart.refresh;
  const [isEditingCart, setIsEditingCart] = useState(false);
  const [needsRefresh, setNeedsRefresh] = useState(false);
  const [retry, setRetry] = useState(0);
  const consumedEntry = useRef(null);
  const navigate = useNavigate();
  const [chatState, setChatState] = useState(emptyReply);
  const [messageText, setMessageText] = useState("");
  const [isSending, setIsSending] = useState(false);
  const [isSwitching, setIsSwitching] = useState(false);
  const requestPending = useRef(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    if (!itemId && !businessEntry && consumedEntry.current === tenantSlug) {
      consumedEntry.current = null;
      return;
    }
    async function loadChat() {
      setError("");
      setChatState(emptyReply);
      setNeedsRefresh(false);
      // Strict Mode may run setup twice. Only the active setup should switch scope.
      await Promise.resolve();
      if (!active) return;
      try {
        const previous = activeContext.current;
        const data = itemId || businessEntry
          ? await setCustomerChatContext({
            mode: itemId ? "product" : "business",
            businessSlug: tenantSlug,
            ...(itemId ? { itemId } : {}),
            ...(previous ? { fromConversationId: previous.conversationId, fromRevision: previous.revision } : {}),
          })
          : await getCustomerChatState(tenantSlug);
        if (active) {
          activeContext.current = data.context;
          setChatState(data);
          // A product URL is an entry command, not a permanent focus. Consume it
          // so refresh after discussing a different item restores server context.
          if (itemId || businessEntry) { consumedEntry.current = tenantSlug; setSearchParams({}, { replace: true }); }
          refreshCart();
        }
      } catch (requestError) {
        if (active) setError(getApiErrorMessage(requestError, "Unable to load customer chat. Please refresh and try again."));
      }
    }
    loadChat();
    return () => { active = false; };
  }, [tenantSlug, itemId, businessEntry, retry, setSearchParams, refreshCart]);

  async function switchContext(mode, selectedItem, purchase = false) {
    if (!activeContext.current || requestPending.current || needsRefresh) return;
    requestPending.current = true;
    setIsSwitching(true);
    setShowPurchase(purchase);
    setError("");
    try {
      const previous = activeContext.current;
      const data = await setCustomerChatContext({ mode,
        ...(mode !== "marketplace" ? { businessSlug: tenantSlug } : {}),
        ...(selectedItem ? { itemId: selectedItem } : {}),
        ...(mode === "business" ? { comparisonItemIds: [] } : {}),
        fromConversationId: previous.conversationId, fromRevision: previous.revision,
      });
      if (mode === "marketplace") {
        navigate("/customer/chat");
        return;
      }
      activeContext.current = data.context;
      setChatState(data);
      cart.refresh();
      setNotice("");
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Unable to switch context. Refresh and try again."));
    } finally {
      requestPending.current = false;
      setIsSwitching(false);
    }
  }

  async function submitMessage(event, text = messageText) {
    event?.preventDefault?.();
    if (!text.trim() || requestPending.current || needsRefresh) return;
    requestPending.current = true;
    setIsSending(true);
    setError("");
    setNotice("");
    try {
      const data = await sendCustomerChatMessage(tenantSlug, {
        messageText: text.trim(),
        conversationId: chatState.conversation?.id,
        contextRevision: chatState.context?.revision,
      });
      activeContext.current = data.context;
      setChatState(data);
      if (data.checkoutRequested) setOpenCheckout(n => n + 1);
      cart.refresh();
      setMessageText("");
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Something went wrong while asking the assistant. Please try again."));
    } finally {
      requestPending.current = false;
      setIsSending(false);
    }
  }

  async function editCart(lineRef, quantity) {
    if (requestPending.current || needsRefresh) return;
    requestPending.current = true;
    setIsEditingCart(true);
    setError("");
    setNotice("");
    try {
      const changed = await cart.mutate(lineRef, quantity);
      // Refresh even after a failed edit: the backend may have invalidated an old
      // proposal before the request failed. Never confirm against a stale revision.
      const data = await getCustomerChatState(tenantSlug);
      activeContext.current = data.context;
      setChatState(data);
      setNeedsRefresh(false);
      if (changed) setNotice("Cart updated.");
    } catch (err) {
      setNeedsRefresh(true);
      setError(getApiErrorMessage(err, "Cart may have changed. Refresh the conversation before continuing."));
    } finally {
      requestPending.current = false;
      setIsEditingCart(false);
    }
  }

  function contextRequest() {
    return {conversationId: chatState.context.conversationId, contextRevision: chatState.context.revision};
  }
  async function addFocused(payload) {
    if (requestPending.current || needsRefresh) return;
    try {
      const data = await addChatCartItem(tenantSlug, {...contextRequest(), ...payload});
      activeContext.current = data.context; setChatState(data); await cart.refresh(); setShowPurchase(false); setNotice("Item added to your cart."); setOpenCheckout(n => n + 1);
    } catch (err) { setError(getApiErrorMessage(err, "Unable to add item. Refresh before retrying.")); setNeedsRefresh(true); }
    finally { requestPending.current = false; setIsEditingCart(false); }
  }
  const business = chatState.tenant;
  const busy = isSending || isSwitching || isEditingCart;
  const blocked = busy || needsRefresh;
  if (!business) return <section className="flex h-full min-h-0 flex-col items-center justify-center gap-3 rounded-xl border border-slate-200 bg-white p-5 text-center" aria-busy={!error}>
    <Bot className="text-brand-600" size={32} /><h1 className="text-xl font-bold">{error ? "AI chat unavailable" : "Loading the assistant…"}</h1>
    {error && <><p role="alert" className="text-sm text-red-700">{error}</p><button type="button" className="ui-btn-primary" onClick={() => setRetry(value => value + 1)}>Try again</button></>}
    <Link to={`/customer/businesses/${tenantSlug}`} className="text-sm text-brand-700 underline">Back to business</Link>
  </section>;

  const context = chatState.context || {};
  const contextControls = <div className="space-y-1.5 text-slate-600">
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1"><Link to={`/customer/businesses/${tenantSlug}`} className="font-semibold text-brand-700 underline">Back to {business.name}</Link><button type="button" disabled={blocked} className="font-semibold text-brand-700 underline disabled:opacity-50" onClick={() => switchContext("marketplace")}>Search marketplace</button></div>
    {context.focusedProduct && <div className="flex flex-wrap items-center gap-x-2 gap-y-1"><span>Talking about <strong>{context.focusedProduct.name}</strong></span><button type="button" disabled={blocked} onClick={() => switchContext("business")} className="font-semibold text-brand-700 underline disabled:opacity-50">Clear product focus</button></div>}
    {context.comparisonProducts?.length > 0 && <div className="flex flex-wrap items-center gap-x-2 gap-y-1"><strong>Comparing:</strong>{context.comparisonProducts.map((product, index) => <button key={product.id} type="button" disabled={blocked} onClick={() => switchContext("product", product.id)} className="text-brand-700 underline disabled:opacity-50">{index + 1}. {product.name}</button>)}<button type="button" disabled={blocked} onClick={() => switchContext("business")} className="font-semibold text-brand-700 underline disabled:opacity-50">Clear comparison</button></div>}
    {context.focusedProduct?.isSellable && <button type="button" className="font-semibold text-brand-700 underline" disabled={blocked} onClick={() => setShowPurchase(v => !v)}>{showPurchase ? "Hide item selection" : "Choose quantity and variant"}</button>}
  </div>;
  const presentation = chatState.presentation;
  const prompts = chatSuggestions(presentation, ["Tell me about this business"]);
  return <CustomerChatWorkspace title={`Ask ${business.name}`} subtitle={context.focusedProduct ? "Product AI assistant" : "Business AI assistant"} business={business} contextControls={contextControls} emptyBasketMessage={presentation?.emptyBasketMessage} cart={cart} onEdit={editCart} blocked={blocked} openCheckout={openCheckout}>
    <CustomerChatMessages messages={chatState.messages} busy={busy} label={`${business.name} conversation`}>
      {!chatState.messages?.length && <div className="mx-auto max-w-lg rounded-xl border border-dashed border-slate-200 p-5 text-center"><Bot className="mx-auto mb-3 text-brand-600" size={30} /><h2 className="font-bold">{presentation?.title || `Welcome to ${business.name}`}</h2><p className="mt-2 text-sm text-slate-500">{presentation?.welcome || "Ask about this business and its public information."}</p></div>}
      {(chatState.messages || []).map((message, index) => <CustomerChatMessage key={message.id || index} message={message}>{message.sender !== "customer" && <ShoppingResultCards
        results={message.shoppingResults}
        blocked={blocked}
        onSelect={(_business, product, purchase) => switchContext(product ? "product" : "business", product?.id, purchase)}
        onLoadMore={index === chatState.messages.length - 1 ? () => submitMessage(null, "Show more categories") : undefined}
      />}</CustomerChatMessage>)}
      {showPurchase && context.focusedProduct && <FocusedProductPurchase key={`${context.focusedProduct.id}:${context.revision}`} product={context.focusedProduct} blocked={blocked} onAdd={addFocused}/>}
    </CustomerChatMessages>
    <CustomerChatComposer text={messageText} setText={setMessageText} onSubmit={submitMessage} disabled={blocked} busy={busy} error={error} notice={notice} onRetry={() => setRetry(value => value + 1)} prompts={prompts} placeholder={`Ask ${business.name} about products or services…`} />
  </CustomerChatWorkspace>;
}
