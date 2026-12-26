import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In development the dashboard talks to the API through this proxy, the same
// paths nginx serves in Docker: /api/* -> backend, /live -> backend WebSocket.
const API = process.env.API_URL ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: API, rewrite: (p) => p.replace(/^\/api/, "") },
      "/live": { target: API.replace(/^http/, "ws"), ws: true },
    },
  },
});
