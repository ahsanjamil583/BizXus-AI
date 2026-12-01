import { expect, test } from "@playwright/test";

const password = "7!kRxZ9pL2wQv5sNd8";

async function session(request, role) {
  const response = await request.post("/api/v1/auth/login", {
    data: { email: `preview-${role}@example.com`, password },
  });
  expect(response.ok()).toBe(true);
  const { accessToken } = (await response.json()).data;
  return { Authorization: `Bearer ${accessToken}` };
}

test("owner can edit and restore a public product field and visitors can submit booking answers", async ({ page, request }) => {
  await page.route("https://**", (route) => route.abort());
  const headers = await session(request, "owner");
  const preview = "/api/v1/storefront-preview/businesses/preview-shop";
  const storefront = "/businesses/preview-shop";
  const tenant = (await (await request.get(preview, { headers })).json()).data;
  const tenantApi = `/api/v1/tenants/${tenant.id}`;
  const catalog = (await (await request.get(preview + "/items", { headers })).json()).data;
  const product = catalog.find((item) => item.itemType === "product");
  const service = catalog.find((item) => item.itemType === "service");

  for (const definition of [
    { moduleCode: "items", entityType: "item", key: "material", label: "Material", type: "text" },
    { moduleCode: "transactions", entityType: "transaction", key: "visit_type", label: "Visit type", type: "select", options: ["Initial", "Follow-up"], required: true },
  ]) {
    const response = await request.post(tenantApi + "/custom-fields", { headers, data: definition });
    expect(response.ok()).toBe(true);
  }

  const live = await request.get("/api/v1/public" + storefront);
  if (live.status() === 404) {
    const adminHeaders = await session(request, "admin");
    const approval = await request.post(`/api/v1/admin/tenants/${tenant.id}/website-request/decision`, {
      headers: adminHeaders, data: { status: "approved" },
    });
    expect(approval.ok()).toBe(true);
  }

  await page.goto("/login");
  await page.getByLabel("Email", { exact: true }).fill("preview-owner@example.com");
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(/\/dashboard/);

  await page.goto("/dashboard/custom-fields");
  await page.getByRole("combobox", { name: "Field area" }).selectOption("items");
  const field = page.locator("article").filter({ has: page.getByRole("heading", { name: "Material" }) });
  await field.getByRole("button", { name: "Disable", exact: true }).click();
  await expect(field.getByText("Disabled", { exact: true })).toBeVisible();
  await field.getByRole("button", { name: "Enable", exact: true }).click();
  await expect(field.getByText("Active", { exact: true })).toBeVisible();
  await field.getByRole("button", { name: "Edit", exact: true }).click();
  await page.getByRole("checkbox", { name: "Show to customers on product and service pages" }).check();
  await page.getByRole("button", { name: "Update Field", exact: true }).click();
  await expect(page.getByText("Custom field updated.", { exact: true })).toBeVisible();

  await page.goto("/dashboard/items");
  const productHeading = page.getByText(product.name, { exact: true }).first();
  const productRow = productHeading.locator("xpath=ancestor::*[self::tr or .//button[normalize-space()='Edit']][1]");
  await productRow.getByRole("button", { name: "Edit", exact: true }).click();
  await page.getByRole("textbox", { name: "Material", exact: true }).fill("Recycled aluminium");
  await page.getByRole("button", { name: "Save Changes", exact: true }).click();
  await expect(page.getByText("Product updated successfully.", { exact: true })).toBeVisible();
  await expect(page.getByText("Recycled aluminium", { exact: true })).toBeVisible();
  const categoryResponse = await request.post(tenantApi + "/item-categories", { headers, data: { name: "Equipment" } });
  expect(categoryResponse.ok()).toBe(true);
  const categoryId = (await categoryResponse.json()).data.id;
  const updated = await request.put(tenantApi + "/items/" + product.id, {
    headers, data: { categoryId, sku: "WIDGET-001", tags: ["Reusable"] },
  });
  expect(updated.ok()).toBe(true);

  const guest = await page.context().browser().newPage({ baseURL: test.info().project.use.baseURL });
  try {
    await guest.route("https://**", (route) => route.abort());
    await guest.goto(`${storefront}/items/${product.id}`);
    await expect(guest.getByText("Recycled aluminium", { exact: true })).toBeVisible();
    await guest.goto(storefront + "/request");
    await expect(guest.getByRole("combobox", { name: /Visit type/ })).toBeVisible();
    const itemPicker = guest.getByRole("combobox", { name: "Item", exact: true });
    await expect(itemPicker).toHaveValue("");
    await expect(guest.getByRole("button", { name: "Submit Order", exact: true })).toBeDisabled();
    await expect(guest.getByText("How would you like to pay?")).toHaveCount(0);
    await itemPicker.selectOption(product.id);
    await expect(guest.getByRole("button", { name: "Submit Order", exact: true })).toBeEnabled();
    await expect(guest.getByText("How would you like to pay?")).toBeVisible();
    await itemPicker.selectOption("");
    await guest.getByRole("combobox", { name: "Request type", exact: true }).selectOption("inquiry");
    await expect(guest.getByRole("button", { name: "Submit Inquiry", exact: true })).toBeEnabled();
    await expect(guest.getByText("How would you like to pay?")).toHaveCount(0);
    await guest.goto(`${storefront}/items/${service.id}`);
    await guest.getByPlaceholder("Your name").fill("Browser Test");
    await guest.getByPlaceholder("Phone", { exact: true }).fill("03001234567");
    await guest.getByRole("button", { name: /Submit booking/i }).click();
    await expect(guest.getByText("Visit type is required.", { exact: true })).toBeVisible();
    await guest.getByRole("combobox", { name: /Visit type/ }).selectOption("Follow-up");
    const saved = guest.waitForResponse((response) => response.url().endsWith("/transactions") && response.request().method() === "POST");
    await guest.getByRole("button", { name: /Submit booking/i }).click();
    expect((await saved).ok()).toBe(true);

    await guest.goto("/customer/login");
    await guest.getByLabel("Email", { exact: true }).fill("preview-customer@example.com");
    await guest.getByLabel("Password", { exact: true }).fill(password);
    await guest.getByRole("button", { name: "Sign in", exact: true }).click();
    await expect(guest).toHaveURL(/\/customer\/marketplace/);
    await expect(guest.getByText(product.name, { exact: true })).toBeVisible();
    await expect(guest.getByText("We could not load the marketplace right now. Please try again.")).toHaveCount(0);
    await guest.goto("/customer" + storefront);
    await expect(guest.getByRole("heading", { name: product.name, exact: true })).toBeVisible();
    await guest.goto("/customer" + storefront + "/items/" + product.id);
    const details = guest.getByRole("region", { name: "Product details" });
    await expect(details.getByRole("heading", { name: "Specifications" })).toBeVisible();
    await expect(details.getByText("Recycled aluminium", { exact: true })).toBeVisible();
    for (const value of ["Equipment", "WIDGET-001", "Piece", "In stock", "Reusable"]) {
      await expect(details.getByText(value, { exact: true })).toBeVisible();
    }
    await expect(guest.getByRole("button", { name: "Add to cart", exact: true })).toBeEnabled();

    await page.goto("/dashboard/transactions");
    await page.getByRole("button", { name: "Details", exact: true }).first().click();
    await expect(page.getByText("Follow-up", { exact: true })).toBeVisible();
  } finally {
    await guest.close();
  }
});
