import Box from "@mui/material/Box";
import Typography from "@mui/material/Typography";
import { Link as RouterLink } from "react-router";

import { DASHBOARD_PATH } from "../auth/guards";
import type { ThemeMode } from "../theme";
import { brand, sidebarColors } from "../theme/palette";

/** The product's wordmark, in one place: the rail's header and its tests read this. */
export const PRODUCT_NAME = "eixnPOS";

/**
 * The rail's header: the product wordmark above the menu (base.md "Navigation").
 *
 * It is app chrome, not a document — the identity rule that keeps the project name off receipts,
 * invoices, close reports and the sign-in card does not reach inside a signed-in shell, where the
 * shop's own name is already in the header beside the user. The two-tone lockup uses the theme's
 * brand hue for `POS` and the sidebar's own text colour for the rest, so it reads the same in the
 * light and dark surfaces. Collapsed to the icon rail it becomes a monogram tile; the accessible
 * name never shortens.
 */
export function BrandMark({ collapsed, mode }: { collapsed: boolean; mode: ThemeMode }) {
  const colors = sidebarColors(mode);

  return (
    <Box
      component={RouterLink}
      to={DASHBOARD_PATH}
      aria-label={`${PRODUCT_NAME} — Dashboard`}
      sx={{
        display: "flex",
        alignItems: "center",
        justifyContent: collapsed ? "center" : "flex-start",
        px: collapsed ? 0 : 2.75,
        py: 2.75,
        textDecoration: "none",
        "&:focus-visible": { outline: `2px solid ${brand.primary}`, outlineOffset: 2 },
      }}
    >
      {collapsed ? (
        <Box
          aria-hidden
          sx={{
            width: 36,
            height: 36,
            display: "grid",
            placeItems: "center",
            borderRadius: "10px",
            bgcolor: brand.primary,
            color: "#ffffff",
            fontWeight: 700,
            fontSize: 18,
            lineHeight: 1,
            fontFamily: "inherit",
          }}
        >
          e
        </Box>
      ) : (
        <Typography
          component="span"
          sx={{
            color: colors.textColor,
            fontWeight: 600,
            fontSize: 22,
            lineHeight: 1.2,
            letterSpacing: "-0.02em",
            whiteSpace: "nowrap",
            "& .brand-accent": { color: brand.primary, fontWeight: 700 },
          }}
        >
          eixn<span className="brand-accent">POS</span>
        </Typography>
      )}
    </Box>
  );
}
