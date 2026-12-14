import {
  IconChevronLeft,
  IconChevronRight,
  IconLogout,
  IconMenu2,
  IconMoon,
  IconSun,
} from "@tabler/icons-react";
import AppBar from "@mui/material/AppBar";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import IconButton from "@mui/material/IconButton";
import Snackbar from "@mui/material/Snackbar";
import Toolbar from "@mui/material/Toolbar";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { useSession } from "../auth/AuthProvider";
import { LOGIN_PATH } from "../auth/guards";
import { SESSION_QUERY_KEY, signOut, type Role, type SessionUser } from "../auth/session";
import { useThemeMode } from "../theme/ThemeModeProvider";

const ROLE_LABELS: Record<Role, string> = {
  CASHIER: "Cashier",
  MANAGER: "Manager",
  ADMIN: "Admin",
};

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

  return (
    <AppBar
      position="sticky"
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
          <Box sx={{ display: "flex", alignItems: "center", gap: 1.5 }}>
            <Box sx={{ display: { xs: "none", sm: "block" }, textAlign: "right" }}>
              <Typography variant="body2" sx={{ fontWeight: 500, lineHeight: 1.2 }}>
                {user.display_name || user.username}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                {user.username}
              </Typography>
            </Box>
            <Chip size="small" variant="outlined" label={ROLE_LABELS[user.role]} />
            <Button
              variant="text"
              size="small"
              startIcon={<IconLogout size={18} />}
              onClick={() => logout.mutate()}
              loading={logout.isPending}
            >
              Sign out
            </Button>
          </Box>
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
