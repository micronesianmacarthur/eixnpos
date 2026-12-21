/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The SPA is served by Django from `staticfiles` on the same origin (ADR 0014 §4), so a
// production build references its assets under `/static/`. In dev the Vite server owns `/`,
// and `/api`, `/media`, `/admin` and `/static` are proxied to Django so both halves share one
// origin — `/static` because the Django admin's own CSS and JS live there.
export default defineConfig(({ command }) => ({
  base: command === "build" ? "/static/" : "/",
  plugins: [react()],
  build: {
    outDir: "dist",
    // No source maps ship: they would double the collected static set and leak the sources.
    sourcemap: false,
    // Keep the asset names hashed by content — Vite's own hashing is what makes Django's
    // long cache headers safe without ManifestStaticFilesStorage rewriting our paths.
    rollupOptions: { output: { entryFileNames: "assets/[name]-[hash].js" } },
  },
  server: {
    port: 5173,
    // `changeOrigin: false` keeps the browser's Host header, so Django sees the SPA's origin
    // (`localhost:5173`) rather than its own. Vite's string shorthand sets `changeOrigin: true`,
    // which rewrote Host to 127.0.0.1:8000 while the browser sent `Origin: http://localhost:5173`,
    // so CSRF refused every unsafe request (ADR 0014 §4, spec §4). The object form is required
    // to pass the option at all.
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: false },
      "/admin": { target: "http://127.0.0.1:8000", changeOrigin: false },
      // The Django admin's own CSS and JS. Without this line `/admin/` is proxied (the page
      // answers) but its assets are not: Vite answers them with the SPA's index.html, so the
      // admin opened through the dev server arrives unstyled and without JS. In the image Django
      // serves `/admin/` and `/static/` from one origin, so this entry is dev-only.
      "/static": { target: "http://127.0.0.1:8000", changeOrigin: false },
      "/media": { target: "http://127.0.0.1:8000", changeOrigin: false },
      "/healthz": { target: "http://127.0.0.1:8000", changeOrigin: false },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
    // Vitest's 5 s default is a browser-test budget for one file in isolation. Every file here
    // runs a jsdom, MSW and MUI, and the suite now runs more files than this machine has cores,
    // so a form-heavy test (sign-in's typed credentials) can spend most of 5 s queued behind its
    // neighbours. 15 s is still a bound: a hung test still fails, it just no longer fails for
    // being scheduled late.
    testTimeout: 15_000,
  },
}));
