/**
 * The MaterialPro React palette, extracted into the app's own theme layer (ADR 0011 §2).
 *
 * These are the template's tokens — the brand hues, the muted greys and the light/dark surface
 * pairs — not its demo screens. A re-skin is a change to this file.
 */
export const brand = {
  primary: "#5d87ff",
  secondary: "#49beff",
  success: "#13deb9",
  warning: "#ffae1f",
  error: "#fa896b",
  info: "#539bff",
} as const;

export const lightSurfaces = {
  background: "#f4f7fb",
  paper: "#ffffff",
  textPrimary: "#2a3547",
  textSecondary: "#5a6a85",
  divider: "#e5eaef",
} as const;

export const darkSurfaces = {
  background: "#111c2d",
  paper: "#1c2a3a",
  textPrimary: "#eaeff5",
  textSecondary: "#a9b7c6",
  divider: "rgba(255, 255, 255, 0.09)",
} as const;

/** The sidebar's own colours: it does not read the MUI theme (react-mui-sidebar bundles its own). */
export function sidebarColors(mode: "light" | "dark") {
  return {
    textColor: mode === "dark" ? "rgba(234, 239, 245, 0.88)" : lightSurfaces.textPrimary,
    themeColor: brand.primary,
    themeSecondaryColor: brand.secondary,
  };
}
