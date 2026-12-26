import { copyFileSync, mkdirSync } from "node:fs";
import { defineConfig } from "vite";

/** Serve mGBA-WASM as local static files (/mgba/*) for BrowserPlayer. */
function copyEmulator(): void {
  const from = new URL("./node_modules/@thenick775/mgba-wasm/dist/", import.meta.url);
  const to = new URL("./public/mgba/", import.meta.url);
  mkdirSync(to, { recursive: true });
  for (const name of ["mgba.js", "mgba.wasm", "mgba.data"]) copyFileSync(new URL(name, from), new URL(name, to));
}

// The emulator uses threads (SharedArrayBuffer), which needs cross-origin isolation.
const headers = {
  "Cross-Origin-Opener-Policy": "same-origin",
  "Cross-Origin-Embedder-Policy": "require-corp",
};
const proxy = {
  "/api": { target: `http://127.0.0.1:${process.env.FE8_API_PORT || 8765}`, changeOrigin: true },
};

copyEmulator();

export default defineConfig({
  build: {
    rollupOptions: {
      // The editor library is large and changes rarely: keep it in its own chunk.
      output: { manualChunks: { codemirror: ["@codemirror/view", "@codemirror/state", "@codemirror/language", "@codemirror/autocomplete", "@codemirror/lint", "@codemirror/commands", "@codemirror/search"] } },
    },
  },
  server: {
    port: 5173,
    strictPort: false,
    headers,
    proxy,
  },
  preview: { headers, proxy },
});
