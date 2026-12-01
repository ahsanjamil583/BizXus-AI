import { expect, test } from "@playwright/test";

const password = "7!kRxZ9pL2wQv5sNd8";
const previewPath = "/preview/businesses/preview-shop";

async function localContext(browser, baseURL) {
  const context = await browser.newContext({ baseURL });
  await context.route("https://**", (route) => route.abort());
  return context;
}

async function login(page, role) {
  await page.getByLabel("Email", { exact: true }).fill(`preview-${role}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}

test("owner/admin previews work in new tabs, stay read-only, recover expired sessions, and preserve approval", async ({ browser, baseURL }) => {
  const ownerContext = await localContext(browser, baseURL);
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

  const outsiderContext = await localContext(browser, baseURL);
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

  const adminContext = await localContext(browser, baseURL);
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

test("saving homepage visibility updates the live storefront and read-only preview", async ({ browser, baseURL, request }) => {
  const ownerContext = await localContext(browser, baseURL);
  const owner = await ownerContext.newPage();
  await owner.goto("/login");
  await login(owner, "owner");
  await expect(owner).toHaveURL(/\/dashboard(?:\/.*)?$/);

  const adminContext = await localContext(browser, baseURL);
  const adminPreview = await adminContext.newPage();
  await adminPreview.goto("/login");
  await login(adminPreview, "admin");
  await expect(adminPreview).toHaveURL(/\/admin$/);
  const publicBusiness = await request.get("/api/v1/public/businesses/preview-shop");
  if (publicBusiness.status() === 404) {
    await adminPreview.goto("/admin/tenants");
    await adminPreview.getByRole("button", { name: "Approve & publish", exact: true }).click();
    await adminPreview.getByRole("dialog").getByRole("button", { name: "Approve & publish", exact: true }).click();
    await expect(adminPreview.getByRole("link", { name: "View live store", exact: true }).first()).toHaveAttribute("href", "/businesses/preview-shop");
  } else {
    expect(publicBusiness.ok()).toBe(true);
  }
  await adminPreview.goto(previewPath);
  const visitorContext = await localContext(browser, baseURL);
  const publicPage = await visitorContext.newPage();
  await publicPage.goto("/businesses/preview-shop");

  await test.step("saved homepage sections match on the live storefront and the read-only preview", async () => {
    await expect(publicPage.getByRole("link", { name: /Preview Widget/ })).toBeVisible();
    await owner.goto("/dashboard/public-website");
    const sectionRow = (name) => owner.getByRole("listitem").filter({ has: owner.getByText(name, { exact: true }) });
    await owner.getByRole("button", { name: /Show All Page Sections/ }).click();
    for (const title of ["Quick highlights", "Your products", "Order or booking form", "How to reach you"]) {
      await sectionRow(title).getByRole("button", { name: "Hide", exact: true }).click();
    }
    await owner.getByRole("button", { name: "Your services", exact: true }).click();
    const saveSettings = async () => {
      await owner.getByRole("button", { name: "Save changes", exact: true }).click();
      await expect(owner.getByText("Saved. Your website is up to date.", { exact: true })).toBeVisible();
    };
    await saveSettings();
    await owner.reload();
    await expect(sectionRow("Your products").getByRole("button", { name: "Show", exact: true })).toBeVisible();

    for (const page of [adminPreview, publicPage]) {
      await page.reload();
      const home = page.getByRole("main");
      await expect(home.getByRole("heading", { name: "Saved storefront headline" })).toBeVisible();
      await expect(home.getByRole("link", { name: /Preview Consultation/ })).toBeVisible();
      await expect(home.getByRole("link", { name: /Preview Widget/ })).toHaveCount(0);
      await expect(home.getByText("Bundles", { exact: true })).toHaveCount(0);
      await expect(home.getByText("preview-owner@example.com", { exact: true })).toHaveCount(0);
      await expect(home.getByRole("heading", { name: "Reach the business directly" })).toHaveCount(0);
      await expect(home.getByRole("heading", { name: "Place an order or send a request" })).toHaveCount(0);
      await expect(home.getByRole("link", { name: /Order Now|Preview form/ })).toHaveCount(0);
      await page.getByRole("navigation").getByRole("link", { name: "Menu", exact: true }).click();
      await expect(page.getByRole("link", { name: /Preview Widget/ })).toBeVisible();
    }

    await sectionRow("Your products").getByRole("button", { name: "Show", exact: true }).click();
    for (let move = 0; move < 2; move += 1) {
      await sectionRow("Your products").getByRole("button", { name: "Move up", exact: true }).click();
    }
    await saveSettings();
    await adminPreview.goto(previewPath);
    await expect(adminPreview.getByRole("main").getByRole("heading").first()).toHaveText("Featured Menu");
    await expect(adminPreview.getByRole("link", { name: /Preview Widget/ })).toBeVisible();

    const removeButtons = owner.getByRole("button", { name: "Remove", exact: true });
    while (await removeButtons.count()) await removeButtons.first().click();
    await saveSettings();
    await owner.reload();
    await expect(owner.getByText("Your page is empty", { exact: true })).toBeVisible();
    await adminPreview.reload();
    await expect(adminPreview.getByRole("status").getByText("Preview — read-only", { exact: true })).toBeVisible();
    await expect(adminPreview.getByRole("main")).toBeEmpty();
    await publicPage.goto("/businesses/preview-shop");
    await expect(publicPage.getByRole("main")).toBeEmpty();
  });

  await ownerContext.close();
  await visitorContext.close();
  await adminContext.close();
});

test("customer enters product chat and clears focus in the same business conversation", async ({ browser, baseURL, request }) => {
  const publicBusiness = await request.get("/api/v1/public/businesses/preview-shop");
  if (publicBusiness.status() === 404) {
    const loginResponse = await request.post("/api/v1/auth/login", { data: { email: "preview-admin@example.com", password } });
    expect(loginResponse.ok()).toBe(true);
    const headers = { Authorization: `Bearer ${(await loginResponse.json()).data.accessToken}` };
    const tenant = await request.get("/api/v1/storefront-preview/businesses/preview-shop", { headers });
    expect(tenant.ok()).toBe(true);
    const { id } = (await tenant.json()).data;
    const approved = await request.post(`/api/v1/admin/tenants/${id}/website-request/decision`, { headers, data: { status: "approved" } });
    expect(approved.ok()).toBe(true);
  } else {
    expect(publicBusiness.ok()).toBe(true);
  }

  const context = await localContext(browser, baseURL);
  try {
    const page = await context.newPage();
    await page.goto("/customer/login");
    const loginResponse = page.waitForResponse((response) => response.url().endsWith("/api/v1/customer/auth/login"));
    await login(page, "customer");
    const signedIn = await loginResponse;
    expect(signedIn.ok()).toBe(true);
    const { accessToken } = (await signedIn.json()).data;
    const headers = { Authorization: `Bearer ${accessToken}` };
    expect((await request.get("/api/v1/customer/auth/me", { headers })).ok()).toBe(true);
    const catalog = await request.get("/api/v1/customer/businesses/preview-shop/items", { headers });
    expect(catalog.ok()).toBe(true);
    const product = (await catalog.json()).data.find((item) => item.name === "Preview Widget");
    await page.goto(`/customer/businesses/preview-shop/items/${product.id}`);
    const focusResponse = page.waitForResponse((response) => response.url().endsWith("/api/v1/customer/chat/context"));
    await page.getByRole("link", { name: "Ask AI about this item" }).click();
    const focused = await focusResponse;
    expect(focused.ok()).toBe(true);
    const focusedContext = (await focused.json()).data.context;
    expect(focusedContext.mode).toBe("product");
    await expect(page.getByText("Talking about", { exact: false })).toContainText("Preview Widget");

    const clearResponse = page.waitForResponse((response) => response.url().endsWith("/api/v1/customer/chat/context"));
    await page.getByRole("button", { name: "Clear product focus" }).click();
    const cleared = await clearResponse;
    expect(cleared.ok()).toBe(true);
    const restored = (await cleared.json()).data.context;
    expect(restored.mode).toBe("business");
    expect(restored.conversationId).toBe(focusedContext.conversationId);
    await expect(page.getByRole("heading", { name: "Ask Preview Workshop" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Clear product focus" })).toHaveCount(0);
  } finally {
    await context.close();
  }
});
