import { expect, test } from "@playwright/test";

test("guest checkout shows one saved review and submits its exact lines", async ({ page }) => {
  const tenant = {
    id: "A", slug: "guest-shop", name: "Guest Shop", settings: { currency: "PKR" },
    fulfillmentRules: { allowedTypes: ["pickup"], defaultType: "pickup" },
    paymentOptions: { defaultMethod: "cod", methods: [{ code: "cod", label: "Cash on Delivery" }] },
  };
  const line = { itemId: "shirt", lineId: "blue-shirt", name: "Blue Shirt", quantity: 3, unitPrice: 350, subtotal: 1050, currency: "PKR" };
  const savedDraft = { items: [line], canConfirm: true, pricing: { currency: "PKR", total: 1050 } };
  const conversation = { id: "guest-token" };
  let basket = { kind: "draft", isEmpty: true, lines: [] };
  let draftOrder = savedDraft;
  let submitted;
  let messageCount = 0;
  let orderCount = 0;
  let messages = [];
  await page.route("https://**", route => route.abort());
  await page.route("**/api/v1/public/businesses/guest-shop/**", async route => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/chat/messages")) {
      const input = route.request().postDataJSON().messageText;
      messageCount++;
      draftOrder = {};
      if (input === "yes") basket = { kind: "draft", isEmpty: false, lines: [line], itemCount: 3, subtotal: 1050, currency: "PKR" };
      if (input === "checkout") draftOrder = { ...savedDraft, reviewId: "review-saved", transactionType: "order" };
      const reply = input === "checkout" ? "Your cart is ready to review." : input === "yes" ? "Added to your cart." : "Shall I add three shirts?";
      messages = [...messages, { id: `reply-${messageCount}`, sender: "ai", messageText: reply }];
    } else if (url.pathname.endsWith("/orders")) {
      orderCount++;
      submitted = route.request().postDataJSON();
      basket = { kind: "draft", isEmpty: true, lines: [] };
      draftOrder = {};
      return route.fulfill({ json: { data: { id: "order-a", transactionNumber: "ORD-A", paymentPreference: { method: "cod" } } } });
    }
    return route.fulfill({ json: { data: { tenant, conversation, messages, basket, draftOrder } } });
  });

  await page.goto("/businesses/guest-shop/chat");
  const composer = page.getByRole("textbox").first();
  async function send(text, reply) {
    await composer.fill(text);
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect(page.getByText(reply, { exact: true })).toBeVisible();
  }

  await expect(composer).toBeVisible();
  await expect(page.getByRole("heading", { name: "Order summary" })).toHaveCount(0);
  await send("add three shirts", "Shall I add three shirts?");
  await expect(page.getByRole("heading", { name: "Order summary" })).toHaveCount(0);
  await send("yes", "Added to your cart.");
  await expect(page.getByText("Your cart", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Order summary" })).toHaveCount(0);
  await send("checkout", "Your cart is ready to review.");
  await expect(page.getByRole("heading", { name: "Order summary" })).toBeVisible();
  await expect(page.getByRole("spinbutton")).toHaveCount(0);
  await expect(page.getByText("Order total", { exact: true }).locator("..")).toContainText("PKR 1050.00");
  await expect(page.getByRole("button", { name: "Complete missing details" })).toBeDisabled();
  await page.getByPlaceholder("Your name", { exact: true }).fill("Guest Shopper");
  await page.getByPlaceholder("Phone / WhatsApp number").fill("03001112222");
  await page.getByRole("button", { name: "Confirm order", exact: true }).click();
  await expect(page.getByText(/Order number: ORD-A/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Order summary" })).toHaveCount(0);
  expect(orderCount).toBe(1);
  expect(submitted).toMatchObject({ conversationId: "guest-token", reviewId: "review-saved", items: [{ itemId: "shirt", quantity: 3 }] });
});

async function installFixtures(page, rich = false, checkout = false) {
  const business = { id: "A", slug: "pharmacy", name: "Test Pharmacy", paymentOptions: {}, settings: { currency: "PKR" } };
  const other = { id: "B", slug: "other", name: "Other shop" };
  const line = { id: "product-a", lineId: "line-a", name: "Test product", quantity: 2, unitPrice: 350, currency: "PKR", selectedVariantName: "60 ml" };
  const carts = [
    { id: "cart-a", tenantId: "A", tenant: business, itemsDetailed: [] },
    { id: "cart-b", tenantId: "B", tenant: other, itemsDetailed: [{ id: "product-b", lineId: "line-b", name: "Other product", quantity: 1, unitPrice: 120, currency: "PKR" }] },
  ];
  if (checkout) {
    carts[0].checkoutConfig = { allowedFulfillmentTypes: ["pickup", "delivery"], defaultFulfillmentType: "pickup", paymentOptions: { methods: [{code: "cod", label: "Cash on Delivery"}], defaultMethod: "cod" } };
    carts[0].cartVersion = "cart-a:initial";
    carts[0].checkoutQuote = "a".repeat(64);
    carts[0].checkoutSubtotal = 700;
  }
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
        notes: "Doorbell", paymentMethod: "cod", cartVersion: "cart-a:initial",
        checkoutQuote: carts[0].checkoutQuote,
      });
      if (carts[0].checkoutQuote === "a".repeat(64)) {
        carts[0].checkoutQuote = "b".repeat(64);
        carts[0].checkoutSubtotal = 800;
        carts[0].itemsDetailed = [{ ...line, unitPrice: 400, subtotal: 800 }];
        return route.fulfill({ status: 409, json: { detail: "A product, variant, or price changed. Review your updated cart before placing the order." } });
      }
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


test("Order with AI requires a fresh cart review after a price change", async ({page}) => {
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
  const place = businessCheckout.getByRole("button", { name: "Place order", exact: true });
  await place.click();
  await expect(page.getByRole("alert")).toContainText("Review your updated cart");
  await expect(businessCheckout.getByText("PKR 400", { exact: false })).toBeVisible();
  await expect(page).toHaveURL(/\/customer\/cart$/);
  const placed = page.waitForResponse(r => r.url().endsWith("/customer/transactions") && r.request().method() === "POST");
  await place.click();
  expect((await placed).ok()).toBe(true);
});


for (const entry of ["product", "request"]) {
  test(`public ${entry} sends the chosen variant and can retry the original Stripe order`, async ({ page }) => {
    const business = {
      id: "shop", slug: "variant-shop", name: "Variant Shop",
      fulfillmentRules: { allowedTypes: ["pickup", "delivery"], defaultType: "pickup" },
      paymentOptions: { defaultMethod: "stripe_test", methods: [{ code: "stripe_test", label: "Stripe Test" }] },
    };
    const item = {
      id: "shirt", name: "Shirt", itemType: "product", price: 1200, currency: "PKR",
      variants: [
        { name: "Hidden", isActive: false },
        { name: "Red", price: 1500, sku: "SHIRT-RED", optionValues: { color: "Red" }, stockStatus: "in_stock" },
      ],
    };
    let orderCount = 0;
    let checkoutCount = 0;
    await page.route("https://**", route => route.abort());
    await page.route("**/api/v1/public/businesses/variant-shop**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/items/shirt")) return route.fulfill({ json: { data: item } });
      if (path.endsWith("/items")) return route.fulfill({ json: { data: [item], meta: { totalPages: 1 } } });
      if (path.endsWith("/transactions")) {
        orderCount++;
        expect(route.request().postDataJSON()).toMatchObject({
          paymentMethod: "stripe_test",
          fulfillment: { type: entry === "product" ? "delivery" : "pickup" },
          items: [{ itemId: "shirt", selectedVariantIndex: 1, selectedVariantName: "Red", selectedOptions: { color: "Red" }, variantSku: "SHIRT-RED" }],
        });
        return route.fulfill({ json: { data: {
          id: "saved-order", transactionNumber: "ORD-SAVED", paymentAccessToken: "test-token",
          transactionType: "order", paymentPreference: { method: "stripe_test" }, paymentStatus: "unpaid",
        } } });
      }
      if (path.endsWith("/transactions/saved-order/stripe-checkout")) {
        checkoutCount++;
        expect(route.request().postDataJSON()).toEqual({ orderAccessToken: "test-token" });
        return route.fulfill({ status: 503, json: { detail: "Synthetic Stripe outage" } });
      }
      return route.fulfill({ json: { data: business } });
    });

    await page.goto(`/businesses/variant-shop/${entry === "product" ? "items/shirt" : "request"}`);
    if (entry === "request") await page.getByRole("combobox", { name: "Item", exact: true }).selectOption("shirt");
    const submit = page.getByRole("button", { name: "Submit Order" });
    await expect(submit).toBeDisabled();
    await page.getByLabel("Variant").selectOption("1");
    await page.getByPlaceholder("Your name / Apna naam").fill("Test Buyer");
    await page.getByPlaceholder("03001234567").fill("03001234567");
    if (entry === "product") {
      await page.getByLabel("Fulfillment").selectOption("delivery");
      await page.getByPlaceholder("Address / Mohalla, street, block").fill("Test street");
      await page.getByPlaceholder("City", { exact: true }).fill("Attock");
    }
    await submit.click();
    await expect(page.getByRole("heading", { name: "Payment for ORD-SAVED" })).toBeVisible();
    await expect(page.getByRole("alert")).toContainText("ORD-SAVED");
    expect([orderCount, checkoutCount]).toEqual([1, 1]);
    await page.reload();
    await expect(page.getByRole("heading", { name: "Payment for ORD-SAVED" })).toBeVisible();
    await page.getByRole("button", { name: "Open Stripe test checkout" }).click();
    await expect(page.getByRole("alert")).toContainText("Synthetic Stripe outage");
    expect([orderCount, checkoutCount]).toEqual([1, 2]);
  });
}


test("cashier retries a lost sale response after refreshing", async ({ page }) => {
  const account = { id: "cashier-a", accountType: "cashier", fullName: "Test Cashier" };
  const attempts = [];
  await page.addInitScript(user => {
    sessionStorage.setItem("bizxus_business_access_token", "fixture-only");
    sessionStorage.setItem("bizxus_business_user", JSON.stringify(user));
  }, account);
  await page.route("https://**", route => route.abort());
  await page.route("**/api/v1/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/api/v1/cashier/orders" && request.method() === "POST") {
      attempts.push(request.postDataJSON());
      if (attempts.length === 1) return route.abort("failed");
      return route.fulfill({ json: { data: { order: { receiptToken: "saved-sale" } } } });
    }
    const data = path.endsWith("/auth/me") ? account : path.endsWith("/cashier/catalog")
      ? [{ id: "shirt", name: "Test shirt", price: 500, variants: [], isStockTracked: true, availableQuantity: 4 }]
      : { business: { name: "Test Shop" }, cashier: { permissions: {} } };
    return route.fulfill({ json: { data } });
  });

  await page.goto("/cashier/orders/new");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await page.getByRole("button", { name: /Confirm and print/ }).click();
  await expect(page.getByText(/The sale could not be verified/)).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "Retry same sale" }).click();
  await expect(page).toHaveURL(/cashier\/receipts\/saved-sale/);
  expect(attempts).toHaveLength(2);
  expect(attempts[0].attemptId).toMatch(/^[0-9a-f]{24}$/);
  expect(attempts[1]).toEqual(attempts[0]);
});
