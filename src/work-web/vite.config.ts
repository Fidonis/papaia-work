/// <reference types="vitest/config" />
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the browser talks to Vite; /api and /auth go on to work-bff, so the
// session cookie stays on one origin exactly as behind the production proxy.
const bff = process.env.WORK_BFF_URL ?? "http://localhost:8400";

// The tests live outside the project, in tests/work-web at the repository root, and import the
// front end's modules as "@/…".
const tests = fileURLToPath(new URL("../../tests/work-web", import.meta.url));

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: bff, changeOrigin: false },
      "/auth": { target: bff, changeOrigin: false },
      "/oauth": { target: bff, changeOrigin: false },
    },
  },
  build: {
    sourcemap: false,
    // Every asset as a file: inlined data: URIs (small font subsets) would need a weaker CSP.
    assetsInlineLimit: 0,
    chunkSizeWarningLimit: 1200,
  },
  test: {
    dir: tests,
    environment: "jsdom",
    globals: true,
    setupFiles: [`${tests}/setup.ts`],
    css: false,
  },
});
