import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";

// Testing Library only cleans up automatically when the test framework's globals exist; this
// project imports them explicitly, so the hook is explicit too.
afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

beforeEach(() => {
  window.localStorage.clear();
});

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
