import Box from "@mui/material/Box";
import Drawer from "@mui/material/Drawer";
import { useTheme } from "@mui/material/styles";
import useMediaQuery from "@mui/material/useMediaQuery";
import { useState } from "react";
import { Outlet, useLocation } from "react-router";

import { screenTitleFor } from "../navigation";
import { useThemeMode } from "../theme/ThemeModeProvider";
import { AppHeader } from "./AppHeader";
import { SidebarNav, SIDEBAR_WIDTH } from "./SidebarNav";
import { useSidebarCollapsed } from "./useSidebarCollapsed";

/**
 * The app frame every signed-in screen sits in: the left rail, the header, and the routed screen.
 * Expanded by default on a desktop; on a narrow client the rail opens as an overlay drawer
 * (base.md "Navigation").
 */
export function AppShell() {
  const theme = useTheme();
  const isDesktop = useMediaQuery(theme.breakpoints.up("md"));
  const [collapsed, toggleCollapsed] = useSidebarCollapsed();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const { mode } = useThemeMode();
  const location = useLocation();
  const title = screenTitleFor(location.pathname) ?? "Point of Sale";

  return (
    <Box sx={{ display: "flex", minHeight: "100vh", bgcolor: "background.default" }}>
      {isDesktop ? (
        // Collapsed to the icon rail on desktop, labels becoming tooltips plus accessible names.
        <SidebarNav collapsed={collapsed} mode={mode} />
      ) : (
        <Drawer open={drawerOpen} onClose={() => setDrawerOpen(false)}>
          <Box sx={{ width: SIDEBAR_WIDTH, height: "100%", bgcolor: "background.paper" }}>
            <SidebarNav collapsed={false} mode={mode} />
          </Box>
        </Drawer>
      )}

      <Box sx={{ flexGrow: 1, minWidth: 0, display: "flex", flexDirection: "column" }}>
        <AppHeader
          title={title}
          collapsed={collapsed}
          onToggleCollapsed={toggleCollapsed}
          onOpenMenu={() => setDrawerOpen(true)}
          compact={!isDesktop}
        />
        <Box component="main" sx={{ flexGrow: 1, p: { xs: 2, md: 3 }, minWidth: 0 }}>
          <Outlet />
        </Box>
      </Box>
    </Box>
  );
}
