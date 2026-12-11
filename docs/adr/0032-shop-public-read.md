# ADR 0032 — A public /api/shop read serves the shell; management stays gated

- **Status:** Accepted
- **Date:** 2026-12-11
- **Deciders:** Product owner, Engineering (planner decision card t_2601e2e1)
- **Related:** ../prd/app-settings.md §4, ../spec/app-settings.md §5/§7/§8, ../spec/frontend.md §5, ../spec/users.md §3, 0002-fixed-role-capabilities.md

## Context

The SPA needs two reads the App Settings API does not grant. The sign-in card must render the business name and logo before there is a session, and every money cell on a cashier's till must format with the shop currency. Both GET /api/settings/business and GET /api/settings/localisation are wrapped in require_role(request.user, *SETTINGS_ROLES) with SETTINGS_ROLES = ("MANAGER", "ADMIN"), so an anonymous caller and a cashier get 403. A 403 is not retried and does not expire the session, so <Money/> would render its pending ellipsis forever and the login card would show no identity.

/api/auth/me cannot carry the values: it requires a session (the middleware refuses anonymous requests with 401) and returns only the user's identity, role and forced-change flag. A constant is forbidden: the App Settings PRD §6 says settings are server-authoritative, read per page load, and never derived locally.

Options were: (1) one minimal public read returning only what the shell needs; (2) split an anonymous identity read from a localisation read open to every signed-in role, keeping management manager/admin; (3) change the frontend spec (embed in /api/auth/me, impossible pre-auth, or a constant, forbidden).

## Decision

1. Add GET /api/shop, read-only, anonymous and every role. It returns exactly business_name, logo_url, currency and timezone, read from the same app_settings.services.get() singleton and shaped by the same serializer conventions as the settings endpoints. It writes nothing, is not audited, carries no version (no optimistic locking) and no other field.
2. The endpoint is public in the session gate: "/api/shop" joins PUBLIC_PATHS in users/middleware.py, and the view declares authentication_classes = [] and permission_classes = [AllowAny] so DRF's default IsAuthenticated cannot answer 401 first. It is the only new public API read.
3. The App Settings API keeps SETTINGS_ROLES = ("MANAGER", "ADMIN") on every management route, reads included. Only /api/shop is open. The PRD §4 table gains a row and note 5 fixing the cashier and anonymous rows: the shell read is allowed to any caller, while /settings and every /api/settings/* route remain manager/admin and a cashier still cannot open the area.
4. The response carries Cache-Control: no-store so a manager's edit is visible on the next page load; the SPA already caches nothing across loads, and the logo file keeps its own no-cache.
5. The endpoint is a projection of one row, not a second source: no new model, no new table, no new query logic. The logo URL expression is extracted into a helper shared with BusinessSerializer so the two cannot drift.

Options 2 and 3 are rejected: option 2 adds a second public route and widens the settings API to cashiers for no gain, and option 3 is impossible pre-auth (/api/auth/me 401s anonymously) or forbidden by PRD §6 (a constant).

## Consequences

- One route, one serializer, one test; the sign-in card and the cashier till both work off the same four values.
- Anonymous callers learn the shop name, logo, currency and timezone. All are already public or non-sensitive: the name and logo are on the sign-in card and receipts, and currency/timezone are not secrets. No management field (phone, email, website, tax, defaults, interface, security, audit, backups, denominations) is exposed.
- A cashier's /sale gets a real currency instead of the pending ellipsis; a manager's later edit appears on the next load.
- The app-settings PRD §4 role table gains a row and note 5; the implementation spec §5 gains the route, §7 the test and §8 the decision record. docs/spec/frontend.md §5 names /api/shop as the shell read.
- If the product later wants contact details or more settings on the shell, they are added here deliberately; v1 keeps the four.
