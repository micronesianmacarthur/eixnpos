import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { afterAll, afterEach, beforeAll, beforeEach } from "vitest";

import { DEFAULT_SHOP, apiUrl, server } from "./msw";
import { DASHBOARD_EMPTY } from "./dashboard";

// Testing Library only cleans up automatically when the test framework's globals exist; this
// project imports them explicitly, so the hook is explicit too.
afterEach(() => {
  cleanup();
  window.localStorage.clear();
  // Cookies are the client's CSRF source (frontend.md §4), so one test's token must not leak into
  // the next test's request.
  for (const cookie of document.cookie.split(";")) {
    const name = cookie.split("=")[0]?.trim();
    if (name) {
      document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/`;
    }
  }
});

beforeEach(() => {
  window.localStorage.clear();
  // The sign-in card reads the shop's identity before there is a session, so any test that renders
  // a signed-out screen would otherwise need its own handler for a read it does not care about. A
  // test about the identity replaces this with `server.use(...)` and wins on handler order.
  server.use(http.get(apiUrl("/shop"), () => HttpResponse.json(DEFAULT_SHOP)));
  // The dashboard is the landing route, so a guard, shell or redirect test can mount it without
  // being about it. The card's own tests override this with their own payload.
  server.use(http.get(apiUrl("/dashboard"), () => HttpResponse.json(DASHBOARD_EMPTY)));
});

// The network is MSW's for every test (frontend.md §9). A request with no handler fails the test:
// an unstubbed call would otherwise reach the jsdom origin and answer a meaningless 404.
beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

// jsdom ships no matchMedia, which MUI's useMediaQuery reads. The shell is desktop-first — the
// left rail is a sidebar and the overlay drawer is the narrow-client fallback — so `min-width`
// queries match and `max-width` queries do not.
window.matchMedia = (query: string) => ({
  matches: !query.includes("max-width"),
  media: query,
  onchange: null,
  addListener: () => {},
  removeListener: () => {},
  addEventListener: () => {},
  removeEventListener: () => {},
  dispatchEvent: () => false,
});

// jsdom ships no ResizeObserver either, and the dashboard's chart observes its container (and
// ApexCharts asks for one too). The stub is inert: a test that needs a resize drives its own
// observer, and every other test simply gets a quiet no-op.
if (typeof globalThis.ResizeObserver === "undefined") {
  class InertResizeObserver implements ResizeObserver {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  }
  globalThis.ResizeObserver = InertResizeObserver;
}
