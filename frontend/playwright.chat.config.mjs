import { defineConfig } from "@playwright/test";
import process from "node:process";

// Browser-only fixture tests. All API calls are intercepted; no live database,
// payments, credentials or customer accounts are touched.
export default defineConfig({
  testDir: "./tests/customer-chat",
  workers: 1,
  timeout: 60000,
  use: {
    baseURL: "http://127.0.0.1:15191",
    viewport: { width: 1440, height: 900 },
    launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined },
  },
  webServer: {
    command: "npm run dev -- --host 127.0.0.1 --port 15191 --strictPort",
    url: "http://127.0.0.1:15191",
    reuseExistingServer: false,
    env: { VITE_API_BASE_URL: "/api/v1" },
  },
});
