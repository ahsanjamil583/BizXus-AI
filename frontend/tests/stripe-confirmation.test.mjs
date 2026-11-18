import assert from "node:assert/strict";
import test from "node:test";
import { setTimeout } from "node:timers";
import { confirmStripePayment } from "../src/utils/stripeConfirmation.js";

const unpaid = { id: "order", paymentStatus: "pending_verification", paymentPreference: { method: "stripe_test" } };
const paid = { ...unpaid, paymentStatus: "paid" };
const busy = { response: { status: 503, data: { detail: "This order is being updated. Please retry shortly." } } };

test("a temporary lock retries, then uses the backend's verified paid result", async () => {
  let attempts = 0;
  const delays = [];
  const result = await confirmStripePayment({
    verify: async () => { if (++attempts < 3) throw busy; return { providerStatus: "paid", transaction: paid }; },
    readOrder: async () => unpaid, wait: async (delay) => delays.push(delay),
  });
  assert.equal(result.phase, "confirmed");
  assert.equal(attempts, 3);
  assert.deepEqual(delays, [1000, 2000]);
});

test("a webhook-confirmed order overrides a temporary verification error immediately", async () => {
  const result = await confirmStripePayment({ verify: async () => { throw busy; }, readOrder: async () => paid });
  assert.equal(result.phase, "confirmed");
});

test("persistent contention stops after four attempts and stays pending", async () => {
  let attempts = 0;
  const result = await confirmStripePayment({ verify: async () => { attempts += 1; throw busy; }, readOrder: async () => unpaid, wait: async () => {} });
  assert.equal(result.phase, "pending");
  assert.equal(attempts, 4);
});

test("invalid session errors remain errors and are not automatically retried", async () => {
  let attempts = 0;
  const result = await confirmStripePayment({
    verify: async () => { attempts += 1; throw { response: { status: 422, data: { detail: "Invalid Stripe session." } } }; },
    readOrder: async () => unpaid,
  });
  assert.equal(result.phase, "error");
  assert.equal(result.message, "Invalid Stripe session.");
  assert.equal(attempts, 1);
});

test("an unverified success hint never marks an unpaid order confirmed", async () => {
  const result = await confirmStripePayment({ verify: async () => ({ providerStatus: "paid", transaction: unpaid }), readOrder: async () => unpaid, wait: async () => {} });
  assert.equal(result.phase, "pending");
});

test("paid COD data does not become a successful Stripe test payment", async () => {
  const result = await confirmStripePayment({ verify: async () => ({}), readOrder: async () => ({ ...paid, paymentPreference: { method: "cod" } }), wait: async () => {} });
  assert.equal(result.phase, "pending");
});

test("cancelling during the backoff clears the timer and prevents another request", async () => {
  const controller = new globalThis.AbortController();
  let attempts = 0;
  const result = confirmStripePayment({ verify: async () => { attempts += 1; throw busy; }, readOrder: async () => unpaid, signal: controller.signal });
  setTimeout(() => controller.abort(), 0);
  await assert.rejects(result, { name: "AbortError" });
  assert.equal(attempts, 1);
});

test("a verified sync result is usable even if the subsequent order read fails", async () => {
  const result = await confirmStripePayment({ verify: async () => ({ providerStatus: "paid", transaction: paid }), readOrder: async () => { throw new Error("Read unavailable"); } });
  assert.equal(result.phase, "confirmed");
});

test("terminal unpaid results do not retry or claim payment success", async () => {
  for (const status of ["expired", "failed", "cancelled"]) {
    const result = await confirmStripePayment({ verify: async () => ({ providerStatus: status }), readOrder: async () => unpaid, wait: async () => { assert.fail("Unexpected retry"); } });
    assert.equal(result.phase, "pending");
  }
});
