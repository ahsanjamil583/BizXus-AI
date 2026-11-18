import process from "node:process";
import { defineConfig } from "@playwright/test";
import preview from "./playwright.preview.config.mjs";

if (process.env.BIZXUS_RUN_REAL_STRIPE_TESTS !== "1") throw new Error("Real Stripe sandbox tests require explicit opt-in.");

export default defineConfig({
  ...preview,
  testDir: "./tests/stripe-sandbox",
  timeout: 180000,
  webServer: preview.webServer.map((server, index) => index === 0 ? {
    ...server,
    command: "python -m uvicorn tests.stripe_sandbox_app:app --host 127.0.0.1 --port 18189",
    env: { ...server.env, BIZXUS_STRIPE_SANDBOX_TEST: "1", FRONTEND_BASE_URL: "http://127.0.0.1:15189" },
  } : server),
});
