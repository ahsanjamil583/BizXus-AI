import { defineConfig } from "@playwright/test";
import preview from "./playwright.preview.config.mjs";

export default defineConfig({
  ...preview,
  testDir: "./tests/stripe-checkout",
  webServer: preview.webServer.map((server, index) => index === 0 ? {
    ...server,
    command: "python -m uvicorn tests.stripe_browser_app:app --host 127.0.0.1 --port 18189",
    env: { ...server.env, BIZXUS_STRIPE_BROWSER_TEST: "1", STRIPE_SECRET_KEY: "sk_test_browser_fixture", STRIPE_WEBHOOK_SECRET: "whsec_browser_fixture" },
  } : server),
});
