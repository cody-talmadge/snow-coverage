import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": { target: process.env.DEV_API_PROXY_TARGET || "http://127.0.0.1:8000", changeOrigin: true },
      "/health": { target: process.env.DEV_API_PROXY_TARGET || "http://127.0.0.1:8000", changeOrigin: true }
    }
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.ts"
  }
});
