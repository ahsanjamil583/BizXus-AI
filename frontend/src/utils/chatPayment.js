// The backend creates the order first; retrying a payment must never submit the cart again.
export function needsChatStripe(order) {
  return order?.paymentPreference?.method === "stripe_test" &&
    ["order", "booking_request"].includes(order.transactionType) &&
    !["cancelled", "rejected", "refunded"].includes(order.status) &&
    !["paid", "refunded"].includes(order.paymentStatus);
}

export function stripeHostedUrl(value) {
  const url = new URL(value);
  if (url.protocol !== "https:" || url.host !== "checkout.stripe.com" || url.username || url.password) {
    throw new Error("Invalid Stripe hosted checkout address.");
  }
  return url.href;
}

const key = slug => `bizxus_guest_chat_payment_${slug}`;
export function getGuestChatPayment(slug, storage) {
  try {
    const value = JSON.parse((storage || globalThis.sessionStorage).getItem(key(slug)) || "null");
    return value?.id && value?.token ? value : null;
  } catch { return null; }
}
export function rememberGuestChatPayment(slug, order, storage) {
  if (!order?.id || !order?.paymentAccessToken) throw new Error("Missing guest order payment reference.");
  const value = { id: order.id, token: order.paymentAccessToken, number: order.transactionNumber || order.id, type: order.transactionType,
    ...(order.chatCheckout === false ? { canCancel: false } : {}) };
  try { (storage || globalThis.sessionStorage).setItem(key(slug), JSON.stringify(value)); } catch { /* In-memory retry remains available. */ }
  return value;
}
export function forgetGuestChatPayment(slug, id, storage) {
  try {
    const target = storage || globalThis.sessionStorage;
    if (getGuestChatPayment(slug, target)?.id === id) target.removeItem(key(slug));
  } catch { /* Storage is optional. */ }
}

// The server still revalidates prices and currency at review and confirmation.
export function eligibleChatPaymentMethods(options, lines = []) {
  const currencies = new Set(lines.map(line => String(line.currency || "").toUpperCase()).filter(Boolean));
  const hasPrices = lines.length > 0 && lines.every(line => line.unitPrice !== undefined || line.price !== undefined);
  const total = hasPrices
    ? lines.reduce((sum, line) => sum + Number(line.unitPrice ?? line.price ?? 0) * Number(line.quantity ?? 1), 0)
    : null;
  return (options?.methods || []).filter(method => {
    if (method.code === "cod") return true;
    if (method.code !== "stripe_test") return false;
    if (currencies.size > 1) return false;
    if (method.currency && currencies.size && !currencies.has(method.currency.toUpperCase())) return false;
    if (method.minimumAmount != null && total !== null && total < Number(method.minimumAmount)) return false;
    return true;
  });
}

export function resolveFulfillmentRules(business = {}) {
  const rawAllowed = business?.fulfillmentRules?.allowedTypes;
  const allowedTypes = Array.isArray(rawAllowed) && rawAllowed.length ? rawAllowed : ["none"];
  const rawDefault = business?.fulfillmentRules?.defaultType;
  const defaultType = allowedTypes.includes(rawDefault) ? rawDefault : allowedTypes[0];
  return { allowedTypes, defaultType };
}

export function resolveSelectedFulfillmentType(selected, business = {}, draftOrder = {}) {
  const { allowedTypes, defaultType } = resolveFulfillmentRules(business);
  if (selected && allowedTypes.includes(selected)) return selected;
  const draftType = draftOrder?.fulfillmentPreference?.type;
  if (draftType && allowedTypes.includes(draftType)) return draftType;
  return defaultType;
}
