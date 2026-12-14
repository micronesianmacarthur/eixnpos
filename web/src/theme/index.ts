import { alpha, createTheme, type Theme } from "@mui/material/styles";

import { brand, darkSurfaces, lightSurfaces } from "./palette";

/** Light is the default; dark is a device preference, never a server fact (ADR 0011). */
export type ThemeMode = "light" | "dark";

export const POPPINS = ["Poppins", "system-ui", "Segoe UI", "Roboto", "Arial", "sans-serif"].join(
  ", ",
);

export function buildTheme(mode: ThemeMode): Theme {
  const surfaces = mode === "dark" ? darkSurfaces : lightSurfaces;

  return createTheme({
    palette: {
      mode,
      primary: { main: brand.primary, contrastText: "#ffffff" },
      secondary: { main: brand.secondary, contrastText: "#ffffff" },
      success: { main: brand.success, contrastText: "#ffffff" },
      warning: { main: brand.warning, contrastText: "#ffffff" },
      error: { main: brand.error, contrastText: "#ffffff" },
      info: { main: brand.info, contrastText: "#ffffff" },
      background: { default: surfaces.background, paper: surfaces.paper },
      text: { primary: surfaces.textPrimary, secondary: surfaces.textSecondary },
      divider: surfaces.divider,
    },
    shape: { borderRadius: 8 },
    typography: {
      fontFamily: POPPINS,
      fontSize: 14,
      h1: { fontSize: "2rem", fontWeight: 600 },
      h2: { fontSize: "1.6rem", fontWeight: 600 },
      h3: { fontSize: "1.4rem", fontWeight: 600 },
      h4: { fontSize: "1.2rem", fontWeight: 600 },
      h5: { fontSize: "1.05rem", fontWeight: 600 },
      h6: { fontSize: "1rem", fontWeight: 600 },
      subtitle1: { fontWeight: 500 },
      button: { fontWeight: 500, textTransform: "none" },
      body2: { lineHeight: 1.6 },
    },
    components: {
      MuiCssBaseline: {
        styleOverrides: {
          body: { backgroundColor: surfaces.background },
          // frontend.md §7 "Links look like text": a navigational link takes its row's text colour,
          // not a link blue and never the browser's visited purple; on hover and on keyboard focus
          // it turns the theme's primary with an underline (§7, base.md "Navigation" — colour is
          // never the only signal). Focus keeps the app's focus-visible outline: this rule adds the
          // underline beside it and never declares `outline`.
          //
          // MUI's own controls keep the colour their component paints: a contained Button rendered
          // with `component={Link}` carries its own colour, and `a:visited` (0,1,1) would outrank
          // the component class (0,1,0). The exclusion belongs in the selector, not in source order.
          'a:not([class*="MuiButton-root"]):not([class*="MuiIconButton-root"])': {
            color: "inherit",
            textDecoration: "none",
            "&:visited": { color: "inherit" },
            "&:focus-visible": {
              // brand.primary is what `palette.primary.main` is set to above.
              color: brand.primary,
              textDecoration: "underline",
            },
            // The navigation rail's items own their hover (MenuLink paints a primary-tinted
            // background): a second, text-level hover beside it was noise, so only the background
            // changes there. Keyboard focus still underlines, because a rail item is reachable by
            // Tab and the underline is part of "focus is visible".
            '&:hover:not([class*="MuiListItemButton-root"])': {
              color: brand.primary,
              textDecoration: "underline",
            },
          },
        },
      },
      MuiButton: {
        defaultProps: { disableElevation: true },
        styleOverrides: { root: { borderRadius: 8, paddingInline: 16 } },
      },
      MuiCard: {
        defaultProps: { elevation: 0 },
        styleOverrides: {
          root: {
            borderRadius: 12,
            border: `1px solid ${surfaces.divider}`,
            backgroundImage: "none",
          },
        },
      },
      MuiTableCell: {
        styleOverrides: {
          head: { fontWeight: 600, backgroundColor: alpha(brand.primary, 0.04) },
        },
      },
      MuiAppBar: {
        defaultProps: { elevation: 0, color: "transparent" },
      },
      MuiTooltip: {
        defaultProps: { arrow: true },
      },
    },
  });
}
