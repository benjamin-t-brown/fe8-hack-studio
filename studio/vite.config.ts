import { defineConfig } from "vite";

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
    proxy: {
      "/api": { target: "http://127.0.0.1:8765", changeOrigin: true },
    },
  },
});
