# ADR 0014 — Django serves the SPA and the API from one origin

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../base.md`](../base.md) "Stack", [`../prd/users.md`](../prd/users.md) §3, [`../adr/0010-theme-and-offline.md`](0010-theme-and-offline.md), [`0011-theme-materialpro-react.md`](0011-theme-materialpro-react.md)

## Context

The stack is a Django/DRF backend and a React SPA in one Docker container, on a shop workstation
whose network may be down. Three deployment shapes were live: one origin with Django serving the
built SPA, static files from a sidecar nginx, or a separately hosted frontend with CORS.

Session auth, the CSP from the theme decision, and offline behaviour all depend on this choice.

## Decision

1. **One origin, one container.** Django serves the built SPA at `/`, the API under `/api/`, and
   the Django admin under `/admin/`. No second web server in v1.
2. **Authentication is Django's session cookie** (`HttpOnly`, `SameSite=Lax`, `Secure` behind TLS),
   with **CSRF tokens** on every unsafe method. No bearer tokens, no CORS configuration.
3. **`connect-src 'self'`** in the CSP is now literally true: the SPA talks only to the API on the
   same origin.
4. Static assets are collected by Django (`collectstatic`) and served with long cache headers and
   hashed filenames; the SPA fallback route returns `index.html` for any non-API path so a deep
   link works on refresh.
5. `/api/` must never fall through to the SPA fallback: an unknown API path returns a JSON 404,
   not the app shell.

## Consequences

- No CORS, no token storage, no refresh-token rotation — a whole class of auth bugs does not exist.
- Every SPA route must be added to the fallback **after** the API prefix, or a mistyped endpoint
  returns HTML and the frontend reports a parse error instead of a 404.
- A future CDN or separate frontend host reopens this decision; the token alternative is a real
  design, not a config change.
- Because the API and app share an origin, the offline build serves the SPA from the same
  container with no external host to fail.
