import { expect, test } from "@playwright/test";
/* global window */

const password = "7!kRxZ9pL2wQv5sNd8";
const previewPath = "/preview/businesses/preview-shop";

async function login(page, role) {
  await page.getByLabel("Email", { exact: true }).fill(`preview-${role}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}

test("owner/admin previews work in new tabs, stay read-only, recover expired sessions, and preserve approval", async ({ browser, baseURL }) => {
  const ownerContext = await browser.newContext({ baseURL });
  const owner = await ownerContext.newPage();
  const requests = [];
  ownerContext.on("request", (request) => requests.push({ url: request.url(), method: request.method() }));
  await owner.goto("/login");
  await login(owner, "owner");
  await expect(owner).toHaveURL(/\/dashboard(?:\/.*)?$/);
  await owner.goto("/dashboard/business");
  const profilePreview = owner.getByRole("link", { name: "Preview Storefront", exact: true }).first();
  await expect(profilePreview).toHaveAttribute("href", previewPath);
  const profilePopupPromise = owner.waitForEvent("popup");
  await profilePreview.click();
  const profilePopup = await profilePopupPromise;
  await expect(profilePopup.getByText("Preview — not published", { exact: true })).toBeVisible();
  await profilePopup.close();
  await owner.goto("/dashboard/public-website");
  const button = owner.getByRole("link", { name: "Preview Storefront", exact: true });
  await expect(button).toHaveAttribute("href", previewPath);
  requests.length = 0;
  const popupPromise = owner.waitForEvent("popup");
  await button.click();
  const preview = await popupPromise;
  await expect(preview).toHaveURL(new RegExp(`${previewPath}$`));
  await expect(preview.getByText("Preview — not published", { exact: true })).toBeVisible();
  await expect(preview.getByRole("heading", { name: "Saved storefront headline" })).toBeVisible();
  expect(await preview.evaluate(() => window.opener === null)).toBe(true);
  await expect(preview.getByRole("navigation").getByRole("link", { name: "AI Chat", exact: true })).toHaveCount(0);
  await preview.getByRole("navigation").getByRole("link", { name: "Menu", exact: true }).click();
  await expect(preview).toHaveURL(new RegExp(`${previewPath}/items$`));
  await preview.getByPlaceholder("Search items").fill("Widget");
  await preview.getByRole("button", { name: "Search", exact: true }).click();
  await preview.getByRole("link", { name: /Preview Widget/ }).click();
  await expect(preview).toHaveURL(new RegExp(`${previewPath}/items/[a-f0-9]{24}$`));
  await expect(preview.getByText("Read-only preview", { exact: true })).toBeVisible();
  await expect(preview.getByPlaceholder("Your name")).toHaveCount(0);
  await expect(preview.getByRole("button", { name: /Submit/ })).toHaveCount(0);
  await preview.reload();
  await expect(preview.getByRole("heading", { name: "Preview Widget" })).toBeVisible();
  await preview.getByRole("navigation").getByRole("link", { name: "About", exact: true }).click();
  await expect(preview).toHaveURL(new RegExp(`${previewPath}/about$`));
  await expect(preview.getByText("A saved storefront description for isolated preview verification.", { exact: true })).toBeVisible();
  await preview.getByRole("navigation").getByRole("link", { name: "Contact", exact: true }).click();
  await expect(preview).toHaveURL(new RegExp(`${previewPath}/contact$`));
  await expect(preview.getByRole("link", { name: /Start AI Chat|Go to Order Now/ })).toHaveCount(0);
  await preview.goto(previewPath + "/services");
  await expect(preview.getByRole("link", { name: /Preview Consultation/ })).toBeVisible();
  for (const path of ["/request", "/chat"]) {
    await preview.goto(previewPath + path);
    await expect(preview.getByText("Read-only preview", { exact: true })).toBeVisible();
    await expect(preview.locator("form")).toHaveCount(0);
  }
  // A copied payment return query must never trigger synchronization in preview.
  await preview.goto(previewPath + "?payment=stripe_success&order=test&session_id=test");
  await expect(preview.getByRole("heading", { name: "Saved storefront headline" })).toBeVisible();
  expect(requests.filter((request) => request.url.includes("/api/v1/public/businesses/"))).toEqual([]);
  expect(requests.filter((request) => request.url.includes("/api/v1/storefront-preview/") && request.method !== "GET")).toEqual([]);
  expect(requests.some((request) => /[?&](?:accessToken|refreshToken|access_token|refresh_token|token)=/.test(request.url))).toBe(false);

  const outsiderContext = await browser.newContext({ baseURL });
  const outsider = await outsiderContext.newPage();
  await outsider.goto("/businesses/preview-shop");
  await expect(outsider.getByRole("heading", { name: "Business unavailable" })).toBeVisible();
  await outsider.goto(previewPath);
  await expect(outsider.getByRole("heading", { name: "Sign in to preview" })).toBeVisible();
  await outsider.getByRole("link", { name: "Sign in", exact: true }).click();
  await login(outsider, "other");
  await expect(outsider).toHaveURL(new RegExp(`${previewPath}$`));
  await expect(outsider.getByText("Storefront preview unavailable or access denied.", { exact: true })).toBeVisible();
  await expect(outsider.getByRole("heading", { name: "Saved storefront headline" })).toHaveCount(0);

  // Revoke only the synthetic owner account's sessions, then exercise re-login.
  const session = (await (await ownerContext.request.post("/api/v1/auth/login", { data: { email: "preview-owner@example.com", password } })).json()).data;
  const revoked = await ownerContext.request.post("/api/v1/auth/logout", { headers: { Authorization: `Bearer ${session.accessToken}` } });
  expect(revoked.ok()).toBe(true);
  await preview.reload();
  await expect(preview.getByRole("heading", { name: "Sign in to preview" })).toBeVisible();
  await preview.getByRole("link", { name: "Sign in", exact: true }).click();
  await login(preview, "owner");
  await expect(preview).toHaveURL(new RegExp(`${previewPath}$`));
  await expect(preview.getByText("Preview — not published", { exact: true })).toBeVisible();

  const adminContext = await browser.newContext({ baseURL });
  const admin = await adminContext.newPage();
  await admin.goto("/login");
  await login(admin, "admin");
  await expect(admin).toHaveURL(/\/admin$/);
  await admin.goto("/admin/tenants");
  const adminPopupPromise = admin.waitForEvent("popup");
  await admin.getByRole("link", { name: "Preview store", exact: true }).first().click();
  const adminPreview = await adminPopupPromise;
  await expect(adminPreview).toHaveURL(new RegExp(`${previewPath}$`));
  await expect(adminPreview.getByText("Preview — not published", { exact: true })).toBeVisible();
  expect(await adminPreview.evaluate(() => window.opener === null)).toBe(true);
  await admin.getByRole("button", { name: "Approve & publish", exact: true }).click();
  await admin.getByRole("dialog").getByRole("button", { name: "Approve & publish", exact: true }).click();
  await expect(admin.getByRole("link", { name: "View live store", exact: true }).first()).toHaveAttribute("href", "/businesses/preview-shop");
  const publicPage = await outsiderContext.newPage();
  await publicPage.goto("/businesses/preview-shop");
  await expect(publicPage.getByRole("heading", { name: "Saved storefront headline" })).toBeVisible();
  await expect(publicPage.getByText("Preview — not published", { exact: true })).toHaveCount(0);
  await adminPreview.reload();
  await expect(adminPreview.getByText("Preview — read-only", { exact: true })).toBeVisible();
  await ownerContext.close();
  await outsiderContext.close();
  await adminContext.close();
});
