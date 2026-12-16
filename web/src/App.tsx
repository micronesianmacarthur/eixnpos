import { Route, Routes, useLocation } from "react-router";
import type { ReactNode } from "react";

import { RequireRole, RequireSession } from "./auth/guards";
import {
  FRAME_ROUTES,
  ROUTE_TABLE,
  STAFF_ROLES,
  ScreenErrorBoundary,
  type RouteEntry,
} from "./navigation";
import { AppShell } from "./shell/AppShell";

const PUBLIC_ROUTES = ROUTE_TABLE.filter((route) => route.guard === "public");
const BARE_ROUTES = ROUTE_TABLE.filter((route) => route.guard === "none");

function framed(entry: RouteEntry): ReactNode {
  if (entry.guard === "staff") {
    return <RequireRole roles={STAFF_ROLES}>{entry.element}</RequireRole>;
  }
  return entry.element;
}

/**
 * The route table of frontend.md §2, declared once in `navigation.tsx` and mounted here:
 * the signed-out routes outside the frame, every screen inside it behind `RequireSession`, and the
 * 403 / not-found routes with no guard.
 *
 * Every framed screen renders through the one `ScreenErrorBoundary` (§7 "A crash is contained"),
 * keyed on the location so a crash on one screen is cleared by navigating to the next. The boundary
 * sits inside `AppShell`, so a failed screen keeps the rail and the header.
 */
export function App() {
  const location = useLocation();

  return (
    <Routes>
      {/* The signed-out routes sit outside the frame. The sign-in screen sends an already-signed-in
          visitor on itself: only it knows whether a sign-in just completed, and a fresh sign-in's
          `returnTo` has to beat the dashboard (frontend.md §3). */}
      {PUBLIC_ROUTES.map((route) => (
        <Route key={route.path} path={route.path} element={route.element} />
      ))}

      <Route
        element={
          <RequireSession>
            <AppShell />
          </RequireSession>
        }
      >
        {FRAME_ROUTES.map((route) => (
          <Route
            key={route.path}
            path={route.path}
            element={
              <ScreenErrorBoundary key={location.pathname}>{framed(route)}</ScreenErrorBoundary>
            }
          />
        ))}
      </Route>

      {BARE_ROUTES.map((route) => (
        <Route key={route.path} path={route.path} element={route.element} />
      ))}
    </Routes>
  );
}
