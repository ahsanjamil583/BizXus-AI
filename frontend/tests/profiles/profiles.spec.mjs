// Browser behavior uses intercepted synthetic API responses. Persistence and security
// are separately covered by backend/tests/test_profile_settings.py with local MongoDB.
import { test, expect } from "@playwright/test";
import { Buffer } from "node:buffer";
import { URL } from "node:url";

async function fixture(page, role) {
  let user = { id: "012345678901234567890123", fullName: "Fixture Person", email: "fixture@example.com", phone: "",
    accountType: role === "customer" ? "customer" : "business_owner", globalRole: role === "admin" ? "platform_admin" : "user", status: "active" };
  let profile = { phone: "", defaultAddress: {}, savedAddresses: [], preferences: {} };
  let tenant = { id: "112345678901234567890123", name: "Approved Store", slug: "approved-store", businessCategoryId: "212345678901234567890123",
    description: "A sufficiently long fixture description for the approved business.", contact: { email: "store@example.com" }, address: { city: "Lahore", province: "Punjab" },
    settings: { planCode: "starter", categoryHints: { fulfillment: { allowedTypes: ["none", "pickup", "delivery"] } } },
    websiteStatus: "published", status: "active", enabledModuleCodes: [],
    identityReview: { requestId: "a".repeat(32), status: "pending", changes: { name: "Proposed Store" } } };
  const category = { id: tenant.businessCategoryId, name: "Retail", suggestedModules: [] };
  await page.addInitScript(({ role, user, profile }) => {
    if (role === "customer") {
      globalThis.localStorage.setItem("bizxus_customer_access_token", "customer-fixture-token");
      globalThis.localStorage.setItem("bizxus_customer_user", JSON.stringify(user));
      globalThis.localStorage.setItem("bizxus_customer_profile", JSON.stringify(profile));
      // Both auth contexts may exist. Customer saves must still use the customer token.
      globalThis.sessionStorage.setItem("bizxus_business_access_token", "business-fixture-token");
    } else {
      globalThis.sessionStorage.setItem("bizxus_business_access_token", "business-fixture-token");
      globalThis.sessionStorage.setItem("bizxus_business_user", JSON.stringify(user));
    }
  }, { role, user, profile });
  await page.route("https://**/*", (route) => route.abort());
  await page.route("**/uploads/test-photo.png", (route) => route.fulfill({ contentType: "image/png", body: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aPqkAAAAASUVORK5CYII=", "base64") }));
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url()).pathname.replace("/api/v1", "");
    let data = {};
    if (request.method() !== "GET") {
      expect(request.headers().authorization).toBe(`Bearer ${url.startsWith('/customer/') ? 'customer' : 'business'}-fixture-token`);
    }
    const body = request.headers()["content-type"]?.includes("application/json") && request.postData() ? request.postDataJSON() : {};
    if (url.endsWith("/email/request")) data = { challengeId: "b".repeat(32), email: body.email, message: "Verification code sent to your new email." };
    else if (url.endsWith("/email/confirm")) {
      user = { ...user, email: "new@example.com", isEmailVerified: true };
      data = { user, accessToken: `${role === 'customer' ? 'customer' : 'business'}-fixture-token`, refreshToken: "fixture-refresh" };
    } else if (url.endsWith("/password/change")) data = { user, accessToken: `${role === 'customer' ? 'customer' : 'business'}-fixture-token`, refreshToken: "fixture-refresh" };
    else if (url.endsWith("/photo")) { user = { ...user, profilePhoto: { url: "/uploads/test-photo.png" } }; data = user; }
    else if (url === "/auth/profile" || url === "/customer/auth/personal-profile") { user = { ...user, ...body }; data = user; }
    else if (url === "/customer/auth/profile") { profile = { ...profile, ...body }; data = profile; }
    else if (url === "/customer/auth/me") data = { user, profile };
    else if (url === "/auth/me") data = user;
    else if (url.endsWith("/identity-request/decision")) { tenant = { ...tenant, ...(body.status === 'approved' ? tenant.identityReview.changes : {}), identityReview: { ...tenant.identityReview, status: body.status } }; data = tenant; }
    else if (url === "/tenants/my" || url === "/admin/tenants") data = [tenant];
    else if (url.includes("business-categories")) data = [category];
    else if (url.endsWith("/modules")) data = { modules: [], tenant, plans: [] };
    else if (url === `/tenants/${tenant.id}`) { tenant = { ...tenant, ...body }; data = tenant; }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ success: true, data }) });
  });
  return { getUser: () => user, getProfile: () => profile, getTenant: () => tenant };
}

test("admin saves provider settings, switches the default, and removes a key", async ({ page }) => {
  await fixture(page, "admin");
  const settings = {
    preferredProvider: "groq", activeProvider: "groq", fallbackProvider: null, canSaveKeys: true,
    providers: {
      groq: { model: "fixture/groq", hasKey: true, keySource: "saved" },
      nvidia: { model: "fixture/original-nvidia", hasKey: false, keySource: "none" },
    },
  };
  const writes = [];
  await page.route("**/api/v1/admin/ai-models", async route => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON();
      writes.push(body);
      if (body.preferredProvider) settings.preferredProvider = body.preferredProvider;
      if (body.nvidia?.apiKey) settings.providers.nvidia = { model: body.nvidia.model, hasKey: true, keySource: "saved" };
      if (body.nvidia?.removeKey) settings.providers.nvidia = { ...settings.providers.nvidia, hasKey: false, keySource: "none" };
      settings.activeProvider = settings.providers[settings.preferredProvider].hasKey ? settings.preferredProvider : "groq";
      settings.fallbackProvider = settings.activeProvider === "nvidia" ? "groq" : null;
    }
    return route.fulfill({ json: { data: settings } });
  });
  await page.goto("/admin/ai-models");
  await expect(page.getByRole("heading", { name: "AI Model Settings" })).toBeVisible();
  await expect(page.getByLabel("Groq API key")).toHaveValue("");
  await expect(page.getByRole("radio", { name: "Use NVIDIA as default" })).toBeDisabled();

  const nvidia = page.getByRole("region", { name: "NVIDIA" });
  await nvidia.getByLabel("Model ID").fill("fixture/nvidia");
  await nvidia.getByLabel("NVIDIA API key").fill("fake-browser-test-key");
  await nvidia.getByRole("radio", { name: "Use NVIDIA as default" }).check();
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("AI model settings saved.")).toBeVisible();
  await expect(nvidia.getByText("Active provider")).toBeVisible();
  await expect(nvidia.getByLabel("NVIDIA API key")).toHaveValue("");
  expect(writes[0]).toEqual({ preferredProvider: "nvidia", nvidia: { model: "fixture/nvidia", apiKey: "fake-browser-test-key" } });

  await nvidia.getByRole("button", { name: "Remove key" }).click();
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByRole("region", { name: "Groq" }).getByText("Active provider")).toBeVisible();
  expect(writes[1]).toEqual({ nvidia: { removeKey: true } });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});

for (const role of ["owner", "customer", "admin"]) {
  test(`${role} edits personal profile, verifies email and changes password`, async ({ page }) => {
    const state = await fixture(page, role);
    await page.goto(role === "owner" ? "/dashboard/profile" : `/${role}/profile`);
    await expect(page.getByRole("heading", { name: "My Profile", exact: true })).toBeVisible();
    await page.getByLabel("Full name", { exact: true }).fill("Updated Person");
    await page.getByRole("button", { name: "Save profile", exact: true }).click();
    await expect(page.getByText("Your personal profile has been saved.", { exact: true })).toBeVisible();
    expect(state.getUser().fullName).toBe("Updated Person");
    await page.getByLabel("Choose a photo (JPG, PNG, WEBP or GIF, up to 5MB)").setInputFiles({ name: "avatar.png", mimeType: "image/png", buffer: Buffer.from("synthetic image; backend image validation is tested separately") });
    await expect(page.getByText("Your profile photo has been updated.", { exact: true })).toBeVisible();
    expect(state.getUser().profilePhoto.url).toBe("/uploads/test-photo.png");
    const emailForm = page.locator("form").filter({ has: page.getByRole("heading", { name: "Change email", exact: true }) });
    await emailForm.getByLabel("New email", { exact: true }).fill("new@example.com");
    await emailForm.getByLabel("Current password", { exact: true }).fill("Fixture!Strong481");
    await emailForm.getByRole("button", { name: "Send verification code" }).click();
    expect(state.getUser().email).toBe("fixture@example.com");
    await page.getByLabel("Verification code", { exact: true }).fill("123456");
    await page.getByRole("button", { name: "Verify and change email" }).click();
    await expect(page.getByText("Your new email is verified and active.", { exact: true })).toBeVisible();
    expect(state.getUser().email).toBe("new@example.com");
    const password = page.locator("form").filter({ has: page.getByRole("heading", { name: "Change password", exact: true }) });
    await password.getByLabel("Current password", { exact: true }).fill("Fixture!Strong481");
    await password.getByLabel("New password", { exact: true }).fill("Another!Strong492");
    await password.getByLabel("Confirm new password", { exact: true }).fill("Another!Strong492");
    await password.getByRole("button", { name: "Change password", exact: true }).click();
    await expect(page.getByText("Password changed. Other sessions have been signed out.", { exact: true })).toBeVisible();
    if (role === "customer") {
      await page.getByRole("button", { name: "Add address", exact: true }).click();
      await page.getByRole("group", { name: "Address 1", exact: true }).getByLabel("Street address", { exact: true }).fill("Street 12");
      await page.getByRole("group", { name: "Address 1", exact: true }).getByLabel("City", { exact: true }).fill("Lahore");
      await page.getByRole("button", { name: "Use address 1 as default" }).click();
      await expect(page.getByText("Saved addresses updated.", { exact: true })).toBeVisible();
      expect(state.getProfile().savedAddresses).toHaveLength(1);
      expect(state.getProfile().defaultAddress.line1).toBe("Street 12");
    }
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.getByLabel("Full name", { exact: true })).toBeVisible();
    expect(await page.evaluate(() => globalThis.document.documentElement.scrollWidth <= globalThis.innerWidth)).toBe(true);
    if (role === "owner") {
      await page.evaluate(() => globalThis.scrollTo(0, 0));
      await page.screenshot({ path: "test-results/profile-owner-mobile.png", fullPage: true });
    }
  });
}

test("owner saves business preferences and sees pending identity review", async ({ page }) => {
  const state = await fixture(page, "owner");
  await page.goto("/dashboard/business");
  await expect(page.getByText("Business identity request: pending", { exact: true })).toBeVisible();
  await page.getByLabel("Opening hours", { exact: true }).fill("Monday–Friday 9am–5pm");
  await page.getByLabel("Website", { exact: true }).fill("https://example.com");
  await page.getByRole("button", { name: "Save business preferences" }).click();
  await expect(page.getByText("Business settings saved.", { exact: true })).toBeVisible();
  expect(state.getTenant().businessDetails.openingHours).toBe("Monday–Friday 9am–5pm");
  expect(state.getTenant().name).toBe("Approved Store");
  await expect(page.getByRole("link", { name: "Storefront appearance", exact: true })).toHaveAttribute("href", "/dashboard/public-website");
});

test("admin reviews proposed identity without changing publication", async ({ page }) => {
  const state = await fixture(page, "admin");
  await page.goto("/admin/tenants");
  await expect(page.getByRole("heading", { name: "Business identity changes (1)" })).toBeVisible();
  await page.getByLabel("Review note (visible to owner)").fill("Identity checked");
  await page.getByRole("button", { name: "Approve changes", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Business identity changes (0)" })).toBeVisible();
  expect(state.getTenant().name).toBe("Proposed Store");
  expect(state.getTenant().websiteStatus).toBe("published");
});
