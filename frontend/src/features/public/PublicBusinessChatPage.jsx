import { useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";

import { BusinessAiChatExperience } from "../../components/chat/BusinessAiChatExperience.jsx";
import { BusinessAiBasketPanel } from "../../components/chat/BusinessAiBasketPanel.jsx";
import { createPublicStripeCheckout, createPublicOrder, getPublicChatState, sendPublicChatMessage, resolveUploadUrl } from "../../services/publicWebsiteApi.js";
import { buildPublicSiteModel, PublicLoadingState, PublicUnavailableState, PublicWebsiteFrame } from "./publicWebsiteShared.jsx";
import { GuestChatPaymentPanel } from "../../components/chat/GuestChatPaymentPanel.jsx";
import { getGuestChatPayment, rememberGuestChatPayment, needsChatStripe, stripeHostedUrl, eligibleChatPaymentMethods, resolveSelectedFulfillmentType } from "../../utils/chatPayment.js";
import { getApiErrorMessage } from "../../services/apiError.js";

const emptyReply = { tenant: null, conversation: null, messages: [], draftOrder: {} };

export function PublicBusinessChatPage() {
  const { tenantSlug } = useParams();
  const storageKey = useMemo(() => `bizxus_public_chat_${tenantSlug}`, [tenantSlug]);
  const pendingSubmit = useRef(false);
  const [pendingPayment, setPendingPayment] = useState(() => getGuestChatPayment(tenantSlug));
  const [chatState, setChatState] = useState(emptyReply);
  const [messageText, setMessageText] = useState("");
  const [isSending, setIsSending] = useState(false);
  const [isConfirming, setIsConfirming] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [draftQuantities, setDraftQuantities] = useState({});
  const [checkout, setCheckout] = useState({ customerName: "", customerPhone: "", customerEmail: "", fulfillmentType: "", paymentMethod: "", addressLine1: "", city: "", customFields: {} });

  useEffect(() => {
    async function loadChat() {
      setError("");
      try {
        const conversationId = localStorage.getItem(storageKey);
        const data = await getPublicChatState(tenantSlug, conversationId);
        if (data.conversation?.id) localStorage.setItem(storageKey, data.conversation.id);
        setChatState(data);
      } catch (requestError) {
        setError(getApiErrorMessage(requestError, "Unable to load public AI chat. Please refresh and try again."));
      }
    }

    setPendingPayment(getGuestChatPayment(tenantSlug));
    loadChat();
  }, [storageKey, tenantSlug]);

  async function submitMessage(event) {
    event.preventDefault();
    if (!messageText.trim()) return;
    setIsSending(true);
    setError("");
    setNotice("");
    try {
      const data = await sendPublicChatMessage(tenantSlug, {
        messageText: messageText.trim(),
        conversationId: chatState.conversation?.id || localStorage.getItem(storageKey),
      });
      if (data.conversation?.id) localStorage.setItem(storageKey, data.conversation.id);
      setChatState(data);
      setDraftQuantities({});
      setMessageText("");
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Something went wrong while asking the assistant. Please try again."));
    } finally {
      setIsSending(false);
    }
  }

  async function confirmPublicDraft() {
    if (pendingSubmit.current || pendingPayment || !chatState.draftOrder?.items?.length || chatState.draftOrder.canConfirm === false) return;
    const fulfillmentType = resolveSelectedFulfillmentType(checkout.fulfillmentType, chatState.tenant, chatState.draftOrder);
    const compatibleMethods = eligibleChatPaymentMethods(chatState.tenant?.paymentOptions || {}, chatState.draftOrder.items || []);
    const selectedPaymentMethod = compatibleMethods.some((m) => m.code === checkout.paymentMethod)
      ? checkout.paymentMethod
      : (compatibleMethods.some((m) => m.code === chatState.tenant?.paymentOptions?.defaultMethod)
        ? chatState.tenant.paymentOptions.defaultMethod
        : compatibleMethods[0]?.code || "");
    const emailTrimmed = checkout.customerEmail.trim();
    if (!checkout.customerName.trim()) {
      setError("Unable to confirm order because customer name is missing.");
      return;
    }
    if (!checkout.customerPhone.trim()) {
      setError("Unable to confirm order because phone number is missing.");
      return;
    }
    if (emailTrimmed && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(emailTrimmed)) {
      setError("Enter a valid email address or leave email blank.");
      return;
    }
    if (fulfillmentType === "delivery" && !checkout.addressLine1.trim()) {
      setError("Unable to confirm order because delivery address is missing.");
      return;
    }
    if (fulfillmentType === "delivery" && !checkout.city.trim()) {
      setError("Unable to confirm order because city is missing.");
      return;
    }
    if (!selectedPaymentMethod) {
      setError("No compatible payment method is available for this order.");
      return;
    }
    const customFields = (chatState.tenant?.transactionCustomFields || []).filter((f) => f.showInForm !== false);
    const customPayload = {};
    for (const field of customFields) {
      const value = checkout.customFields?.[field.key] ?? field.defaultValue;
      const isEmpty = value === undefined || value === null || value === "" || (Array.isArray(value) && value.length === 0);
      if (field.required && isEmpty) {
        setError(`Please provide ${field.label}.`);
        return;
      }
      if (!isEmpty) customPayload[field.key] = value;
    }
    pendingSubmit.current = true;
    setIsConfirming(true);
    setError("");
    setNotice("");
    try {
      const order = await createPublicOrder(tenantSlug, {
        customerName: checkout.customerName.trim(),
        customerPhone: checkout.customerPhone.trim(),
        customerEmail: emailTrimmed,
        conversationId: chatState.conversation?.id || localStorage.getItem(storageKey),
        transactionType: chatState.draftOrder.transactionType || "auto",
        paymentMethod: selectedPaymentMethod,
        items: chatState.draftOrder.items.map((item) => ({
          itemId: item.itemId,
          // Clamped like the customer pages; the API caps a line at 99 and rejects 0.
          quantity: Math.max(1, Math.min(99, Math.floor(Number(draftQuantities[item.itemId] || item.quantity) || 1))),
          selectedVariantIndex: item.selectedVariantIndex ?? null,
          selectedVariantName: item.selectedVariantName || "",
          selectedOptions: item.selectedOptions || {},
          variantSku: item.variantSku || "",
        })),
        fulfillment: {
          type: fulfillmentType,
          address: fulfillmentType === "delivery" ? { line1: checkout.addressLine1, city: checkout.city } : {},
        },
        notes: "Confirmed from public AI chat.",
        customFields: customPayload,
      });
      setNotice(`Your order has been confirmed. Order number: ${order.transactionNumber || order.id}.`);
      // Order creation succeeded; payment startup is a separate operation. Preserve
      // the exact order capability before leaving the page, even if Stripe fails.
      let payment = null;
      if (needsChatStripe(order)) {
        try {
          payment = rememberGuestChatPayment(tenantSlug, order);
          setPendingPayment(payment);
        } catch {
          setNotice(`Order ${order.transactionNumber || order.id} was created, but its payment reference is unavailable. Contact the business; do not submit the same order again.`);
        }
      }
      try {
        const refreshed = await getPublicChatState(tenantSlug, chatState.conversation?.id || localStorage.getItem(storageKey));
        setChatState(refreshed);
      } catch { setChatState(old => ({...old, draftOrder: {}})); }
      if (payment) {
        try {
          const session = await createPublicStripeCheckout(tenantSlug, payment.id, {orderAccessToken: payment.token});
          window.location.assign(stripeHostedUrl(session.checkoutUrl));
        } catch (stripeErr) {
          if (stripeErr?.response?.status === 422) {
            setError(getApiErrorMessage(stripeErr, "Stripe could not accept this payment request. Cancel this unpaid order or contact the business."));
          } else {
            setNotice("Your order was created. Stripe could not open; use the payment panel to retry this same order.");
          }
        }
      }
    } catch (requestError) {
      setError(getApiErrorMessage(requestError, "Something went wrong while creating your order. Please try again."));
    } finally {
      pendingSubmit.current = false;
      setIsConfirming(false);
    }
  }

  const business = chatState.tenant;
  const draftOrder = chatState.draftOrder || {};

  if (error && !business) {
    return <PublicUnavailableState title="Public AI chat unavailable" error={error} />;
  }

  if (!business) {
    return <PublicLoadingState label="Loading public AI chat..." />;
  }

  const siteModel = buildPublicSiteModel(business, draftOrder.items || []);

  return (
    <PublicWebsiteFrame business={business} currentPage="chat" siteModel={siteModel}>
      <div className="mx-auto max-w-7xl px-5 py-10">
        {pendingPayment && <GuestChatPaymentPanel key={pendingPayment.id} slug={tenantSlug} payment={pendingPayment} onResolved={message => { setPendingPayment(null); setNotice(message); }} />}
        {/* A visitor with no account still gets a basket, held on the conversation. */}
        {chatState.basket?.kind ? (
          <div className="mb-4 max-w-md">
            <BusinessAiBasketPanel
              basket={chatState.basket}
              compact
              readiness={chatState.checkoutReadiness || {}}
            />
          </div>
        ) : null}
        <BusinessAiChatExperience
          accentClass="text-brand-700"
          business={business}
          checkout={checkout}
          draftOrder={draftOrder}
          draftQuantities={draftQuantities}
          error={error}
          isConfirming={isConfirming || Boolean(pendingPayment)}
          isSending={isSending}
          messageText={messageText}
          messages={chatState.messages || []}
          notice={notice}
          onConfirmDraft={confirmPublicDraft}
          onSubmitMessage={submitMessage}
          publicMode
          resolveUploadUrl={resolveUploadUrl}
          setCheckout={setCheckout}
          setDraftQuantities={setDraftQuantities}
          setMessageText={setMessageText}
        />
      </div>
    </PublicWebsiteFrame>
  );
}
