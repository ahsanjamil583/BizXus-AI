import assert from "node:assert/strict";
import test from "node:test";
import { getDefaultPaymentMethod, getSelectedPaymentMethod } from "../src/components/payments/paymentMethods.js";

const options = { defaultMethod: "jazzcash", methods: [{ code: "jazzcash" }, { code: "cod" }, { code: "stripe_test" }, { code: "manual_bank" }] };
test("legacy defaults fall back to an allowed checkout method", () => {
  assert.equal(getDefaultPaymentMethod(options), "cod");
});
test("legacy methods cannot become the selected customer payment method", () => {
  assert.equal(getSelectedPaymentMethod(options, "manual_bank").code, "cod");
});
test("Stripe default and selection survive when enabled", () => {
  assert.equal(getDefaultPaymentMethod({ ...options, defaultMethod: "stripe_test" }), "stripe_test");
  assert.equal(getSelectedPaymentMethod(options, "stripe_test").code, "stripe_test");
});
test("disabled or missing Stripe leaves COD usable", () => {
  assert.equal(getDefaultPaymentMethod({ defaultMethod: "stripe_test", methods: [{ code: "cod" }], unavailableMethods: [{ code: "stripe_test" }] }), "cod");
  assert.equal(getDefaultPaymentMethod({ methods: [{ code: "easypaisa" }] }), "");
});
