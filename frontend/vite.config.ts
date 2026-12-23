import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // REST and WebSocket (/api/ws) go to the backend.
    proxy: { "/api": { target: "http://localhost:8000", ws: true } },
  },
});
