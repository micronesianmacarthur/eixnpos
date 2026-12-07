# ADR 0011 — Frontend is React with MUI, themed by MaterialPro React

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../base.md`](../base.md) "Theme", [`0010-theme-and-offline.md`](0010-theme-and-offline.md)

## Context

[ADR 0010](0010-theme-and-offline.md) pinned the frontend to Angular because the chosen theme —
MaterialM Angular Free — is an Angular Material application. The owner then chose a different
template, **MaterialPro React Admin Free** (`wrappixel/materialpro-react-lite`), on the grounds that
the React theme ecosystem is much larger and a one-person shop benefits from that more than from
Material being first-party.

No application code existed when this was decided, so reversing the framework costs two documents and nothing else.
This ADR supersedes ADR 0010; the offline requirement it established is carried forward unchanged.

The new template's `index.html` requests exactly one external resource (Poppins from Google Fonts),
and its icons are *mostly* npm packages (`@mui/icons-material`, `@tabler/icons-react`). **It is still
not offline as shipped**: the shell renders its icons through `@iconify/react`, which fetches the
Solar icon set from `api.simplesvg.com` / `api.unisvg.com` at runtime. A production build loaded in a
browser makes exactly two external requests, both to those Iconify hosts; blocking them leaves the
page working but drops the icon count from 28 SVGs to 9 — the sidebar and header lose theirs.

## Decision

1. **The frontend is React 19 + TypeScript, built with Vite, styled with MUI 9**, which is what this
   theme is. Charts use **ApexCharts** (bundled), which is also the component the Dashboard PRD's area
   chart is expected to use.
2. **We adopt the theme, not the template**: the MUI theme (palette, typography, spacing, component
   overrides) and the sidebar/card/table styling are extracted into the app's own theme layer. The
   template's demo pages, marketing pages, multi-framework preview links and vendor buttons are not
   carried over.
3. **Offline is a hard requirement** and is satisfied the same way as in ADR 0010:
   - Poppins is **self-hosted** (woff2 under the app's asset folder, `@font-face`, `font-display: swap`);
     the `fonts.googleapis.com` `<link>` in `index.html` and the `Poppins` family name in
     `src/theme/Typography.tsx` both point at the local face;
   - icons come from **bundled npm packages only**: `@iconify/react` and its runtime Iconify API calls
     are **removed**, and every icon in the shell is replaced with a `@tabler/icons-react` or
     `@mui/icons-material` component. This is a build-time change, not a runtime configuration, and it
     is what makes the icon claim true;
   - images, logos and the favicon are vendored; the template's remote logo and demo URLs are removed;
   - a `default-src 'self'`-based CSP is the guard rail;
   - a build-time scan fails on any `http(s)://` reference in shipped HTML/CSS/JS.
4. **Licence**: the vendor's page states MIT (release v6.1.0). The repository ships no `LICENSE` file
   and its `package.json` is unbumped (`0.0.0`), so the pinned commit is recorded in `base.md` and the
   MIT notice is carried into the app once obtained.

## Consequences

- React 19 and MUI 9 are recent majors; the template's dependencies move fast, so the pinned commit and
  the build check are what keep an upgrade from silently reintroducing the Google Fonts link.
- MUI's theming is the token layer: palette, typography and component overrides live in one place, which
  is what makes a later re-skin a one-file change rather than a component rewrite.
- Choosing ApexCharts here constrains charting across the app; a second chart library is a decision, not
  a convenience.
- The offline procedure in `offline-first-frontend` still applies on every template bump: grep for
  external origins, vendor fonts, then load the production build with the network actually off.
