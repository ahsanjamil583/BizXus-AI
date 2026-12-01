import { expect, test } from "@playwright/test";

const password = "7!kRxZ9pL2wQv5sNd8";
async function login(page, role, path = "/login") {
  await page.goto(path);
  await page.getByLabel("Email", { exact: true }).fill(`preview-${role}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}

test("Stripe stays in the same tab and verified mock webhook updates owner and customer", async ({ browser, baseURL }) => {
  const customerContext = await browser.newContext({ baseURL });
  const customer = await customerContext.newPage();
  await login(customer, "customer", "/customer/login");
  await expect(customer).toHaveURL(/\/customer\/(?!login)/);
  // Add through the authenticated API to focus UI coverage on checkout/payment.
  const { tenant, item } = await customer.evaluate(async () => {
    const { apiClient } = await import("/src/services/apiClient.js");
    const business = await apiClient.get("/customer/businesses/preview-shop");
    const catalog = await apiClient.get("/customer/businesses/preview-shop/items");
    return { tenant: business.data.data, item: catalog.data.data.find((entry) => entry.name === "Preview Widget") };
  });
  expect(tenant).toBeTruthy();
  expect(item).toBeTruthy();
  // JWT remains session-scoped; request contexts do not automatically send it.
  const added = await customer.evaluate(async ({ tenantId, itemId }) => {
    const { apiClient } = await import("/src/services/apiClient.js");
    const response = await apiClient.post("/customer/cart/items", { tenantId, itemId, quantity: 2 });
    return response.status;
  }, { tenantId: tenant.id, itemId: item.id });
  expect(added).toBe(200);
  await customer.goto("/customer/cart");
  const payment = customer.getByRole("combobox", { name: "Payment", exact: true });
  await expect(payment.locator("option")).toHaveText(["Cash on Delivery", "Stripe (Test)"]);
  await payment.selectOption("stripe_test");
  await customerContext.route("https://checkout.stripe.com/**", (route) => route.fulfill({ contentType: "text/html", body: "<h1>Mock Stripe Checkout — automated UI fixture</h1>" }));
  await customer.getByRole("button", { name: "Place order", exact: true }).click();
  await expect(customer).toHaveURL(/https:\/\/checkout\.stripe\.com\//);
  expect(customerContext.pages()).toHaveLength(1);
  const sessionId = customer.url().split("/").at(-1);
  await customer.close();
  const ownerContext = await browser.newContext({ baseURL });
  const owner = await ownerContext.newPage();
  await login(owner, "owner");
  await expect(owner).toHaveURL(/\/dashboard(?:\/.*)?$/);
  await owner.goto("/dashboard/payments");
  await expect(owner.getByText("Stripe pending (Test)", { exact: true }).first()).toBeVisible();
  await expect(owner.getByText("Stripe verifies this payment automatically. No manual payment entry or approval is needed.", { exact: true })).toBeVisible();
  await expect(owner.getByRole("button", { name: "Record Payment", exact: true })).toHaveCount(0);
  const result = await customerContext.request.post(`http://127.0.0.1:18189/__test__/stripe/${sessionId}/paid`);
  expect(result.status()).toBe(200);
  await expect(owner.getByText("Paid (Test)", { exact: true }).first()).toBeVisible();
  const tracking = await customerContext.newPage();
  await login(tracking, "customer", "/customer/login");
  await tracking.goto("/customer/orders");
  await expect(tracking.getByText("Paid (Test)", { exact: true }).filter({ visible: true }).first()).toBeVisible();
  await customerContext.close();
  await ownerContext.close();
});

async function preparePendingStripeOrder(page) {
  await login(page, "customer", "/customer/login");
  await expect(page).toHaveURL(/\/customer\/(?!login)/);
  return page.evaluate(async () => {
    const { apiClient } = await import("/src/services/apiClient.js");
    const business = await apiClient.get("/customer/businesses/preview-shop");
    const catalog = await apiClient.get("/customer/businesses/preview-shop/items");
    const item = catalog.data.data.find((entry) => entry.name === "Preview Widget");
    await apiClient.post("/customer/cart/items", { tenantId: business.data.data.id, itemId: item.id, quantity: 1 });
    const response = await apiClient.post("/customer/transactions", { tenantId: business.data.data.id, paymentMethod: "stripe_test", fulfillment: { type: "none" } });
    const orderId = response.data.data.id;
    const checkout = await apiClient.post(`/customer/transactions/${orderId}/stripe-checkout`, {});
    return { orderId, ...checkout.data.data };
  });
}

test("Stripe return retries a busy order and shows verified success without a red error or refresh", async ({ page }) => {
  const attempt = await preparePendingStripeOrder(page);
  let requests = 0;
  await page.route("**/api/v1/customer/transactions/*/stripe-checkout/sync", async (route) => {
    requests += 1;
    if (requests < 3) {
      await route.fulfill({ status: 503, json: { detail: "This order is being updated. Please retry shortly." } });
    } else {
      const result = await page.request.post(`http://127.0.0.1:18189/__test__/stripe/${attempt.sessionId}/paid`);
      expect(result.status()).toBe(200);
      await route.continue();
    }
  });
  await page.goto(`/customer/orders/${attempt.orderId}?payment=stripe_success&session_id=${attempt.sessionId}`);
  await expect(page.getByText("Confirming your payment…", { exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByText("Payment successful. Your order is Paid (Test).", { exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByText("Paid (Test)", { exact: true }).first()).toBeVisible();
  expect(requests).toBeGreaterThanOrEqual(3);
});

test("prolonged contention becomes pending and a later webhook clears it through polling", async ({ page }) => {
  const attempt = await preparePendingStripeOrder(page);
  let requests = 0;
  await page.route("**/api/v1/customer/transactions/*/stripe-checkout/sync", async (route) => {
    requests += 1;
    await route.fulfill({ status: 503, json: { detail: "This order is being updated. Please retry shortly." } });
  });
  await page.goto(`/customer/orders/${attempt.orderId}?payment=stripe_success&session_id=${attempt.sessionId}`);
  await expect(page.getByText("Payment confirmation is pending. You can check its status again shortly.", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Check Stripe payment status", exact: true })).toBeEnabled();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(requests).toBeLessThanOrEqual(5); // StrictMode may cancel one initial request.
  const result = await page.request.post(`http://127.0.0.1:18189/__test__/stripe/${attempt.sessionId}/paid`);
  expect(result.status()).toBe(200);
  await expect(page.getByText("Payment successful. Your order is Paid (Test).", { exact: true })).toBeVisible();
  await expect(page.getByText("Payment confirmation is pending. You can check its status again shortly.", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("owner cash collection is offered only for completed COD; legacy bank and Stripe have no manual form", async ({ page }) => {
  await login(page, "owner");
  await expect(page).toHaveURL(/\/dashboard(?:\/.*)?$/);
  await page.goto("/dashboard/payments");
  const delivered = page.getByRole("group", { name: "Outstanding payment for UI-COD-COMPLETED", exact: true });
  const due = page.getByRole("group", { name: "Outstanding payment for UI-COD-DUE", exact: true });
  const legacy = page.getByRole("group", { name: "Outstanding payment for UI-LEGACY-BANK", exact: true });
  await expect(delivered.getByRole("button", { name: "Mark cash collected", exact: true })).toBeVisible();
  await expect(due.getByRole("button", { name: "Mark cash collected", exact: true })).toHaveCount(0);
  await expect(legacy.getByRole("button", { name: /Record Payment|Mark cash collected|Save & Mark as Paid/ })).toHaveCount(0);
  await expect(legacy.getByText("Historical payment method. See the existing payment records below.", { exact: true })).toBeVisible();
  await expect(page.getByText("Enter Received Payment Details", { exact: true })).toHaveCount(0);
  await delivered.getByRole("button", { name: "Mark cash collected", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Confirm cash received", exact: true }).click();
  await expect(delivered).toHaveCount(0);
  await expect(page.getByRole("row").filter({ hasText: "UI-COD-COMPLETED" })).toContainText("Paid");
});
