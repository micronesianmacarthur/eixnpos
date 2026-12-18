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
    // frontend.md §7 "The shell holds still": one viewport tall, clipped, so the window never
    // scrolls — the rail stays put and `main` below the header is the only scroller. `100dvh`
    // (not `100vh`) keeps the header on screen when a mobile browser's toolbar is showing.
    <Box
      sx={{ display: "flex", height: "100dvh", overflow: "hidden", bgcolor: "background.default" }}
    >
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

      {/* `minHeight: 0` is what lets this column shrink to the shell's height: without it a flex
          child refuses to go below its content and the scroll below never happens. */}
      <Box
        sx={{
          flexGrow: 1,
          minWidth: 0,
          minHeight: 0,
          display: "flex",
          flexDirection: "column",
        }}
      >
        <AppHeader
          title={title}
          collapsed={collapsed}
          onToggleCollapsed={toggleCollapsed}
          onOpenMenu={() => setDrawerOpen(true)}
          compact={!isDesktop}
        />
        {/* The routed area is the shell's only scroller (frontend.md §7): the scrollbar sits
            beside the screen, never the window, so the rail and the header above stay put. */}
        <Box
          component="main"
          sx={{ flexGrow: 1, minWidth: 0, minHeight: 0, overflowY: "auto", p: { xs: 2, md: 3 } }}
        >
          <Outlet />
        </Box>
      </Box>
    </Box>
  );
}
