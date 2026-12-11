/**
 * MSW at the network boundary (frontend.md §9, F6).
 *
 * The thing under test is the client's handling of the API — statuses, envelopes, retries — so the
 * network is the seam: handlers answer real `fetch` calls, and the client, the §4 mapping and the
 * query layer run exactly as they do against Django. A request no handler claims is an error
 * rather than a silent passthrough, so a test that forgets a handler fails instead of going to the
 * internet.
 */

import { HttpResponse } from "msw";
import { setupServer } from "msw/node";

/** jsdom serves every test from one origin; the client's `/api/...` is relative to it. */
export const API_ORIGIN = window.location.origin;

/** The absolute URL a handler must match for an `/api` path. */
export function apiUrl(path: string): string {
  return `${API_ORIGIN}/api${path}`;
}

/** The error envelope of spec/README.md §6. */
export type ErrorEnvelope = {
  error: { code: string; message: string; fields?: Record<string, string> };
};

export function errorEnvelope(
  code: string,
  message: string,
  fields?: Record<string, string>,
): ErrorEnvelope {
  return { error: { code, message, ...(fields ? { fields } : {}) } };
}

/** A refusal with the envelope, as Django's API writes one. */
export function apiRefusal(
  status: number,
  code: string,
  message: string,
  fields?: Record<string, string>,
): ReturnType<typeof HttpResponse.json> {
  return HttpResponse.json(errorEnvelope(code, message, fields), { status });
}

/**
 * `GET /api/shop` as ADR 0032 shapes it: the public identity read (anonymous and every role) that
 * the sign-in card uses for the business name and logo. `setup.ts` serves this as the default so a
 * test that renders a signed-out screen has one harmless constant under it, and a test about the
 * identity itself overrides it with `server.use(...)`.
 */
export const DEFAULT_SHOP = {
  business_name: "The Shop",
  logo_url: null,
  currency: "USD",
  timezone: "Pacific/Pohnpei",
};

export const server = setupServer();
