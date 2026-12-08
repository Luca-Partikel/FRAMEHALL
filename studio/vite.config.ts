/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Core serves the API and, in production, the built Studio from the same
// origin (ADR-0008). In development, Vite proxies the API paths to a locally
// running Core so cookies and CSRF behave as in production.
const coreUrl = process.env.FRAMEHALL_CORE_URL ?? "http://127.0.0.1:8080";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: coreUrl, changeOrigin: false, ws: true },
      "/health": { target: coreUrl, changeOrigin: false },
    },
  },
  preview: {
    port: 4173,
    strictPort: true,
  },
  build: {
    target: "es2023",
    sourcemap: true,
    // Emit every asset as a file: no data: URIs, so the Content Security Policy can stay strict.
    assetsInlineLimit: 0,
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: true,
    restoreMocks: true,
  },
});
