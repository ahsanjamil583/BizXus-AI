import { expect, test } from "@playwright/test";
import { spawnSync } from "node:child_process";
import process from "node:process";
import { URL } from "node:url";

function storedResult(recordId) {
  const code = `import json,os,re; from pymongo import MongoClient; from bson import ObjectId; name=os.environ['BIZXUS_PREVIEW_TEST_DB']; rid=os.environ['BIZXUS_RECORD']; assert re.fullmatch(r'bizxus_preview_test_[a-f0-9]{16}',name); c=MongoClient('mongodb://127.0.0.1:27017',serverSelectionTimeoutMS=3000); db=c[name]; r=db.payment_records.find_one({'_id':ObjectId(rid)}); o=db.transactions.find_one({'_id':r['transactionId']}); print(json.dumps({'paid':r['status']=='paid','orderPaid':o['paymentStatus']=='paid','webhooks':db.stripe_webhook_events.count_documents({'paymentRecordId':rid,'eventType':{'$in':['checkout.session.completed','checkout.session.async_payment_succeeded']},'status':'processed'})})); c.close()`;
  const result = spawnSync("python", ["-c", code], { env: { ...process.env, BIZXUS_RECORD: recordId }, encoding: "utf8", windowsHide: true });
  if (result.status !== 0) throw new Error("Could not read isolated sandbox verification state.");
  return JSON.parse(result.stdout);
}

async function login(page, role = "customer") {
  await page.goto(role === "customer" ? "/customer/login" : "/login");
  await page.getByLabel("Email", { exact: true }).fill(`preview-${role}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill("7!kRxZ9pL2wQv5sNd8");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(role === "customer" ? /\/customer(?:\/.*)?$/ : /\/dashboard(?:\/.*)?$/);
}

async function checkout(page) {
  await login(page);
  await page.evaluate(async () => {
    const { apiClient } = await import("/src/services/apiClient.js");
    const business = await apiClient.get("/customer/businesses/preview-shop");
    const catalog = await apiClient.get("/customer/businesses/preview-shop/items");
    const item = catalog.data.data.find((entry) => entry.name === "Preview Widget");
    await apiClient.post("/customer/cart/items", { tenantId: business.data.data.id, itemId: item.id, quantity: 2 });
  });
  await page.goto("/customer/cart");
  await page.getByRole("combobox", { name: "Payment", exact: true }).selectOption("stripe_test");
  await page.getByRole("button", { name: "Place order", exact: true }).click();
  await expect(page).toHaveURL(/https:\/\/checkout\.stripe\.com\//);
  const sessionId = new URL(page.url()).pathname.split("/").at(-1);
  expect(sessionId).toMatch(/^cs_test_/);
  const code = `import os,re; from pymongo import MongoClient; name=os.environ['BIZXUS_PREVIEW_TEST_DB']; assert re.fullmatch(r'bizxus_preview_test_[a-f0-9]{16}',name); c=MongoClient('mongodb://127.0.0.1:27017',serverSelectionTimeoutMS=3000); print(str(c[name].payment_records.find_one({'providerSessionId':os.environ['BIZXUS_STRIPE_SESSION']})['_id'])); c.close()`;
  const result = spawnSync("python", ["-c", code], { env: { ...process.env, BIZXUS_STRIPE_SESSION: sessionId }, encoding: "utf8", windowsHide: true });
  expect(result.status).toBe(0);
  return { sessionId, paymentRecordId: result.stdout.trim() };
}

async function fillOfficialCard(page, card = "4242424242424242") {
  const cardSelector = 'input[name="number"][autocomplete="cc-number"], input[name="cardNumber"]';
  await expect.poll(async () => {
    for (const frame of page.frames()) if (await frame.locator(cardSelector).count()) return true;
    return false;
  }, { timeout: 60000 }).toBe(true);
  let form;
  for (const frame of page.frames()) if (await frame.locator(cardSelector).count()) form = frame;
  await form.locator(cardSelector).first().fill(card);
  await form.getByPlaceholder("MM / YY", { exact: true }).fill("1234");
  await form.getByPlaceholder("Security code", { exact: true }).fill("123");
  await form.getByPlaceholder("First and last name", { exact: true }).fill("FYP Test Customer");
  return form;
}

test("official Stripe hosted test checkout and real webhook settlement", async ({ page }) => {
  const attempt = await checkout(page);
  const form = await fillOfficialCard(page);
  await form.getByRole("button", { name: "Pay", exact: true }).click({ timeout: 15000 });
  await expect(page).toHaveURL(/\/customer\/orders\//, { timeout: 60000 });
  await expect(page.getByText("Paid (Test)", { exact: true }).first()).toBeVisible();
  await expect.poll(() => storedResult(attempt.paymentRecordId), { timeout: 30000 }).toEqual({ paid: true, orderPaid: true, webhooks: 1 });
});

test("official Stripe declined card and checkout cancellation remain unpaid", async ({ page }) => {
  const attempt = await checkout(page);
  const form = await fillOfficialCard(page, "4000000000000002");
  await form.getByRole("button", { name: "Pay", exact: true }).click({ timeout: 15000 });
  await expect(form.getByText(/declined/i).first()).toBeVisible({ timeout: 30000 });
  expect(storedResult(attempt.paymentRecordId)).toEqual({ paid: false, orderPaid: false, webhooks: 0 });
  await page.getByRole("link", { name: /Back to/ }).click();
  await expect(page).toHaveURL(/payment=stripe_cancelled/);
  await expect(page.getByText(/Stripe payment was cancelled/)).toBeVisible();
  expect(storedResult(attempt.paymentRecordId).paid).toBe(false);
});

test("official Stripe payment settles through webhook after checkout tab closes before return", async ({ page, browser, baseURL }) => {
  const attempt = await checkout(page);
  const form = await fillOfficialCard(page);
  // Block the app return so neither its page nor its reconciliation API can settle it.
  let sawReturn;
  const returning = new Promise((resolve) => { sawReturn = resolve; });
  await page.route("http://127.0.0.1:15189/customer/orders/**", async (route) => { sawReturn(); await route.abort(); });
  await form.getByRole("button", { name: "Pay", exact: true }).click({ timeout: 15000 });
  await Promise.race([returning, page.waitForTimeout(60000).then(() => { throw new Error("Stripe did not attempt the application return."); })]);
  await page.close();
  await expect.poll(() => storedResult(attempt.paymentRecordId), { timeout: 30000 }).toEqual({ paid: true, orderPaid: true, webhooks: 1 });
  const owner = await browser.newPage({ baseURL });
  await login(owner, "owner");
  await owner.goto("/dashboard/payments");
  await expect(owner.getByText("Paid (Test)", { exact: true }).filter({ visible: true }).first()).toBeVisible();
  await owner.close();
});
