import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// API base is read at runtime from import.meta.env.VITE_API_BASE
// (see src/lib/api.ts). A dev proxy is optional; we call the API directly
// and the backend enables CORS for the Vite dev origin.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
  },
});
