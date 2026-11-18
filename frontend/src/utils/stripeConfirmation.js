import { getApiErrorMessage } from "../services/apiError.js";

const RETRY_DELAYS = [1000, 2000, 4000];

function assertActive(signal) {
  if (signal?.aborted) throw new DOMException("Payment confirmation cancelled.", "AbortError");
}

function waitForRetry(ms, signal) {
  assertActive(signal);
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { signal?.removeEventListener("abort", abort); resolve(); }, ms);
    function abort() {
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
      reject(new DOMException("Payment confirmation cancelled.", "AbortError"));
    }
    signal?.addEventListener("abort", abort, { once: true });
  });
}

function isTemporary(error) {
  const status = error?.response?.status;
  const detail = error?.response?.data?.detail;
  return (!error?.response || [408, 429, 502, 504].includes(status)
    || ([409, 503].includes(status) && (detail?.code === "ORDER_UPDATE_IN_PROGRESS"
      || /order is being updated/i.test(typeof detail === "string" ? detail : detail?.message || ""))));
}

export const STRIPE_CONFIRMED = "Payment successful. Your order is Paid (Test).";
export const STRIPE_PENDING = "Payment confirmation is pending. You can check its status again shortly.";

// Both sources are authenticated backend reads. A Stripe return URL alone never
// confirms payment. Retry only bounded, temporary failures and stop on navigation.
export async function confirmStripePayment({ verify, readOrder, signal, wait = waitForRetry }) {
  for (let attempt = 0; attempt <= RETRY_DELAYS.length; attempt += 1) {
    assertActive(signal);
    let result;
    let failure;
    try { result = await verify(); } catch (error) { failure = error; }
    assertActive(signal);
    let order;
    try { order = await readOrder(); } catch { /* A later webhook/poll can still recover a read failure. */ }
    assertActive(signal);
    if (order?.paymentStatus === "paid" && order.paymentPreference?.method === "stripe_test") return { phase: "confirmed", message: STRIPE_CONFIRMED, order };
    if (result?.providerStatus === "paid" && result.transaction?.paymentStatus === "paid") {
      return { phase: "confirmed", message: STRIPE_CONFIRMED, order: result.transaction };
    }
    if (failure && !isTemporary(failure)) {
      return { phase: "error", message: getApiErrorMessage(failure, "Payment could not be verified. Please check its status again.") };
    }
    if (["expired", "failed", "rejected", "cancelled"].includes(result?.providerStatus)) {
      return { phase: "pending", message: "This payment has not been confirmed. Check its status or retry payment from this order." };
    }
    if (attempt < RETRY_DELAYS.length) await wait(RETRY_DELAYS[attempt], signal);
  }
  return { phase: "pending", message: STRIPE_PENDING };
}
