import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * frontend.md §9 — the frontend acceptance card's list, quoted row by row and mapped to the test
 * that proves it. Every row was verified at the UI against merged main, not assumed; the map
 * below is executable: it refuses to pass if a proving file goes missing or loses its marker.
 *
 * §9's list, verbatim:
 *
 *   - "Vitest + Testing Library for components and hooks; MSW mocks the API at the network
 *     boundary, so the client, the error mapping and the query layer are exercised together."
 *       → every suite under src/ renders through ../test/render with ../test/msw.
 *   - "Assert the things that break: money formatting from strings, the error table in §4, the
 *     guard redirects, the cart-leave warning, uppercase input."
 *   - "Playwright joins when the sale screen exists: one end-to-end path (sign in, ring a sale,
 *     void it) as the smoke test CI can run." → e2e/smoke.spec.ts (sign in, open a session,
 *     ring a cash sale, void it) against a running, seeded backend.
 *   - "A screen's PRD acceptance criteria are the test list; this document adds the shell-level
 *     ones above." → each feature spec's acceptance card has its own qe card and suite.
 *
 * The §4 error table, row by row (each proven through MSW, i.e. through the client and the query
 * layer together — api/errors.test.tsx renders both halves):
 *
 *   | 401 | "return to /login?returnTo="            | api/errors.test.tsx — "the 401 row through the app" (returns to /login?returnTo=, marks the session ended) |
 *   | 403 | "inline 'You are not allowed to do that'; never a silent no-op" | api/errors.test.tsx:105 (inline, no silent no-op) and inventory/AdjustmentListScreen.test.tsx:179 (inline alert) |
 *   | 404 | "the screen's empty state"              | api/errors.test.tsx — "404 renders the empty surface" and the not-found route (screens/Forbidden.test.tsx) |
 *   | 409 | "inline conflict naming the state that changed, plus a refresh action" | inventory/AdjustmentListScreen.test.tsx:160 (names the open adjustment and its opener) |
 *   | 422 | "field errors bound to their inputs; the rest of the form keeps its state" | inventory/ReceiveScreen.test.tsx:231 and api/errors.test.tsx:44 |
 *   | network / 5xx | "offline banner with Retry; the form keeps its values" | api/errors.test.tsx:165 — the Retry actually re-runs the request |
 *
 * §3's guard redirects (auth/guards.test.tsx): signed-out → /login?returnTo=<path>; the forced
 * password change; a signed-in visitor leaves /login for /dashboard, never back to returnTo.
 * The role gate hides the menu item and renders /403 on a direct URL, never a silent redirect
 * (screens/Forbidden.test.tsx, inventory/ReceiveScreen.test.tsx:402, AdjustmentScreen.test.tsx:243).
 *
 * The cart-leave warning: sale/SaleScreen.test.tsx:298 — "asks before navigating away and keeps
 * the cart until the leave is confirmed" (and ReturnMode.test.tsx:362 for the mode overlays).
 *
 * Uppercase input: input/uppercase.test.tsx and every screen suite that types a code field.
 *
 * The screen-level criteria the server cards could not prove:
 *
 *   - the till's session bar with no session → sale/SaleScreen.test.tsx:50 ("with no session,
 *     says so, offers Open session and posts the prefilled float"; the guard is a prompt, never
 *     a redirect loop)
 *   - the blind close steps in the DOM → close/CloseScreen.test.tsx:164 ("step 1 — the blind
 *     count"; no expected figure, no difference rendered until the summary step)
 *   - the dashboard's no-session and STALE states → dashboard/DashboardScreen.test.tsx:83
 *     ("no-session") and :270 (the STALE backup)
 *   - the sales-manager's role-specific hand-off → salesManager/SalesManagerScreen.test.tsx
 *     (the hand-off card's content follows the caller's role)
 *   - the adjustment sheet's blind open payload → inventory/AdjustmentScreen.test.tsx:68
 *     (expected, difference and unit cost are smuggled into the fixture and the DOM must stay
 *     clean; the product search keeps on-hand out too)
 *   - the frozen settings tab → settings/SettingsScreen.test.tsx:130 (renders as text with the
 *     lock and the PRD's explanation, no input)
 *   - the receipt title parity between /receipt/:number and the sales-manager re-display →
 *     salesManager/SalesManagerScreen.test.tsx:382 (the one ReceiptDocument: same title, same
 *     void marker)
 *
 * Outside this suite, deliberately (frontend.md §8 and the v1 scope):
 *
 *   - real shop-LAN connectivity — ADR 0027's plain-http LAN is a deployment property, not a
 *     property the unit or e2e environment can observe;
 *   - the CSP in the deployed image — served by Django (ops/deployment.md §10), verified by the
 *     image build, not by the SPA's tests;
 *   - printing — the receipt document is rendered as text here; the printer itself is out of
 *     scope in v1.
 */

/** The §9 rows and the file + marker string that proves each. */
const PROOF: ReadonlyArray<{ row: string; file: string; marker: string }> = [
  {
    row: "money formatting from strings",
    file: "money/money.test.ts",
    marker: 'survives parse and format exactly: "1234.50"',
  },
  {
    row: "§4 401 → /login?returnTo=",
    file: "api/errors.test.tsx",
    marker: "returns to /login?returnTo=, marks the session expired",
  },
  {
    row: "§4 403 → inline, never a silent no-op",
    file: "api/errors.test.tsx",
    marker: 'screen.findByText("You are not allowed to do that.")',
  },
  {
    row: "§4 404 → the screen's empty state",
    file: "api/errors.test.tsx",
    marker: '[404, "empty"],',
  },
  {
    row: "§4 409 → names the state that changed, plus refresh",
    file: "inventory/AdjustmentListScreen.test.tsx",
    marker: 'findByTestId("start-count-conflict")',
  },
  {
    row: "§4 422 → field errors bound to their inputs",
    file: "api/errors.test.tsx",
    marker: 'expect(inputErrorProps(invalid, "qty")).toEqual({ error: true, helperText: "Only 2.000 left." })',
  },
  {
    row: "§4 network/5xx → offline banner with Retry",
    file: "api/errors.test.tsx",
    marker: "its Retry actually re-runs the request",
  },
  {
    row: "§3 guard redirects",
    file: "auth/guards.test.tsx",
    marker: '"/login?returnTo=%2Finventory%2Fproducts%2F12%3Ftab%3Dstock"',
  },
  {
    row: "§3 role gate: /403, never a silent redirect",
    file: "screens/Forbidden.test.tsx",
    marker: "renders the 403 page for a cashier's direct URL into a staff area",
  },
  {
    row: "§3 cart-leave warning",
    file: "sale/SaleScreen.test.tsx",
    marker: "asks before navigating away and keeps the cart until the leave is confirmed",
  },
  {
    row: "uppercase input",
    file: "input/uppercase.test.tsx",
    marker: "describe",
  },
  {
    row: "the till's session bar with no session",
    file: "sale/SaleScreen.test.tsx",
    marker: "with no session, says so, offers Open session and posts the prefilled float",
  },
  {
    row: "the blind close steps in the DOM",
    file: "close/CloseScreen.test.tsx",
    marker: 'describe("step 1 — the blind count"',
  },
  {
    row: "the dashboard's no-session state",
    file: "dashboard/DashboardScreen.test.tsx",
    marker: 'toHaveTextContent("No session open")',
  },
  {
    row: "the dashboard's STALE state",
    file: "dashboard/DashboardScreen.test.tsx",
    marker: "DASHBOARD_STALE_BACKUP",
  },
  {
    row: "the sales-manager's role-specific hand-off",
    file: "salesManager/SalesManagerScreen.test.tsx",
    marker: "the hand-off for each role",
  },
  {
    row: "the adjustment sheet's blind open payload",
    file: "inventory/AdjustmentScreen.test.tsx",
    marker: 'describe("the open count sheet is blind"',
  },
  {
    row: "the frozen settings tab",
    file: "settings/SettingsScreen.test.tsx",
    marker: "renders a frozen Localisation as text with the lock and the PRD's explanation, no input",
  },
  {
    row: "receipt title parity between /receipt/:number and the sales-manager re-display",
    file: "salesManager/SalesManagerScreen.test.tsx",
    marker: "renders the same title and void marker the till's receipt screen renders",
  },
];

describe("frontend.md §9's acceptance table", () => {
  it("names a proving test for every row, and the proof is still in the tree", () => {
    expect(PROOF.length).toBe(19);

    for (const { row, file, marker } of PROOF) {
      const source = readFileSync(resolve(import.meta.dirname, file), "utf8");
      expect(source.includes(marker), `${row}: no "${marker}" in ${file}`).toBe(true);
    }
  });
});
