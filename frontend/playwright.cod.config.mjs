import { defineConfig } from "@playwright/test";
import preview from "./playwright.preview.config.mjs";

export default defineConfig({
  ...preview, testDir: "./tests/cod-collections", timeout: 60000, expect: { timeout: 12000 },
  webServer: preview.webServer.map((server, index) => index === 0 ? {
    ...server, command: "python -m uvicorn tests.cod_browser_app:app --host 127.0.0.1 --port 18189",
    env: { ...server.env, BIZXUS_COD_BROWSER_TEST: "1" },
  } : server),
});
