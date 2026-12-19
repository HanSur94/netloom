import { cpSync } from "node:fs";
import { join } from "node:path";
import { defineConfig } from "vitest/config";

// `npm run dev` proxies the API to a running netloom.py (NETLOOM_VIEW_URL,
// default the usual demo port); `npm run build` writes dist/, which
// netloom serves at / (and, for old links, at /v6/).
const backend = process.env.EDA_VIEW_URL || "http://127.0.0.1:8797";

// pdf.js loads character maps, the standard fonts and its image decoders at
// run time: ship them next to the bundle (dist/pdfjs/), so nothing comes from a CDN
const pdfjsAssets = () => ({
  name: "netloom-pdfjs-assets",
  apply: "build" as const,
  closeBundle() {
    for (const dir of ["cmaps", "standard_fonts", "wasm", "iccs"]) {
      cpSync(join("node_modules", "pdfjs-dist", dir), join("dist", "pdfjs", dir), { recursive: true });
    }
  },
});

export default defineConfig({
  base: "/",
  plugins: [pdfjsAssets()],
  server: { proxy: { "/api": { target: backend, changeOrigin: false }, "/mermaid.min.js": { target: backend, changeOrigin: false } } },
  // three.js (3D view) and pdf.js (datasheets) are lazily loaded chunks of their own
  build: { outDir: "dist", emptyOutDir: true, sourcemap: true, chunkSizeWarningLimit: 800 },
  test: { environment: "node", include: ["test/**/*.test.ts", "src/**/*.test.ts"] },
});
