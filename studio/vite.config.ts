/// <reference types="vitest/config" />
import { readFileSync } from "node:fs";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Core serves the API and, in production, the built Studio from the same
// origin (ADR-0008). In development, Vite proxies the API paths to a locally
// running Core so cookies and CSRF behave as in production.
const coreUrl = process.env.FRAMEHALL_CORE_URL ?? "http://127.0.0.1:8080";

// Sent as `client_version` at sign-in, so the session list shows which Studio signed in.
const { version } = JSON.parse(readFileSync(new URL("package.json", import.meta.url), "utf8")) as {
  version: string;
};

export default defineConfig({
  plugins: [react(), tailwindcss()],
  define: { __STUDIO_VERSION__: JSON.stringify(version) },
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
    rolldownOptions: {
      output: {
        // Libraries change less often than Studio itself: separate chunks stay cached
        // across Studio updates and keep every chunk under the size warning.
        codeSplitting: {
          groups: [
            {
              name: "react",
              test: /[\\/]node_modules[\\/](react|react-dom|scheduler|react-router)[\\/]/,
            },
            {
              name: "react-aria",
              test: /[\\/]node_modules[\\/](react-aria-components|react-aria|react-stately|@react-aria|@react-stately|@react-types|@internationalized|@swc)[\\/]/,
            },
            { name: "server-data", test: /[\\/]node_modules[\\/](@tanstack|openapi-fetch)[\\/]/ },
          ],
        },
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: true,
    restoreMocks: true,
  },
});
