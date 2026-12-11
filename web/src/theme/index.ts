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
        styleOverrides: { body: { backgroundColor: surfaces.background } },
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
