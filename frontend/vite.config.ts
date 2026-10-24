import { defineConfig } from "vite";
export default defineConfig({
  build: {
    rollupOptions: { input: { canvas: "index.html", replay: "replay.html" } },
  },
  server: {
    proxy: {
      "/api": { target: "http://127.0.0.1:8767", changeOrigin: true },
      "/legacy": { target: "http://127.0.0.1:8767", changeOrigin: true },
      "/review.js": { target: "http://127.0.0.1:8767", changeOrigin: true },
      "/review.css": { target: "http://127.0.0.1:8767", changeOrigin: true },
      "/approval.js": { target: "http://127.0.0.1:8767", changeOrigin: true },
    },
  },
});
