import Box from "@mui/material/Box";
import List from "@mui/material/List";
import { Sidebar } from "react-mui-sidebar";

import { useSession } from "../auth/AuthProvider";
import { MENU_ENTRIES } from "../navigation";
import { sidebarColors } from "../theme/palette";
import type { ThemeMode } from "../theme";
import { BrandMark } from "./BrandMark";
import { MenuLink } from "./MenuLink";

export const SIDEBAR_WIDTH = "264px";
export const SIDEBAR_RAIL_WIDTH = "76px";

/**
 * The app's left rail: `react-mui-sidebar`'s `Sidebar` for the shell and its density, with the flat
 * menu from base.md "Navigation" — one item per area, no sub-menus, filtered by role.
 */
export function SidebarNav({ collapsed, mode }: { collapsed: boolean; mode: ThemeMode }) {
  const session = useSession();
  const role = session.status === "authenticated" ? session.user.role : null;
  const colors = sidebarColors(mode);
  const entries = MENU_ENTRIES.filter((entry) => role !== null && entry.roles.includes(role));

  return (
    <Sidebar
      width={SIDEBAR_WIDTH}
      collapsewidth={SIDEBAR_RAIL_WIDTH}
      isCollapse={collapsed}
      mode={mode}
      // The library's profile card carries a remote avatar; nothing may load from another origin.
      showProfile={false}
      {...colors}
    >
      <BrandMark collapsed={collapsed} mode={mode} />
      {/* The library's `Menu` always renders a subheading row (default "menu"), and with an empty
          label it still leaves the row and prints "…" in the collapsed rail. Every entry is a plain
          MUI `ListItem` (MenuLink), so the list is rendered here directly and the row is gone. The
          padding matches what `Menu` applied. */}
      <Box sx={{ px: collapsed ? 2 : 3, pt: 2 }}>
        <List component="nav" aria-label="Main navigation" disablePadding>
          {entries.map((entry) => (
            <MenuLink
              key={entry.path}
              to={entry.path}
              label={entry.label}
              icon={entry.icon}
              collapsed={collapsed}
            />
          ))}
        </List>
      </Box>
    </Sidebar>
  );
}
