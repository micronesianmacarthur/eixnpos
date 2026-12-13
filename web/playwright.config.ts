/**
 * Playwright — frontend.md §9's e2e smoke: one end-to-end path (sign in, open a session, ring a
 * cash sale, void it) against a running backend with a seeded database.
 *
 * What this config assumes and what stays outside the suite (the card's honesty note):
 *   - The backend is already running and seeded: `uv run python manage.py migrate`,
 *     `uv run python manage.py seed_dev`, the built SPA collected (`npm run build`,
 *     `manage.py collectstatic`) and served by Django itself — the same origin, cookies and CSRF
 *     the image ships. This file starts none of that; point E2E_BASE_URL at the server.
 *   - Real shop-LAN connectivity: ADR 0027's plain-http LAN is a deployment property, not
 *     something the e2e environment observes.
 *   - The CSP in the deployed image: served by Django (ops/deployment.md §10), verified by the
 *     image build, not here.
 *   - Printing: the receipt is rendered as text; the printer itself is out of scope in v1.
 */
import { defineConfig } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  // One path, one worker: the sale's numbers and the open session are state.
  workers: 1,
  retries: 0,
  use: { baseURL, ignoreHTTPSErrors: true },
});
