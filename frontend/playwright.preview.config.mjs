import { randomBytes } from "node:crypto";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import { defineConfig } from "@playwright/test";

const frontend = path.dirname(fileURLToPath(import.meta.url));
const database = process.env.BIZXUS_PREVIEW_TEST_DB ||= `bizxus_preview_test_${randomBytes(8).toString("hex")}`;
if (!/^bizxus_preview_test_[a-f0-9]{16}$/.test(database)) throw new Error("Invalid disposable preview database name");
const mongoUri = process.env.BIZXUS_TEST_MONGODB_URI || "mongodb://127.0.0.1:27017";
const backend = "http://127.0.0.1:18189";

export default defineConfig({
  testDir: "./tests/storefront-preview",
  testMatch: "*.spec.mjs",
  timeout: 180000,
  expect: { timeout: 20000 },
  workers: 1,
  reporter: "list",
  globalTeardown: "./tests/storefront-preview/cleanup.mjs",
  use: {
    baseURL: "http://127.0.0.1:15189", viewport: { width: 1440, height: 1000 },
    launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined },
  },
  webServer: [
    {
      command: "python -m uvicorn tests.preview_browser_app:app --host 127.0.0.1 --port 18189",
      cwd: path.resolve(frontend, "../backend"), url: `${backend}/api/v1/health`, reuseExistingServer: false,
      timeout: 90000,
      env: {
        BIZXUS_PREVIEW_BROWSER_TEST: "1", MONGODB_URI: mongoUri, MONGODB_DB_NAME: database,
        MULTI_INSTANCE_MODE: "false", APP_ENV: "test", JWT_SECRET_KEY: randomBytes(48).toString("base64url"),
        DEFAULT_ADMIN_FULL_NAME: "", DEFAULT_ADMIN_EMAIL: "", DEFAULT_ADMIN_PHONE: "", DEFAULT_ADMIN_PASSWORD: "",
        OPENAI_API_KEY: "", GROQ_API_KEY: "", SMTP_HOST: "", SMTP_USERNAME: "", SMTP_PASSWORD: "",
        WHATSAPP_PROVIDER: "mock", RATE_LIMIT_ENABLED: "false", REPORT_SCHEDULER_ENABLED: "false", BCRYPT_ROUNDS: "4",
        LOCAL_UPLOAD_DIR: path.resolve(frontend, "test-results/preview-server/uploads"),
        CHROMA_PERSIST_DIRECTORY: path.resolve(frontend, "test-results/preview-server/chroma"),
        LOG_DIR: path.resolve(frontend, "test-results/preview-server/logs"),
      },
    },
    {
      command: "npm run dev -- --host 127.0.0.1 --port 15189 --strictPort",
      cwd: frontend, url: "http://127.0.0.1:15189", reuseExistingServer: false,
      env: { VITE_API_BASE_URL: "/api/v1", API_PROXY_TARGET: backend },
      timeout: 90000,
    },
  ],
});
