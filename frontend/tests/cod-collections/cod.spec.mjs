import { test, expect } from "@playwright/test";

const password = "7!kRxZ9pL2wQv5sNd8";
async function login(page, role) {
  await page.goto(role === "customer" ? "/customer/login" : "/login");
  await page.getByLabel("Email", { exact: true }).fill(`preview-${role}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(role === "customer" ? /\/customer\/marketplace/ : role === "owner" ? /\/dashboard/ : /\/cashier/);
}
async function openOrder(page, number) {
  await page.goto(`/cashier/cod-collections?search=${number}`);
  await expect(page.getByRole("heading", { name: number, exact: true })).toBeVisible();
}
async function handover(page, amount) {
  await page.getByRole("button", { name: "Confirm cash received", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Amount actually received").fill(String(amount));
  await dialog.getByLabel("Rider name / handover reference (optional)").fill("Synthetic rider reference");
  await dialog.getByRole("button", { name: "Confirm cash received", exact: true }).click();
  await expect(dialog).toHaveCount(0);
}

test("cashier partial/full receipt agrees with owner, customer and order receipt", async ({ browser, page, baseURL }) => {
  await login(page, "cashier");
  await openOrder(page, "COD-UI-PARTIAL");
  await handover(page, 400);
  await expect(page.getByText("Cash partly received; remaining balance outstanding.", { exact: true })).toBeVisible();
  await expect(page.getByText("PKR 600.00", { exact: true })).toBeVisible();
  const customerContext = await browser.newContext({ baseURL });
  const customer = await customerContext.newPage();
  await login(customer, "customer");
  const orderId = await customer.evaluate(async () => {
    const { apiClient } = await import("/src/services/apiClient.js");
    const response = await apiClient.get("/customer/orders");
    return response.data.data.find((order) => order.transactionNumber === "COD-UI-PARTIAL").id;
  });
  await customer.goto(`/customer/orders/${orderId}`);
  await expect(customer.getByText("Cash partly received by the store. Remaining balance: PKR 600.00.", { exact: true })).toBeVisible();
  const ownerContext = await browser.newContext({ baseURL });
  const owner = await ownerContext.newPage();
  await login(owner, "owner");
  await owner.goto("/dashboard/payments");
  await expect(owner.getByRole("group", { name: "Outstanding payment for COD-UI-PARTIAL", exact: true })).toContainText("600");
  await handover(page, 600);
  await expect(page.getByRole("heading", { name: "COD-UI-PARTIAL", exact: true })).toHaveCount(0);
  await page.getByLabel("Collection filter").selectOption("collected");
  await expect(page.getByText("Cash received by the store.", { exact: true })).toBeVisible();
  await customer.reload();
  await expect(customer.getByText("Cash received by the store. No further payment is needed.", { exact: true })).toBeVisible();
  const receipt = await customer.evaluate(async (id) => {
    const { apiClient } = await import("/src/services/apiClient.js");
    const response = await apiClient.get(`/customer/transactions/${id}/receipt-link`);
    const html = await apiClient.get(`/receipts/${response.data.data.receiptToken}`);
    return html.data;
  }, orderId);
  expect(receipt).toContain("Cash received by the store.");
  expect(receipt).not.toContain("Synthetic rider reference");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => globalThis.document.documentElement.scrollWidth <= globalThis.innerWidth)).toBe(true);
  await page.screenshot({ path: "test-results/cod-cashier-mobile.png", fullPage: true });
  await customerContext.close(); await ownerContext.close();
});

test("owner grants COD permission; denied cashier cannot list orders beforehand", async ({ browser, page, baseURL }) => {
  await login(page, "denied");
  await expect(page.getByRole("link", { name: "COD Collections", exact: true })).toHaveCount(0);
  await page.goto("/cashier/cod-collections");
  await expect(page.getByText("Your owner has not enabled COD collections for this cashier.", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "COD-UI-WAITING", exact: true })).toHaveCount(0);
  const context = await browser.newContext({ baseURL });
  const owner = await context.newPage();
  await login(owner, "owner"); await owner.goto("/dashboard/cashiers");
  const staff = owner.getByRole("group", { name: "Cashier Denied Cashier", exact: true });
  await staff.getByRole("button", { name: "Edit Details", exact: true }).click();
  await owner.getByLabel("Collect COD cash", { exact: false }).check();
  await owner.getByRole("button", { name: "Save changes", exact: true }).click();
  await expect(owner.getByText("Cashier updated.", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("link", { name: "COD Collections", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "COD-UI-WAITING", exact: true })).toBeVisible();
  await openOrder(page, "COD-UI-WAITING");
  await expect(page.getByRole("button", { name: "Confirm cash received", exact: true })).toHaveCount(0);
  await context.close();
});

test("lost response after commit retries the same receipt after reload", async ({ page }) => {
  await login(page, "cashier"); await openOrder(page, "COD-UI-RETRY");
  let first = true;
  const keys = [];
  await page.route("**/cod-collections/*/receive", async (route) => {
    keys.push(route.request().postDataJSON().idempotencyKey);
    const response = await route.fetch();
    expect(response.status()).toBe(200);
    if (first) { first = false; await route.abort("failed"); } else await route.fulfill({ response });
  });
  await page.getByRole("button", { name: "Confirm cash received", exact: true }).click();
  await page.getByRole("dialog").getByLabel("Amount actually received").fill("400");
  await page.getByRole("dialog").getByRole("button", { name: "Confirm cash received", exact: true }).click();
  await expect(page.getByRole("button", { name: "Retry same receipt" })).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "Confirm cash received", exact: true }).click();
  await expect(page.getByRole("dialog").getByLabel("Amount actually received")).toBeDisabled();
  await page.getByRole("button", { name: "Retry same receipt" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByText("PKR 600.00", { exact: true })).toBeVisible();
  expect(keys).toHaveLength(2); expect(keys[0]).toBe(keys[1]);
});

test("owner retains full-balance COD confirmation", async ({ page }) => {
  await login(page, "owner"); await page.goto("/dashboard/payments");
  const order = page.getByRole("group", { name: "Outstanding payment for COD-UI-OWNER", exact: true });
  await order.getByRole("button", { name: "Mark cash collected", exact: true }).click();
  await expect(page.getByRole("dialog").getByLabel("Amount actually received")).toHaveValue("1000");
  await page.getByRole("dialog").getByRole("button", { name: "Confirm cash received", exact: true }).click();
  await expect(order).toHaveCount(0);
  await expect(page.getByText("Cash collection recorded.", { exact: true })).toBeVisible();
});
