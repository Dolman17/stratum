import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: { port: 5173, strictPort: true, proxy: { "/api": { target: process.env.STRATUM_API ?? "http://127.0.0.1:8000" } } },
  preview: { port: 5173, strictPort: true, proxy: { "/api": { target: process.env.STRATUM_API ?? "http://127.0.0.1:8000" } } },
  build: { target: "es2023", sourcemap: false, chunkSizeWarningLimit: 900 },
  test: { environment: "jsdom", setupFiles: ["src/test-setup.ts"], globals: true },
});
