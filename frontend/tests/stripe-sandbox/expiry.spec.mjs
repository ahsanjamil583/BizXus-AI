import { expect, test } from "@playwright/test";
import { spawnSync } from "node:child_process";
import process from "node:process";

test("official Stripe test API expiry delivers a signed webhook to the isolated backend", async ({ page }) => {
  await page.goto("/customer/login");
  await page.getByLabel("Email", { exact: true }).fill("preview-customer@example.com");
  await page.getByLabel("Password", { exact: true }).fill("7!kRxZ9pL2wQv5sNd8");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(/\/customer(?:\/.*)?$/);
  const checkout = await page.evaluate(async () => {
    const { apiClient } = await import("/src/services/apiClient.js");
    const business = await apiClient.get("/customer/businesses/preview-shop");
    const catalog = await apiClient.get("/customer/businesses/preview-shop/items");
    const item = catalog.data.data.find((entry) => entry.name === "Preview Widget");
    await apiClient.post("/customer/cart/items", { tenantId: business.data.data.id, itemId: item.id, quantity: 2 });
    const order = await apiClient.post("/customer/transactions", { tenantId: business.data.data.id, paymentMethod: "stripe_test", fulfillment: { type: "none" } });
    const session = await apiClient.post(`/customer/transactions/${order.data.data.id}/stripe-checkout`, {});
    return { ...session.data.data, orderId: order.data.data.id };
  });
  expect(checkout.sessionId).toMatch(/^cs_test_/);
  const code = `import os,re,json,httpx; from app.core.config import settings; sid=os.environ['BIZXUS_STRIPE_SESSION']; assert re.fullmatch(r'cs_test_[A-Za-z0-9_]+',sid) and settings.stripe_test_ready; c=httpx.Client(auth=(settings.stripe_secret_key,''),timeout=20); s=c.get('https://api.stripe.com/v1/checkout/sessions/'+sid); s.raise_for_status(); assert s.json()['livemode'] is False; r=c.post('https://api.stripe.com/v1/checkout/sessions/'+sid+'/expire'); r.raise_for_status(); print(json.dumps({'status':r.json()['status'],'livemode':r.json()['livemode']})); c.close()`;
  const expired = spawnSync("python", ["-c", code], { cwd: "../backend", env: { ...process.env, BIZXUS_STRIPE_SESSION: checkout.sessionId }, encoding: "utf8", windowsHide: true });
  expect(expired.status, "Official sandbox expiry API request must succeed").toBe(0);
  expect(JSON.parse(expired.stdout)).toEqual({ status: "expired", livemode: false });
  const query = `import os,json,re; from pymongo import MongoClient; from bson import ObjectId; name=os.environ['BIZXUS_PREVIEW_TEST_DB']; rid=os.environ['BIZXUS_RECORD']; assert re.fullmatch(r'bizxus_preview_test_[a-f0-9]{16}',name); c=MongoClient('mongodb://127.0.0.1:27017'); db=c[name]; r=db.payment_records.find_one({'_id':ObjectId(rid)}); print(json.dumps({'status':r['status'],'webhooks':db.stripe_webhook_events.count_documents({'paymentRecordId':rid,'eventType':'checkout.session.expired','status':'processed'})})); c.close()`;
  await expect.poll(() => {
    const result = spawnSync("python", ["-c", query], { env: { ...process.env, BIZXUS_RECORD: checkout.paymentRecordId }, encoding: "utf8", windowsHide: true });
    if (result.status !== 0) throw new Error("Could not inspect isolated webhook state.");
    return JSON.parse(result.stdout);
  }, { timeout: 40000, intervals: [1000, 2000] }).toEqual({ status: "expired", webhooks: 1 });
  const state = await page.evaluate(async (orderId) => {
    const { apiClient } = await import("/src/services/apiClient.js");
    const response = await apiClient.get(`/customer/transactions/${orderId}`);
    return response.data.data;
  }, checkout.orderId);
  expect(state.paymentStatus).not.toBe("paid");
  expect(state.paymentSummary.paid).toBe(0);
});
