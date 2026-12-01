import { ChatMarkdown } from "./ChatMarkdown.jsx";
import { ProductImage } from "../common/ProductImage.jsx";
import { useEffect, useMemo, useRef } from "react";

import { CustomerPaymentInstructions } from "../payments/CustomerPaymentInstructions.jsx";
import { DynamicForm } from "../dynamic/DynamicForm.jsx";
import { formatDisplayValue } from "../../utils/displaySafety.js";
import { getDefaultPaymentMethod } from "../payments/paymentMethods.js";
import { eligibleChatPaymentMethods, resolveFulfillmentRules, resolveSelectedFulfillmentType } from "../../utils/chatPayment.js";

function formatTime(value) {
  if (!value) return "";
  try {
    return new Date(value).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

function formatMoney(currency = "PKR", value = 0) {
  return `${currency || "PKR"} ${Number(value || 0).toFixed(2)}`;
}

function optionText(options = {}) {
  // Customer-facing: an object value here previously printed "[object Object]".
  const entries = Object.entries(options || {})
    .map(([key, value]) => [key, formatDisplayValue(value, { fallback: "" })])
    .filter(([, text]) => text.trim() !== "");
  if (!entries.length) return "";
  return entries.map(([key, text]) => `${key}: ${text}`).join(" | ");
}

function inferCategoryName(business = {}) {
  return business.businessCategory?.name || business.category?.name || business.categoryName || business.businessCategoryName || "Business";
}

function fulfillmentLabel(type) {
  if (type === "delivery") return "Delivery";
  if (type === "pickup") return "Pickup";
  return "Walk-in / No delivery or pickup";
}

function quickPromptsForBusiness(business = {}) {
  const { allowedTypes } = resolveFulfillmentRules(business);
  const supportsDelivery = allowedTypes.includes("delivery");
  const supportsPickup = allowedTypes.includes("pickup");
  const text = `${business.name || ""} ${inferCategoryName(business)} ${(business.description || "")}`.toLowerCase();
  const fulfillmentPrompt = supportsDelivery
    ? "Delivery available?"
    : supportsPickup
      ? "Pickup timings?"
      : "Opening hours?";
  if (/(restaurant|food|cafe|chai|fast)/.test(text)) {
    return ["Show today's menu", "What is available?", fulfillmentPrompt, "Payment methods?", "Place an order"];
  }
  if (/(fashion|clothing|shirt|shoes|tailor|boutique|dress)/.test(text)) {
    return ["Show available items", "Sizes and colors?", fulfillmentPrompt, "Payment methods?", "Place an order"];
  }
  if (/(clinic|salon|repair|service|consult)/.test(text)) {
    return ["What services do you offer?", "What are your prices?", fulfillmentPrompt, "Payment methods?", "Book a service"];
  }
  return ["What products do you sell?", "What is available?", fulfillmentPrompt, "Payment methods?", "Place an order"];
}

function composerPlaceholderForBusiness(business = {}) {
  const name = business?.name || "this business";
  const { allowedTypes } = resolveFulfillmentRules(business);
  if (allowedTypes.includes("delivery")) {
    return `Ask ${name} about items, prices, delivery, or type an order...`;
  }
  if (allowedTypes.includes("pickup")) {
    return `Ask ${name} about items, prices, pickup, or type an order...`;
  }
  return `Ask ${name} about available offerings, prices, or timings...`;
}

function MessageBubble({ message }) {
  const isCustomer = message.sender === "customer";
  return (
    <div className={isCustomer ? "flex justify-end" : "flex justify-start"}>
      <div
        className={
          isCustomer
            ? "max-w-[82%] rounded-[24px] rounded-br-lg bg-gradient-to-br from-brand-600 to-cyan-600 px-4 py-3 text-sm text-white shadow-card"
            : "max-w-[82%] rounded-[24px] rounded-bl-lg border border-slate-200 bg-white px-4 py-3 text-sm text-slate-900 shadow-card"
        }
      >
        <div className="mb-1 flex items-center gap-2 text-[11px] font-bold uppercase tracking-[0.18em] opacity-70">
          <span>{isCustomer ? "You" : "AI Assistant"}</span>
          {formatTime(message.createdAt) ? <span>{formatTime(message.createdAt)}</span> : null}
        </div>
        <div className="space-y-2 leading-6">
          {isCustomer ? <p className="whitespace-pre-wrap break-words">{message.messageText}</p> : <ChatMarkdown text={message.messageText} />}
        </div>
      </div>
    </div>
  );
}

function TypingIndicator() {
  return (
    <div className="flex justify-start">
      <div className="rounded-[24px] rounded-bl-lg border border-slate-200 bg-white px-4 py-3 shadow-card">
        <div className="flex items-center gap-2 text-sm text-slate-500">
          <span className="h-2 w-2 animate-pulse rounded-full bg-brand-500" />
          <span className="h-2 w-2 animate-pulse rounded-full bg-brand-400 [animation-delay:120ms]" />
          <span className="h-2 w-2 animate-pulse rounded-full bg-cyan-400 [animation-delay:240ms]" />
          <span className="ml-2">AI is checking catalog, stock, and knowledge...</span>
        </div>
      </div>
    </div>
  );
}

// The API reports availability as a band rather than a count, so customers cannot
// read a business's exact inventory out of a draft order.
function stockLabel(stock) {
  if (!stock?.tracked) return "Stock not tracked or service item";
  if (stock.status === "out_of_stock") return "Currently out of stock";
  if (stock.status === "low_stock") return "Only a few left in stock";
  return "In stock";
}

/**
 * `compact` is the sidebar rail, which is only about 230px of usable width. At that size
 * the wide layout fell apart: the name competed with the stock badge for the same row and
 * wrapped to three lines, and the quantity/price pair was two unreadable columns. Compact
 * stacks everything into one column instead.
 */
function DraftItemCard({ item, quantity, onQuantityChange, compact = false }) {
  const options = optionText(item.selectedOptions);
  const stock = item.stockSnapshot || {};
  const lineTotal = Number(quantity || item.quantity || 1) * Number(item.unitPrice || 0);
  const outOfStock = stock.available === false;
  return (
    <div className={`rounded-2xl border border-slate-200 bg-white shadow-card ${compact ? "p-3" : "p-4"}`}>
      <div className={compact ? "space-y-1.5" : "flex items-start justify-between gap-3"}>
        <div className="min-w-0">
          <div className={`font-semibold leading-snug text-slate-950 ${compact ? "text-sm" : ""}`}>{item.name}</div>
          {item.selectedVariantName ? (
            <div className="mt-1 text-xs leading-snug text-slate-500">Variant: {item.selectedVariantName}</div>
          ) : null}
          {options ? (
            // The option string can be long ("color: Black | size: 42 | material: ...").
            // In the rail it is clamped rather than allowed to become a paragraph.
            <div className={`mt-1 text-xs leading-snug text-slate-500 ${compact ? "line-clamp-2" : ""}`} title={options}>
              Options: {options}
            </div>
          ) : null}
        </div>
        <span
          className={`${compact ? "inline-flex w-fit" : ""} shrink-0 whitespace-nowrap rounded-full px-2 py-1 text-xs font-bold ${
            outOfStock ? "bg-red-50 text-red-700" : "bg-green-50 text-green-700"
          }`}
        >
          {outOfStock ? "Out of stock" : "Available"}
        </span>
      </div>
      <div className={`mt-3 gap-3 text-sm ${compact ? "space-y-2" : "grid grid-cols-2"}`}>
        <label className="block">
          <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">Quantity</span>
          {onQuantityChange ? <input
            className="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2"
            min="1"
            max="99"
            type="number"
            value={quantity || item.quantity || 1}
            onChange={(event) => onQuantityChange(item, event.target.value)}
          /> : <div className="mt-1 font-semibold text-slate-950">{quantity}</div>}
        </label>
        <div className={compact ? "flex items-baseline justify-between gap-2" : ""}>
          <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">Unit price</div>
          <div className={`font-semibold text-slate-950 ${compact ? "whitespace-nowrap" : "mt-2"}`}>
            {formatMoney(item.currency, item.unitPrice)}
          </div>
        </div>
      </div>
      <div className="mt-3 flex items-baseline justify-between gap-2 rounded-xl bg-slate-50 px-3 py-2 text-sm">
        <span className="shrink-0 text-slate-500">Line total</span>
        <span className="whitespace-nowrap font-semibold text-slate-950">{formatMoney(item.currency, lineTotal)}</span>
      </div>
      <div className="mt-2 text-xs leading-snug text-slate-500">{stockLabel(stock)}</div>
    </div>
  );
}

function ProductSuggestionCard({ item, onAskForItem, resolveUploadUrl }) {
  const image = item.images?.[0]?.url || item.imageUrl || item.image || "";
  return (
    <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-card">
      {image ? <ProductImage alt="" className="h-28 w-full object-cover" src={resolveUploadUrl ? resolveUploadUrl(image) : image} /> : null}
      <div className="p-3">
        <div className="font-semibold text-slate-950">{item.name}</div>
        {item.matchedVariant?.name ? <div className="mt-1 text-xs text-slate-500">Variant: {item.matchedVariant.name}</div> : null}
        <div className="mt-2 flex items-center justify-between text-sm">
          <span className="font-semibold text-brand-700">{formatMoney(item.currency, item.price)}</span>
          <span className="rounded-full bg-green-50 px-2 py-1 text-xs font-bold text-green-700">Suggested</span>
        </div>
        <button className="mt-3 w-full rounded-xl bg-slate-950 px-3 py-2 text-xs font-semibold text-white" type="button" onClick={() => onAskForItem?.(`I want ${item.name}`)}>
          Add to draft
        </button>
      </div>
    </div>
  );
}

export function BusinessAiDraftOrderSummary({
  business = {},
  draftOrder = {},
  draftQuantities = {},
  setDraftQuantities,
  fulfillmentDraft = { type: "", addressLine1: "", city: "" },
  setFulfillmentDraft,
  checkout = {},
  setCheckout,
  publicMode = false,
  isConfirming,
  onConfirmDraft,
  setMessageText,
  resolveUploadUrl,
  showEmpty = false,
  compact = false,
}) {
  const draftItems = draftOrder.items || [];
  const { allowedTypes } = resolveFulfillmentRules(business);
  const fulfillmentType = resolveSelectedFulfillmentType(
    publicMode ? checkout?.fulfillmentType : fulfillmentDraft?.type,
    business,
    draftOrder,
  );
  const isDelivery = fulfillmentType === "delivery";
  const paymentOptions = business?.paymentOptions || {};
  const compatibleMethods = eligibleChatPaymentMethods(paymentOptions, draftItems);
  const filteredPaymentOptions = {
    ...paymentOptions,
    methods: compatibleMethods,
    defaultMethod: compatibleMethods.some((m) => m.code === paymentOptions.defaultMethod)
      ? paymentOptions.defaultMethod
      : compatibleMethods[0]?.code || "",
  };
  const selectedPaymentMethod = publicMode
    ? (compatibleMethods.some((m) => m.code === checkout?.paymentMethod) ? checkout.paymentMethod : getDefaultPaymentMethod(filteredPaymentOptions))
    : (compatibleMethods.some((m) => m.code === fulfillmentDraft?.paymentMethod) ? fulfillmentDraft.paymentMethod : getDefaultPaymentMethod(filteredPaymentOptions));
  const customFields = (business?.transactionCustomFields || []).filter((field) => field.showInForm !== false);
  const customValues = (publicMode ? checkout?.customFields : fulfillmentDraft?.customFields) || {};
  const emailValue = String(checkout?.customerEmail || "").trim();
  const invalidOptionalEmail = publicMode && emailValue && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(emailValue);
  const missing = [];
  if (draftItems.length && publicMode && !checkout?.customerName?.trim()) missing.push("Please enter your name.");
  if (draftItems.length && publicMode && !checkout?.customerPhone?.trim()) missing.push("Please enter your phone number.");
  if (draftItems.length && invalidOptionalEmail) missing.push("Please enter a valid email address or leave email blank.");
  if (draftItems.length && isDelivery && publicMode && !checkout?.addressLine1?.trim()) missing.push("Please enter delivery address.");
  if (draftItems.length && isDelivery && publicMode && !checkout?.city?.trim()) missing.push("Please enter city.");
  if (draftItems.length && isDelivery && !publicMode && !fulfillmentDraft?.addressLine1?.trim()) missing.push("Please enter delivery address.");
  if (draftItems.length && isDelivery && !publicMode && !fulfillmentDraft?.city?.trim()) missing.push("Please enter city.");
  if (draftItems.length && !allowedTypes.includes(fulfillmentType)) missing.push("Please select a supported fulfillment option.");
  if (draftItems.length && publicMode) {
    for (const field of customFields) {
      const val = customValues[field.key] ?? field.defaultValue;
      const empty = val === undefined || val === null || val === "" || (Array.isArray(val) && val.length === 0);
      if (field.required && empty) {
        missing.push(`Please provide ${field.label}.`);
      }
    }
  }
  const draftCanConfirm = Boolean(draftItems.length) && draftOrder.canConfirm !== false && missing.length === 0 && compatibleMethods.length > 0;

  function updateDraftQuantity(item, value) {
    const nextQuantity = Math.max(1, Math.min(Number(value || 1), 99));
    setDraftQuantities?.((current) => ({ ...current, [item.itemId]: nextQuantity }));
  }

  function askForItem(prompt) {
    setMessageText?.(prompt);
  }

  if (!draftItems.length && !showEmpty) {
    return null;
  }

  return (
    <div className={compact ? "rounded-2xl border border-brand-100 bg-white p-3 shadow-card" : "rounded-[30px] border border-white/80 bg-white p-5 shadow-xl shadow-slate-200/70"}>
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-[10px] font-bold uppercase tracking-[0.22em] text-brand-700">Draft Order</div>
          <h2 className={compact ? "mt-1 text-base font-bold text-slate-950" : "mt-1 text-xl font-bold text-slate-950"}>Order summary</h2>
        </div>
        <span className={draftItems.length ? "rounded-full bg-brand-50 px-2 py-1 text-[10px] font-bold text-brand-700" : "rounded-full bg-slate-100 px-2 py-1 text-[10px] font-bold text-slate-500"}>
          {draftItems.length ? "Review" : "No draft"}
        </span>
      </div>

      {draftItems.length ? (
        <div className="mt-4 space-y-3">
          {draftItems.map((item) => (
            <DraftItemCard
              key={`${draftOrder.conversationId || draftOrder.tenantId || "draft"}-${item.itemId}-${item.selectedVariantIndex ?? "base"}`}
              compact={compact}
              item={item}
              quantity={draftOrder.reviewId ? item.quantity : (draftQuantities[item.itemId] || item.quantity)}
              onQuantityChange={draftOrder.reviewId ? undefined : updateDraftQuantity}
            />
          ))}

          {draftOrder.pricing?.total != null ? (
            <div className="rounded-2xl bg-slate-950 p-4 text-white">
              <div className="text-sm text-slate-300">{draftOrder.reviewId ? "Order total" : "Estimated total"}</div>
              <div className={compact ? "mt-1 text-xl font-bold" : "mt-1 text-2xl font-bold"}>{formatMoney(draftOrder.pricing.currency, draftOrder.pricing.total)}</div>
            </div>
          ) : null}

          {draftOrder.confirmationIssues?.length ? (
            <div className="rounded-2xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
              {draftOrder.confirmationIssues.map((issue) => <div key={issue}>{issue}</div>)}
            </div>
          ) : null}

          {missing.length ? (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
              {missing.map((item) => <div key={item}>{item}</div>)}
            </div>
          ) : null}

          <div className="rounded-2xl border border-slate-200 bg-slate-50 p-3">
            <div className="text-sm font-bold text-slate-950">Fulfillment</div>
            <select
              aria-label="Fulfillment"
              className="mt-2 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm"
              value={fulfillmentType}
              onChange={(event) => {
                if (publicMode) setCheckout?.((current) => ({ ...current, fulfillmentType: event.target.value }));
                else setFulfillmentDraft?.((current) => ({ ...current, type: event.target.value }));
              }}
            >
              {allowedTypes.map((type) => (
                <option key={type} value={type}>
                  {fulfillmentLabel(type)}
                </option>
              ))}
            </select>

            {publicMode ? (
              <div className={compact ? "mt-3 grid gap-2" : "mt-3 grid gap-2 md:grid-cols-3"}>
                <input className="rounded-xl border border-slate-200 px-3 py-2 text-sm" placeholder="Your name" value={checkout.customerName || ""} onChange={(event) => setCheckout?.((current) => ({ ...current, customerName: event.target.value }))} />
                <input className="rounded-xl border border-slate-200 px-3 py-2 text-sm" placeholder="Phone / WhatsApp number" value={checkout.customerPhone || ""} onChange={(event) => setCheckout?.((current) => ({ ...current, customerPhone: event.target.value }))} />
                <input type="email" className="rounded-xl border border-slate-200 px-3 py-2 text-sm" placeholder="Email (optional)" value={checkout.customerEmail || ""} onChange={(event) => setCheckout?.((current) => ({ ...current, customerEmail: event.target.value }))} />
              </div>
            ) : null}

            {isDelivery ? (
              <div className={compact ? "mt-3 grid gap-2" : "mt-3 grid gap-2 md:grid-cols-2"}>
                <input
                  className="rounded-xl border border-slate-200 px-3 py-2 text-sm"
                  placeholder="Delivery address"
                  value={publicMode ? checkout.addressLine1 || "" : fulfillmentDraft.addressLine1 || ""}
                  onChange={(event) => {
                    if (publicMode) setCheckout?.((current) => ({ ...current, addressLine1: event.target.value }));
                    else setFulfillmentDraft?.((current) => ({ ...current, addressLine1: event.target.value }));
                  }}
                />
                <input
                  className="rounded-xl border border-slate-200 px-3 py-2 text-sm"
                  placeholder="City"
                  value={publicMode ? checkout.city || "" : fulfillmentDraft.city || ""}
                  onChange={(event) => {
                    if (publicMode) setCheckout?.((current) => ({ ...current, city: event.target.value }));
                    else setFulfillmentDraft?.((current) => ({ ...current, city: event.target.value }));
                  }}
                />
              </div>
            ) : null}

            {publicMode && customFields.length > 0 ? (
              <div className="mt-3 space-y-2 border-t border-slate-200 pt-3">
                <div className="text-xs font-semibold text-slate-700">Additional business questions</div>
                <DynamicForm
                  fields={customFields}
                  values={customValues}
                  onChange={(values) => setCheckout?.((current) => ({ ...current, customFields: values }))}
                />
              </div>
            ) : null}
          </div>

          <CustomerPaymentInstructions
            compact={compact}
            options={filteredPaymentOptions}
            selectedMethod={selectedPaymentMethod}
            onChange={(value) => {
              if (publicMode) setCheckout?.((current) => ({ ...current, paymentMethod: value }));
              else setFulfillmentDraft?.((current) => ({ ...current, paymentMethod: value }));
            }}
          />

          {draftOrder.suggestedItems?.length ? (
            <div>
              <div className="text-sm font-bold text-slate-950">Product suggestions</div>
              <div className={compact ? "mt-3 grid gap-3" : "mt-3 grid gap-3 md:grid-cols-2"}>
                {draftOrder.suggestedItems.map((item) => (
                  <ProductSuggestionCard key={`suggested-${item.itemId}-${item.name}`} item={item} onAskForItem={askForItem} resolveUploadUrl={resolveUploadUrl} />
                ))}
              </div>
            </div>
          ) : null}

          <div className="grid gap-2">
            <button className="rounded-2xl bg-slate-950 px-4 py-3 text-sm font-bold text-white disabled:cursor-not-allowed disabled:opacity-50" disabled={isConfirming || !draftCanConfirm} onClick={onConfirmDraft} type="button">
              {!draftCanConfirm ? "Complete missing details" : isConfirming ? "Confirming..." : "Confirm order"}
            </button>
            {draftOrder.reviewId ? (
              <p className="text-xs text-slate-600">To change your items, update your cart in chat and check out again.</p>
            ) : (
              <button className="rounded-2xl border border-slate-200 px-4 py-3 text-sm font-bold text-slate-700" type="button" onClick={() => setMessageText?.("Cancel this draft order")}>
                Cancel draft
              </button>
            )}
          </div>
        </div>
      ) : (
        <div className="mt-4 rounded-2xl border border-dashed border-slate-200 bg-slate-50 p-3 text-xs leading-5 text-slate-600">
          No draft yet. Ask for an item or service and quantity to prepare an order.
        </div>
      )}
    </div>
  );
}

export function BusinessAiChatExperience({
  business,
  backLink,
  backLabel,
  messages = [],
  draftOrder = {},
  messageText,
  setMessageText,
  isSending,
  isConfirming,
  error,
  notice,
  onSubmitMessage,
  onConfirmDraft,
  draftQuantities = {},
  setDraftQuantities,
  fulfillmentDraft,
  setFulfillmentDraft,
  checkout,
  setCheckout,
  publicMode = false,
  resolveUploadUrl,
  accentClass = "text-brand-700",
  draftPlacement = "below",
}) {
  const scrollRef = useRef(null);
  const prompts = useMemo(() => quickPromptsForBusiness(business), [business]);
  const placeholder = useMemo(() => composerPlaceholderForBusiness(business), [business]);

  useEffect(() => {
    scrollRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, isSending]);

  return (
    <section className="mx-auto max-w-5xl space-y-5">
      <div className="min-w-0 overflow-hidden rounded-[30px] border border-white/80 bg-slate-100/80 shadow-2xl shadow-slate-200/70">
        <div className="border-b border-white/80 bg-white/90 p-5 backdrop-blur">
          {backLink ? <a className={`text-sm font-semibold ${accentClass}`} href={backLink}>{backLabel || "Back"}</a> : null}
          <div className="mt-4 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <div className="text-xs font-bold uppercase tracking-[0.24em] text-brand-700">AI Business Assistant</div>
              <h1 className="mt-2 text-2xl font-bold text-slate-950">Chat with {business.name}</h1>
              <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-600">
                {publicMode ? "Ask about products, prices, or delivery. Add items to your cart and say “checkout” to review your order."
                  : "Ask about products, prices, stock, delivery, and orders. I can guide you step by step and prepare a draft order."}
              </p>
            </div>
            <div className="rounded-2xl border border-green-100 bg-green-50 px-4 py-3 text-sm text-green-800">
              <div className="font-bold">Online</div>
              <div className="text-xs">AI Assistant active | {inferCategoryName(business)}</div>
            </div>
          </div>
        </div>

        {notice ? <div className="mx-5 mt-4 rounded-2xl border border-green-200 bg-green-50 px-4 py-3 text-sm text-green-700">{notice}</div> : null}
        {error ? <div className="mx-5 mt-4 rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</div> : null}

        <div className="flex h-[min(660px,calc(100vh-260px))] min-h-[520px] flex-col">
          <div className="flex-1 space-y-4 overflow-y-auto px-5 py-5">
            {!messages.length ? (
              <div className="rounded-[28px] border border-dashed border-brand-200 bg-white/80 p-6 text-center shadow-card">
                <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-brand-50 text-2xl">AI</div>
                <h2 className="mt-4 text-lg font-bold text-slate-950">Hi! I am the AI assistant for this business.</h2>
                <p className="mx-auto mt-2 max-w-md text-sm leading-6 text-slate-600">You can ask about products, prices, stock, delivery, or place an order.</p>
              </div>
            ) : null}
            {messages.map((message) => <MessageBubble key={message.id || `${message.sender}-${message.createdAt}-${message.messageText}`} message={message} />)}
            {isSending ? <TypingIndicator /> : null}
            <div ref={scrollRef} />
          </div>

          <form className="border-t border-white/80 bg-white/95 p-4" onSubmit={onSubmitMessage}>
            <div className="mb-3 flex gap-2 overflow-x-auto pb-1">
              {prompts.map((prompt) => (
                <button key={prompt} className="shrink-0 rounded-full border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-semibold text-slate-700 hover:border-brand-200 hover:bg-brand-50" type="button" onClick={() => setMessageText(prompt)}>
                  {prompt}
                </button>
              ))}
            </div>
            <div className="flex items-end gap-3">
              <textarea
                className="min-h-12 flex-1 resize-none rounded-2xl border border-slate-200 px-4 py-3 text-sm outline-none transition focus:border-slate-400 focus:shadow-xs"
                placeholder={placeholder}
                value={messageText}
                onChange={(event) => setMessageText(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    event.currentTarget.form?.requestSubmit();
                  }
                }}
              />
              <button className="rounded-2xl bg-gradient-to-br from-brand-600 to-cyan-600 px-5 py-3 text-sm font-bold text-white shadow-card disabled:cursor-not-allowed disabled:opacity-60" disabled={isSending || !messageText.trim()}>
                {isSending ? "Sending..." : "Send"}
              </button>
            </div>
          </form>
        </div>
      </div>

      {draftPlacement === "below" ? (
        <BusinessAiDraftOrderSummary
          checkout={checkout}
          draftOrder={draftOrder}
          draftQuantities={draftQuantities}
          fulfillmentDraft={fulfillmentDraft}
          isConfirming={isConfirming}
          onConfirmDraft={onConfirmDraft}
          publicMode={publicMode}
          resolveUploadUrl={resolveUploadUrl}
          setCheckout={setCheckout}
          business={business}
          setDraftQuantities={setDraftQuantities}
          setFulfillmentDraft={setFulfillmentDraft}
          setMessageText={setMessageText}
        />
      ) : null}
    </section>
  );
}
