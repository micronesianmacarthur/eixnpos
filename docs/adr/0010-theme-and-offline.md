# ADR 0010 — Frontend is Angular on MaterialM, and the theme must work offline

- **Status:** Superseded by [ADR 0011](0011-theme-materialpro-react.md) — the frontend moved to React with MaterialPro React; the offline requirement below carries forward unchanged.
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../base.md`](../base.md) "Theme", [`../prd/dashboard.md`](../prd/dashboard.md)

## Context

`base.md` named the frontend only as "TypeScript", leaving the framework open. The chosen look
is **MaterialM Angular Free** (`wrappixel/materialm-angular-free`), an Angular 21 application
built on Angular Material, Tailwind 4, Tabler icons and ApexCharts.

The till runs on a shop workstation whose internet connection cannot be relied on, and the
template as shipped requests five things from other origins: Inter and Material Icons from
`fonts.googleapis.com`, a preconnect to `fonts.gstatic.com`, `iconify.min.js` from
`code.iconify.design`, and a duplicate Google Fonts `@import` inside `_variables.scss`. With no
network, the interface renders in a fallback font with empty icon boxes — a failure that only
appears at the counter, which is the worst place to find it.

## Decision

1. **The frontend is Angular 21 with Angular Material 21 and Tailwind 4**, because that is what
   the theme is; porting its Material 3 palette and typography to another framework would mean
   rebuilding every component the theme provides.
2. **We adopt the theme, not the template**: palette, type scale, spacing/radius/shadow tokens,
   card and table styling and the sidebar shell are extracted into one token layer. Demo pages,
   marketing pages, i18n scaffolding and third-party logos are not carried over.
3. **Offline is a hard requirement.** The production build must render every screen with
   networking disabled:
   - all fonts self-hosted (`assets/fonts`, `@font-face`, `font-display: swap`);
   - Material Icons self-hosted, `iconify` removed, icons from the bundled Tabler set;
   - every image, logo and favicon vendored under `assets/`;
   - no CDN script, remote stylesheet or analytics call anywhere in the runtime;
   - a `default-src 'self'`-based CSP, so an external reference fails visibly rather than
     silently 404ing on the shop's network.
4. **Two checks keep it true**: a manual load of the built app with the network off, and a
   build-time scan that fails when shipped HTML, CSS or JS contains an `http(s)://` reference.
5. **Licence**: the vendor's page states MIT for the free template while the repository ships no
   `LICENSE` file; the attribution is recorded in `base.md` and the notice is carried into the
   app once obtained.

## Consequences

- The frontend framework is no longer an open question. Choosing otherwise later costs the
  component layer, not the design — the token layer is what would travel.
- The bundle carries Angular Material and ApexCharts; that is accepted for the speed of getting a
  coherent Material interface, and it is why "add another chart library" is not a casual request.
- Self-hosted fonts add a few hundred kilobytes to the repository and require the icon glyphs to
  be kept in step with the icons actually used.
- Any future integration that reaches the internet — a card terminal, an email provider, a CDN
  for images — breaks the CSP by design and must be raised as a decision, not slipped in.
- The theme's version is pinned in `base.md`; upgrading it is a reviewed change, because a
  template upgrade can silently reintroduce the external font links this ADR removes.
