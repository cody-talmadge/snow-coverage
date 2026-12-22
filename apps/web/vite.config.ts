import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";
import { loadEnv } from "vite";
import { getProductionMapStyleError } from "./src/lib/productionMapStyle";

export default defineConfig(({ mode, command }) => {
  if (command === "build" && mode === "production") {
    const env = loadEnv(mode, process.cwd(), "VITE_");
    const styleError = getProductionMapStyleError(env.VITE_MAP_STYLE_URL);
    if (styleError) throw new Error(styleError);
  }

  return {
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
  };
});
