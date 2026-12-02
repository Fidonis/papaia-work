/// <reference types="vitest/config" />
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// work-bff serves every document; the build only produces the entry's script and stylesheets
// and the manifest (dist/.vite/manifest.json) from which work-bff links them.
const entry = "src/main.tsx";

// In development the browser opens Vite. Vite answers its own paths (its client, the modules
// under /src, the dependencies, the files in public/) and forwards everything else to work-bff:
// the documents, /api, /auth and the kit's routes under /_kit. The session cookie stays on one
// origin exactly as behind the production proxy.
const bff = process.env.WORK_BFF_URL ?? "http://localhost:8400";
const vitePaths = String.raw`^/(?!@|src/|node_modules/|favicon\.svg$|theme-init\.js$)`;

// The tests live outside the project, in tests/work-web at the repository root, and import the
// front end's modules as "@/…".
const tests = fileURLToPath(new URL("../../tests/work-web", import.meta.url));

export default defineConfig({
  plugins: [react()],
  // No index.html: work-bff writes the document (src/work-bff/work_bff/frame/documents.py).
  appType: "custom",
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      [vitePaths]: { target: bff, changeOrigin: false },
    },
  },
  build: {
    sourcemap: false,
    // Every asset as a file: inlined data: URIs (small font subsets) would need a weaker CSP.
    assetsInlineLimit: 0,
    chunkSizeWarningLimit: 1200,
    manifest: true,
    rolldownOptions: { input: entry },
  },
  test: {
    dir: tests,
    environment: "jsdom",
    globals: true,
    setupFiles: [`${tests}/setup.ts`],
    css: false,
  },
});
