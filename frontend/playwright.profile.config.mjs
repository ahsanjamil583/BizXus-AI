import { defineConfig } from "@playwright/test";
import process from "node:process";

export default defineConfig({
  testDir: "./tests/profiles", workers: 1, timeout: 60000, reporter: "list",
  use: { baseURL: "http://127.0.0.1:15190", viewport: { width: 1440, height: 1000 },
    launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined } },
  webServer: { command: "npm run dev -- --host 127.0.0.1 --port 15190 --strictPort", url: "http://127.0.0.1:15190",
    reuseExistingServer: false, timeout: 90000, env: { VITE_API_BASE_URL: "/api/v1" } },
});
