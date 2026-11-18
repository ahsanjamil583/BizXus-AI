import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import process from "node:process";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const proxy = {
    "/api": {
      target: env.API_PROXY_TARGET || "http://127.0.0.1:8000",
      changeOrigin: true,
      configure(proxy) {
        proxy.on("error", (error, _request, response) => {
          const unavailable = ["ECONNREFUSED", "ECONNRESET", "ETIMEDOUT", "EHOSTUNREACH", "ENETUNREACH", "ENOTFOUND", "EAI_AGAIN"].includes(error.code);
          if (!unavailable || typeof response.writeHead !== "function" || response.headersSent || response.writableEnded) return;
          response.writeHead(503, { "Content-Type": "application/json", "Cache-Control": "no-store" });
          response.end(JSON.stringify({
            detail: "The server is starting or temporarily unavailable. Please wait a moment and try again.",
          }));
        });
      },
    },
    "/uploads": env.API_PROXY_TARGET || "http://127.0.0.1:8000",
    "/whatsapp-bridge": { target: env.WHATSAPP_BRIDGE_URL || "http://127.0.0.1:3005", rewrite: (path) => path.replace(/^\/whatsapp-bridge/, ""), headers: { "X-Forwarded-Prefix": "/whatsapp-bridge" } },
  };
  const allowedHosts = (env.NGROK_HOST || "").split(",").map((host) => host.trim().replace(/^https?:\/\//, "").replace(/\/$/, "")).filter(Boolean);
  return {
  plugins: [react()],
  server: {
    port: 5173,
    allowedHosts,
    proxy,
  },
  preview: { allowedHosts, proxy },
  build: {
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        manualChunks: {
          vendor: ["react", "react-dom", "react-router-dom"],
          query: ["@tanstack/react-query"],
          icons: ["lucide-react"],
        },
      },
    },
  },
  };
});
