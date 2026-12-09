import { defineConfig } from "vite";
export default defineConfig({
  clearScreen: false,
  server: {
    port: 5173, strictPort: true,
    // dev only: lets a desktop browser reach the GSD API (it only allows the kiosk's origin). Run with VITE_GSD_URL=/gsd.
    proxy: { "/gsd": { target: "http://nas.local:8787", changeOrigin: true, rewrite: (p) => p.replace(/^\/gsd/, "") } },
  },
  build: { target: "es2020", outDir: "dist" },
});
