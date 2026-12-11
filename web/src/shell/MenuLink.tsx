import ListItem from "@mui/material/ListItem";
import ListItemButton from "@mui/material/ListItemButton";
import ListItemIcon from "@mui/material/ListItemIcon";
import ListItemText from "@mui/material/ListItemText";
import Tooltip from "@mui/material/Tooltip";
import { alpha } from "@mui/material/styles";
import { Link, useMatch } from "react-router";
import type { TablerIcon } from "@tabler/icons-react";

/**
 * One flat menu entry.
 *
 * `react-mui-sidebar`'s own `MenuItem` hides its label when the rail is collapsed and exposes no
 * accessible name or `aria-current`, which base.md "Navigation" forbids: "an icon-only navigation
 * that a screen reader reads as 'button, button, button' is not navigation". The entry is built
 * from the same MUI list primitives instead: the label is the anchor's accessible name in both
 * states, the rail adds a tooltip, and the current area is marked with `aria-current="page"`.
 */
export function MenuLink({
  to,
  label,
  icon: Icon,
  collapsed,
}: {
  to: string;
  label: string;
  icon: TablerIcon;
  collapsed: boolean;
}) {
  const active = useMatch({ path: to, end: false }) !== null;

  const button = (
    <ListItemButton
      component={Link}
      to={to}
      selected={active}
      aria-current={active ? "page" : undefined}
      aria-label={label}
      sx={{
        whiteSpace: "nowrap",
        mb: "2px",
        py: 1.25,
        px: 1.5,
        borderRadius: 2,
        justifyContent: collapsed ? "center" : "flex-start",
        "&.Mui-selected": {
          bgcolor: "primary.main",
          color: "primary.contrastText",
          "&:hover": { bgcolor: "primary.main" },
          ".MuiListItemIcon-root": { color: "primary.contrastText" },
        },
        "&:hover": { bgcolor: (theme) => alpha(theme.palette.primary.main, 0.1) },
      }}
    >
      <ListItemIcon sx={{ minWidth: 0, mr: collapsed ? 0 : 1.5, color: "inherit" }}>
        <Icon size={20} aria-hidden />
      </ListItemIcon>
      {collapsed ? null : <ListItemText primary={label} slotProps={{ primary: { sx: { fontSize: 14 } } }} />}
    </ListItemButton>
  );

  return (
    <ListItem disablePadding sx={{ display: "block" }}>
      {collapsed ? (
        <Tooltip title={label} placement="right">
          {button}
        </Tooltip>
      ) : (
        button
      )}
    </ListItem>
  );
}
