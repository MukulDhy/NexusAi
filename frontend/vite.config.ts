import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// The dev server proxies the API so the session cookie is same-origin (no CORS cookies needed).
export default defineConfig({
  build: { chunkSizeWarningLimit: 600 },
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/v1": { target: "http://localhost:8000", changeOrigin: false },
      "/health": "http://localhost:8000",
    },
  },
});
