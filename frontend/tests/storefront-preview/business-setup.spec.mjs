import { expect, test } from "@playwright/test";

test("registration, setup navigation and cached status through slow refreshes", async ({ page }) => {
  const owner = { id: "owner-a", fullName: "Setup Owner", email: "setup@example.com", accountType: "business_owner", globalRole: "user" };
  const session = { user: owner, accessToken: "fixture-access", refreshToken: "fixture-refresh" };
  const businesses = [];
  const savedItems = [];
  const category = { id: "retail-test", name: "Retail", websiteHints: { recommendedTemplate: "catalog" } };
  const requirements = [{ key: "business_description", label: "Business description", requirement: "Write a business description of at least 30 characters." }];
  let gate = null;
  let skipStatus = false;
  let outdatedStatus;
  let failItem = false;

  function report(tenant) {
    const steps = [
      { key: "business", complete: tenant.description?.length >= 30 && Boolean(tenant.address?.city && tenant.address?.province), missing: [] },
      { key: "catalog", complete: savedItems.some(item => item.tenantId === tenant.id), missing: [] },
      { key: "storefront", complete: Boolean(tenant.websiteSettings?.templateCode), missing: [] },
      { key: "launch", complete: true, missing: [] },
    ].map(step => ({ ...step, applicable: true }));
    if (!steps[0].complete) steps[0].missing = requirements;
    if (!steps[1].complete) steps[1].missing = [{ key: "public_item", label: "Item" }];
    const complete = steps.filter(step => step.complete).length;
    return {
      steps, progress: complete * 25, completedSteps: complete, remainingSteps: 4 - complete, totalSteps: 4,
      nextStep: steps.find(step => !step.complete)?.key ?? null, readyForReview: complete === 4,
      websiteStatus: tenant.websiteStatus, approvalStatus: tenant.websiteApprovalStatus, offeringType: "product",
    };
  }

  await page.clock.install();
  await page.route("https://**", route => route.abort());
  await page.route("**/api/v1/**", async route => {
    const method = route.request().method();
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    const tenant = businesses.find(entry => path.startsWith("/tenants/" + entry.id));
    let data = [];
    if (["/auth/login", "/auth/register/email"].includes(path)) data = session;
    if (path === "/auth/me") data = owner;
    if (path === "/auth/otp/email/request") data = { maskedEmail: owner.email };
    if (path === "/public/business-categories") data = [category];
    if (path === "/tenants/my") data = businesses;
    if (path === "/tenants" && method === "POST") {
      data = { ...route.request().postDataJSON(), id: "tenant-a", ownerUserId: owner.id, slug: "new-store",
        enabledModuleCodes: ["items", "website_builder"], websiteSettings: { templateCode: "catalog" }, websiteStatus: "not_generated" };
      businesses.push(data);
    }
    if (tenant && path === "/tenants/" + tenant.id && method === "PUT") {
      Object.assign(tenant, route.request().postDataJSON());
      data = tenant;
    }
    if (tenant && path.endsWith("/setup-status")) {
      if (outdatedStatus) {
        const snapshot = report(tenant);
        const pending = outdatedStatus;
        outdatedStatus = null;
        await pending;
        return route.fulfill({ json: { data: snapshot } }).catch(() => {});
      }
      if (gate) await gate;
      if (skipStatus) return route.fulfill({ status: 503, json: { detail: "Temporary test outage" } });
      data = report(tenant);
    }
    if (tenant && path.endsWith("/modules")) data = { tenant, modules: [], plans: [] };
    if (tenant && path.endsWith("/items")) {
      if (method === "POST") {
        if (failItem) return route.fulfill({ status: 422, json: { detail: "Test item validation failed." } });
        data = { ...route.request().postDataJSON(), tenantId: tenant.id, id: "test-item" };
        savedItems.push(data);
      } else {
        data = savedItems.filter(item => item.tenantId === tenant.id);
      }
    }
    if (tenant && path.endsWith("/publish")) {
      tenant.websiteStatus = "pending_review";
      tenant.websiteApprovalStatus = "pending";
      data = tenant;
    }
    return route.fulfill({ json: { data, meta: { total: Array.isArray(data) ? data.length : 0, totalPages: 1 } } });
  });

  await page.goto("/register");
  await page.getByLabel("Email", { exact: true }).fill(owner.email);
  await page.getByRole("button", { name: "Send verification code" }).click();
  await page.getByLabel("Verification code").fill("482615");
  await page.getByRole("button", { name: "Verify code" }).click();
  await page.getByLabel("Full name").fill(owner.fullName);
  await page.getByLabel("Business name (optional)").fill("New Setup Store");
  await page.getByLabel("Password", { exact: true }).fill("Violet!4836Sun");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/dashboard\/business\?setup=business$/);
  await expect(page.getByText(/Start with your business details/)).toBeVisible();
  await expect(page.locator('input[name="name"]')).toHaveValue("New Setup Store");
  await page.locator('select[name="businessCategoryId"]').selectOption(category.id);
  await page.getByRole("button", { name: "Save and continue", exact: true }).click();
  await page.locator('input[name="city"]').fill("Attock");
  await page.locator('select[name="province"]').selectOption({ label: "Punjab" });
  await page.getByRole("button", { name: "Save and continue", exact: true }).click();
  await page.getByRole("button", { name: "Save & Continue", exact: true }).click();
  await expect(page.getByText(/Complete the remaining requirements before continuing/)).toContainText("at least 30 characters");
  await expect(page).toHaveURL(/setup=business$/);
  await page.getByRole("button", { name: /Edit description/i }).click();
  await page.locator('textarea[name="description"]').fill("We sell durable home goods and offer friendly customer support.");
  await page.getByRole("button", { name: "Save and continue", exact: true }).click();
  await page.getByRole("button", { name: "Save and continue", exact: true }).click();
  await page.getByRole("button", { name: "Save & Continue", exact: true }).click();
  await expect(page).toHaveURL(/\/dashboard\/items\?setup=catalog$/);
  await expect(page.getByText("75% complete", { exact: true })).toBeVisible();

  await page.getByRole("link", { name: "Finish Later" }).click();
  await expect(page.getByRole("link", { name: "Resume Setup" })).toHaveAttribute("href", "/dashboard/items?setup=catalog");
  await page.getByRole("link", { name: "Resume Setup" }).click();
  await page.getByRole("button", { name: "Add Product / Service", exact: true }).click();
  await page.getByPlaceholder("e.g. Traditional Karahi, Haircut, Espresso").fill("Demo item");
  failItem = true;
  await page.getByRole("button", { name: "Save & Continue", exact: true }).click();
  await expect(page.getByText("Test item validation failed.", { exact: true }).first()).toBeVisible();
  await expect(page).toHaveURL(/setup=catalog$/);
  failItem = false;

  let releaseOutdated;
  outdatedStatus = new Promise(resolve => { releaseOutdated = resolve; });
  const outdatedRequest = page.waitForRequest("**/tenants/tenant-a/setup-status");
  await page.clock.fastForward(30000);
  await outdatedRequest;
  await page.getByRole("button", { name: "Save & Continue", exact: true }).click();
  await expect(page).toHaveURL(/\/dashboard\/public-website#publication$/);
  releaseOutdated();
  await expect(page.getByRole("button", { name: "Send for review" })).toBeEnabled();

  await page.goto("/dashboard");
  await expect(page.getByText("100% complete", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Review setup steps" }).click();
  let release;
  gate = new Promise(resolve => { release = resolve; });
  const background = page.waitForRequest("**/tenants/tenant-a/setup-status");
  await page.clock.fastForward(30000);
  await background;
  await expect(page.getByText("100% complete", { exact: true })).toBeVisible();
  await expect(page.getByText("Incomplete", { exact: true })).toHaveCount(0);
  skipStatus = true;
  release();
  await page.clock.runFor(1500);
  await expect(page.getByText(/Showing the last verified status/)).toBeVisible();
  await expect(page.getByText("100% complete", { exact: true })).toBeVisible();

  skipStatus = false;
  gate = null;
  await page.getByRole("link", { name: "Open publication settings" }).first().click();
  await page.getByRole("button", { name: "Send for review" }).click();
  await expect(page.getByText(/Sent for review/)).toBeVisible();
  await page.goto("/dashboard");
  await expect(page.getByText(/Your storefront is awaiting admin review/)).toBeVisible();
});

test("switching businesses and reloading loads only the selected business status", async ({ page }) => {
  const owner = { id: "same-owner", fullName: "Test Owner", email: "setup@example.com", accountType: "business_owner", globalRole: "user" };
  const businesses = ["tenant-a", "tenant-b"].map((id, index) => ({ id, ownerUserId: owner.id, name: ["Complete Store", "Incomplete Store"][index],
    slug: id, enabledModuleCodes: ["items", "website_builder"], websiteStatus: "not_generated" }));
  const fixture = tenant => {
    const complete = tenant.id === "tenant-a";
    return {
      websiteStatus: "not_generated", approvalStatus: "not_requested", offeringType: "mixed",
      nextStep: complete ? null : "catalog", readyForReview: complete,
      steps: ["business", "catalog", "storefront", "launch"].map(key => ({ key, applicable: true,
        complete: complete || key !== "catalog", missing: [] })),
      progress: complete ? 100 : 75, completedSteps: complete ? 4 : 3, remainingSteps: complete ? 0 : 1, totalSteps: 4,
    };
  };
  let waitForSecond;
  let release;
  const context = page.context();
  await context.route("https://**", route => route.abort());
  await context.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname;
    const tenant = businesses.find(entry => path.includes("/tenants/" + entry.id));
    let data = [];
    if (path.endsWith("/auth/login")) data = { user: owner, accessToken: "fixture-access", refreshToken: "fixture-refresh" };
    if (path.endsWith("/auth/me")) data = owner;
    if (path.endsWith("/tenants/my")) data = businesses;
    if (path.endsWith("/modules") && tenant) data = { tenant, modules: [], plans: [] };
    if (path.endsWith("/setup-status") && tenant) {
      if (tenant.id === "tenant-b" && waitForSecond) await waitForSecond;
      data = fixture(tenant);
    }
    return route.fulfill({ json: { data } });
  });
  async function logIn(page) {
    await page.goto("/login");
    await page.getByLabel("Email", { exact: true }).fill(owner.email);
    await page.getByLabel("Password", { exact: true }).fill("Violet!4836Sun");
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await expect(page).toHaveURL(/\/dashboard$/);
  }

  await logIn(page);
  await expect(page.getByText("100% complete", { exact: true })).toBeVisible();
  waitForSecond = new Promise(resolve => { release = resolve; });
  await page.getByRole("combobox", { name: "Switch business" }).selectOption("tenant-b");
  await expect(page.getByText("Loading setup progress...")).toBeVisible();
  await expect(page.getByText("100% complete", { exact: true })).toHaveCount(0);
  await expect(page.getByText("Incomplete", { exact: true })).toHaveCount(0);
  release();
  waitForSecond = null;
  await expect(page.getByText("75% complete", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByText("75% complete", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Log out", exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.close();
  const reopened = await context.newPage();
  await logIn(reopened);
  await expect(reopened.getByText("75% complete", { exact: true })).toBeVisible();
  await expect(reopened.getByRole("link", { name: "Resume Setup" })).toHaveAttribute("href", "/dashboard/items?setup=catalog");
});
