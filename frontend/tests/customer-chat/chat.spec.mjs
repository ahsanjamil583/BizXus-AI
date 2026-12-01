import { expect, test } from "@playwright/test";

async function installFixtures(page, rich = false, checkout = false) {
  const business = { id: "A", slug: "pharmacy", name: "Test Pharmacy", paymentOptions: {}, settings: { currency: "PKR" } };
  const other = { id: "B", slug: "other", name: "Other shop" };
  const line = { id: "product-a", lineId: "line-a", name: "Test product", quantity: 2, unitPrice: 350, currency: "PKR", selectedVariantName: "60 ml" };
  const carts = [
    { id: "cart-a", tenantId: "A", tenant: business, itemsDetailed: [] },
    { id: "cart-b", tenantId: "B", tenant: other, itemsDetailed: [{ id: "product-b", lineId: "line-b", name: "Other product", quantity: 1, unitPrice: 120, currency: "PKR" }] },
  ];
  if (checkout) { carts[0].checkoutConfig = { allowedFulfillmentTypes: ["pickup", "delivery"], defaultFulfillmentType: "pickup", paymentOptions: { methods: [{code: "cod", label: "Cash on Delivery"}], defaultMethod: "cod" } }; }
  const context = { mode: "product", revision: 1, conversationId: "conversation-a", focusedProduct: { id: "product-a", name: "Test product", isSellable: true, price: 350, currency: "PKR" }, comparisonProducts: [] };
  const messages = [{ id: "m1", sender: "ai", messageText: "## Product details\n\n**Price:** PKR 350\n\n- In stock\n- 60 ml\n\n| Product | Price |\n| --- | --- |\n| Test product | 350 |\n\n<script>window.__unsafe=true</script> [unsafe](javascript:alert(1)) [Safe help](https://example.com/help)" }];
  if (rich) messages.push({ id: "rich", sender: "ai", messageText: "Catalog comparison", shoppingResults: { comparison: true, businesses: [], products: [
    { id: "product-a", name: "Catalog product A", price: 350, currency: "PKR", availability: "in_stock", isSellable: true, canAddToCart: true, business: { ...business, chatEnabled: true }, variants: [] },
    { id: "product-b", name: "Catalog product B", price: 450, currency: "PKR", availability: "out_of_stock", isSellable: true, canAddToCart: false, business: { ...business, chatEnabled: true }, variants: [] },
  ] } });
  const chat = () => ({ tenant: business, context, conversation: { id: context.conversationId }, messages,
    ...(rich ? { presentation: { title: "Welcome to Test Pharmacy", suggestions: ["What is its price?", "What are the pickup options?"], emptyBasketMessage: "Choose an available item from Test Pharmacy." } } : {}),
    basket: { kind: "cart", lines: carts[0].itemsDetailed.map(item => ({ ...item, itemId: item.id })) }, draftOrder: {}, checkoutReadiness: {} });
  await page.addInitScript(() => {
    localStorage.setItem("bizxus_customer_access_token", "fixture-only");
    localStorage.setItem("bizxus_customer_user", JSON.stringify({ fullName: "Fixture Customer", email: "fixture@example.com" }));
  });
  await page.route("https://**", route => route.abort());
  await page.route("**/api/v1/**", async route => {
    const request = route.request();
    const url = new URL(request.url());
    let data;
    if (url.pathname === "/api/v1/customer/cart") data = carts;
    else if (checkout && url.pathname === "/api/v1/customer/chat/context") {
      data = chat();
    } else if (checkout && url.pathname === "/api/v1/customer/businesses/pharmacy/chat/cart/items") {
      expect(request.postDataJSON()).toMatchObject({ itemId: "product-a", quantity: 2 });
      carts[0].itemsDetailed = [{ ...line }];
      data = chat();
    } else if (checkout && url.pathname === "/api/v1/customer/transactions") {
      expect(request.postDataJSON()).toMatchObject({
        tenantId: "A", fulfillment: { type: "delivery", address: { line1: "Test street", city: "Attock" } },
        notes: "Doorbell", paymentMethod: "cod",
      });
      data = { id: "order-a", transactionType: "order", paymentPreference: { method: "cod" } };
    } else if (url.pathname.startsWith("/api/v1/customer/cart/items/")) {
      expect(url.searchParams.get("chatEdit")).toBe("true");
      const lineId = url.pathname.split("/").pop();
      for (const cart of carts) {
        if (request.method() === "DELETE") cart.itemsDetailed = cart.itemsDetailed.filter(item => item.lineId !== lineId);
        else for (const item of cart.itemsDetailed) if (item.lineId === lineId) item.quantity = request.postDataJSON().quantity;
      }
      context.revision++;
      data = carts;
    } else if (url.pathname === "/api/v1/customer/businesses/pharmacy/chat") data = chat();
    else if (url.pathname === "/api/v1/customer/businesses/pharmacy/chat/messages") {
      expect(request.postDataJSON().contextRevision).toBe(context.revision);
      const message = request.postDataJSON().messageText;
      messages.push({ id: `u${messages.length}`, sender: "customer", messageText: message }, { id: `a${messages.length}`, sender: "ai", messageText: "**Cart updated**" });
      carts[0].itemsDetailed = [{ ...line }];
      data = chat();
    } else if (url.pathname === "/api/v1/customer/chat") data = { context: { mode: "marketplace", conversationId: "market", revision: 0 }, messages: [] };
    else return route.fulfill({ status: 404, json: { detail: "Unconfigured fixture endpoint" } });
    return route.fulfill({ json: { data } });
  });
}

test("desktop: cart is scoped, collapsed when empty, and synced with chat", async ({ page }) => {
  await installFixtures(page);
  await page.goto("/customer/businesses/pharmacy/chat");
  await expect(page.getByRole("heading", { name: "Ask Test Pharmacy" })).toBeVisible();
  await expect(page.getByRole("table")).toBeVisible();
  await expect(page.getByRole("link", { name: "Safe help" })).toBeVisible();
  await expect(page.locator('a[href^="javascript:"]')).toHaveCount(0);
  expect(await page.evaluate(() => window.__unsafe)).toBeUndefined();
  const cart = page.getByRole("button", { name: "Cart, 0 items" });
  await expect(cart).toBeVisible();
  await expect(page.getByText("No items added yet")).toHaveCount(0);
  await cart.click();
  await expect(page.getByText("No items added yet")).toBeVisible();
  await expect(page.getByText("Other product", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Close cart" }).click();
  await page.getByRole("textbox", { name: "Message to AI assistant" }).fill("Add two of these");
  await page.getByRole("button", { name: "Send message" }).click();
  await page.getByRole("button", { name: "Increase quantity of Test product" }).click();
  await expect(page.getByRole("button", { name: "Cart, 3 items" })).toBeVisible();
  await page.getByRole("button", { name: "Remove Test product" }).click();
  await expect(page.getByText("No items added yet")).toBeVisible();
  await page.getByRole("button", { name: "Close cart" }).click();
  await expect(page.getByText("No items added yet")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight + 1)).toBe(true);
});

test("mobile: cart drawer groups marketplace items and restores composer on Escape", async ({ page }) => {
  await installFixtures(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/customer/chat");
  await expect(page.getByRole("heading", { name: "AI Shopping Assistant" })).toBeVisible();
  await page.getByRole("button", { name: "Cart, 1 item" }).click();
  await expect(page.getByRole("dialog", { name: "Your cart" })).toBeVisible();
  await expect(page.getByText("Other product", { exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Message to AI assistant" })).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});


test("structured catalog comparison and capability-aware actions", async ({ page }) => {
  await installFixtures(page, true);
  await page.goto("/customer/businesses/pharmacy/chat");
  await expect(page.getByRole("table", { name: "Compare catalog listings" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Choose & add to cart" })).toHaveCount(1);
  await expect(page.getByRole("link", { name: "Choose & add to cart" })).toHaveAttribute("href", "/customer/businesses/pharmacy/items/product-a#purchase");
  await expect(page.getByRole("button", { name: "What are the pickup options?" })).toBeVisible();
  await expect(page.getByRole("button", { name: "What are the delivery options?" })).toHaveCount(0);
  await page.getByRole("button", { name: "What are the pickup options?" }).click();
  await expect(page.getByRole("textbox", { name: "Message to AI assistant" })).toHaveValue("What are the pickup options?");
});


test("Order with AI adds products and collects checkout details on the cart page", async ({page}) => {
  await installFixtures(page, true, true);
  await page.goto("/customer/businesses/pharmacy/chat");
  await page.getByRole("button", { name: "Order with AI" }).click();
  const purchase = page.getByRole("region", { name: "Add focused product to cart" });
  await purchase.getByRole("spinbutton", { name: "Quantity" }).fill("2");
  await purchase.getByRole("button", { name: "Confirm add to cart" }).click();
  const panel = page.getByRole("complementary", { name: "Your cart" });
  await expect(panel.getByText("Test product", { exact: true })).toBeVisible();
  await expect(panel.getByRole("textbox")).toHaveCount(0);
  await expect(panel.getByRole("combobox")).toHaveCount(0);

  await panel.getByRole("link", { name: "Review cart & checkout" }).click();
  await expect(page).toHaveURL(/\/customer\/cart$/);
  const businessCheckout = page.locator("section").filter({ has: page.getByRole("heading", { name: "Test Pharmacy", exact: true }) });
  await businessCheckout.getByRole("combobox", { name: "Delivery", exact: true }).selectOption("delivery");
  await businessCheckout.getByPlaceholder("Street, block, area").fill("Test street");
  await businessCheckout.getByPlaceholder("Lahore").fill("Attock");
  await businessCheckout.getByPlaceholder("No onions, call on arrival").fill("Doorbell");
  const placed = page.waitForResponse(r => r.url().endsWith("/customer/transactions") && r.request().method() === "POST");
  await businessCheckout.getByRole("button", { name: "Place order", exact: true }).click();
  expect((await placed).ok()).toBe(true);
});
