import {
  IconChevronDown,
  IconChevronLeft,
  IconChevronRight,
  IconMenu2,
  IconMoon,
  IconSun,
} from "@tabler/icons-react";
import AppBar from "@mui/material/AppBar";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Divider from "@mui/material/Divider";
import IconButton from "@mui/material/IconButton";
import Menu from "@mui/material/Menu";
import MenuItem from "@mui/material/MenuItem";
import Snackbar from "@mui/material/Snackbar";
import Toolbar from "@mui/material/Toolbar";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link as RouterLink, useNavigate } from "react-router";

import { useSession } from "../auth/AuthProvider";
import { LOGIN_PATH } from "../auth/guards";
import { SESSION_QUERY_KEY, signOut, type Role, type SessionUser } from "../auth/session";
import { useThemeMode } from "../theme/ThemeModeProvider";

const ROLE_LABELS: Record<Role, string> = {
  CASHIER: "Cashier",
  MANAGER: "Manager",
  ADMIN: "Admin",
};

const MENU_ID = "user-menu";
const MENU_TRIGGER_ID = "user-menu-trigger";

export function AppHeader({
  title,
  collapsed,
  onToggleCollapsed,
  onOpenMenu,
  compact,
}: {
  title: string;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onOpenMenu: () => void;
  compact: boolean;
}) {
  const { mode, toggle } = useThemeMode();
  const session = useSession();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [signOutError, setSignOutError] = useState<string | null>(null);
  const [menuAnchor, setMenuAnchor] = useState<HTMLElement | null>(null);

  const logout = useMutation({
    mutationFn: signOut,
    onSuccess: () => {
      // The session is gone server-side. Every other cached resource belonged to it, so drop the
      // lot — but the session entry is *set* to anonymous rather than removed: an observer that
      // loses its entry keeps the last identity until a refetch lands, and the sign-in screen
      // would then bounce through `/dashboard` before the guard caught it (frontend.md §3).
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== SESSION_QUERY_KEY[0] });
      queryClient.setQueryData<SessionUser | null>(SESSION_QUERY_KEY, null);
      void navigate(LOGIN_PATH, { replace: true });
    },
    onError: () => setSignOutError("Could not sign out. Try again."),
  });

  const user = session.status === "authenticated" ? session.user : null;
  const nextMode = mode === "dark" ? "light" : "dark";
  const menuOpen = menuAnchor !== null;
  // Users and App Settings are Manager/Admin only (base.md "Visibility by role").
  const showSettings = user?.role === "MANAGER" || user?.role === "ADMIN";

  const closeMenu = () => setMenuAnchor(null);

  const handleSignOut = () => {
    closeMenu();
    logout.mutate();
  };

  return (
    <AppBar
      // Positioned by the shell's layout, not by `sticky`: the header is a flex row above the
      // only scroller (`main`), so nothing ever moves under it (frontend.md §7).
      position="static"
      color="inherit"
      sx={{ borderBottom: 1, borderColor: "divider", bgcolor: "background.paper" }}
    >
      <Toolbar sx={{ gap: 1.5 }}>
        <Tooltip title={compact ? "Open menu" : collapsed ? "Expand menu" : "Collapse menu"}>
          <IconButton
            aria-label={compact ? "Open menu" : collapsed ? "Expand menu" : "Collapse menu"}
            onClick={compact ? onOpenMenu : onToggleCollapsed}
            edge="start"
          >
            {compact ? (
              <IconMenu2 size={22} />
            ) : collapsed ? (
              <IconChevronRight size={22} />
            ) : (
              <IconChevronLeft size={22} />
            )}
          </IconButton>
        </Tooltip>

        {/* A label, not a heading: the routed screen owns the page's single h1. */}
        <Typography variant="subtitle1" component="div" noWrap sx={{ flexGrow: 1, fontWeight: 600 }}>
          {title}
        </Typography>

        <Tooltip title={`Switch to ${nextMode} theme`}>
          <IconButton
            aria-label={`Switch to ${nextMode} theme`}
            onClick={toggle}
            data-testid="theme-toggle"
          >
            {mode === "dark" ? <IconSun size={20} /> : <IconMoon size={20} />}
          </IconButton>
        </Tooltip>

        {user ? (
          <>
            {/* The display name is the only door to the account screens and to sign-out
                (users spec §6). The theme toggle deliberately stays outside the menu. */}
            <Button
              id={MENU_TRIGGER_ID}
              variant="text"
              color="inherit"
              onClick={(event) => setMenuAnchor(event.currentTarget)}
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-controls={menuOpen ? MENU_ID : undefined}
              endIcon={<IconChevronDown size={18} />}
            >
              {user.display_name || user.username}
            </Button>

            <Menu
              id={MENU_ID}
              anchorEl={menuAnchor}
              open={menuOpen}
              onClose={closeMenu}
              variant="menu"
              anchorOrigin={{ vertical: "bottom", horizontal: "right" }}
              transformOrigin={{ vertical: "top", horizontal: "right" }}
              slotProps={{ list: { "aria-labelledby": MENU_TRIGGER_ID } }}
            >
              {/* The identity block is a read-only label, not a command. */}
              <Box
                component="li"
                role="presentation"
                sx={{ px: 2, py: 1, minWidth: 200, listStyle: "none" }}
              >
                <Typography variant="body2" sx={{ fontWeight: 500, lineHeight: 1.3 }}>
                  {user.display_name || user.username}
                </Typography>
                <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                  {user.username}
                </Typography>
                <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                  {ROLE_LABELS[user.role]}
                </Typography>
              </Box>

              {/* Every role: a cashier changes their own password and PIN here too (users §5.3). */}
              <Divider />
              <MenuItem component={RouterLink} to="/account" onClick={closeMenu}>
                My account
              </MenuItem>

              {showSettings ? (
                <>
                  <Divider />
                  <MenuItem component={RouterLink} to="/settings" onClick={closeMenu}>
                    App Settings
                  </MenuItem>
                </>
              ) : null}

              <Divider />
              <MenuItem onClick={handleSignOut} disabled={logout.isPending}>
                Sign out
              </MenuItem>
            </Menu>
          </>
        ) : null}
      </Toolbar>

      <Snackbar
        open={signOutError !== null}
        autoHideDuration={6000}
        onClose={() => setSignOutError(null)}
        message={signOutError}
      />
    </AppBar>
  );
}
