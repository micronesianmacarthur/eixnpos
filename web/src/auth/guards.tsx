import { Navigate, useLocation } from "react-router";
import type { PropsWithChildren } from "react";

import { FullPageNotice } from "../screens/Notice";
import { Forbidden } from "../screens/Forbidden";
import { useSession } from "./AuthProvider";
import type { Role } from "./session";

export const LOGIN_PATH = "/login";
export const CHANGE_PASSWORD_PATH = "/change-password";
export const DASHBOARD_PATH = "/dashboard";

/** `/login?returnTo=<path>` — where the caller was headed, so the login screen can say so (§3). */
export function loginPathFor(pathname: string, search = ""): string {
  const returnTo = encodeURIComponent(`${pathname}${search}`);
  return `${LOGIN_PATH}?returnTo=${returnTo}`;
}

function SignedInOnly({ children }: PropsWithChildren) {
  const location = useLocation();
  const session = useSession();

  if (session.status === "loading") {
    return <FullPageNotice title="Signing you in…" message="Checking your session." />;
  }
  if (session.status === "unavailable") {
    return (
      <FullPageNotice
        title="Can't reach the server"
        message={`${session.message} The till is on the shop's own network — check the connection and retry.`}
      />
    );
  }
  if (session.status === "anonymous") {
    return <Navigate to={loginPathFor(location.pathname, location.search)} replace />;
  }
  // A forced change outranks every other route (frontend.md §3, users.md §3.6).
  if (session.user.must_change_password && location.pathname !== CHANGE_PASSWORD_PATH) {
    return <Navigate to={CHANGE_PASSWORD_PATH} replace />;
  }
  return <>{children}</>;
}

/** Everything inside the app frame: signed in, and past any forced password change. */
export function RequireSession({ children }: PropsWithChildren) {
  return <SignedInOnly>{children}</SignedInOnly>;
}

/**
 * A signed-out visitor on `/login` is sent on to the dashboard, or to the password screen when the
 * account still carries the forced-change flag (frontend.md §3).
 */
export function PublicOnly({ children }: PropsWithChildren) {
  const session = useSession();

  if (session.status === "authenticated") {
    return <Navigate to={session.user.must_change_password ? CHANGE_PASSWORD_PATH : DASHBOARD_PATH} replace />;
  }
  return <>{children}</>;
}

/**
 * The role gate: hides the menu item *and* renders the 403 page on a direct URL, never a silent
 * redirect (frontend.md §2, §3). It is an affordance — the server is the control.
 */
export function RequireRole({ roles, children }: PropsWithChildren<{ roles: readonly Role[] }>) {
  const session = useSession();

  // Only an authenticated caller gets past the frame's own `RequireSession`; anything else here is
  // a mounting mistake, and rendering neither the screen nor a 403 is the safe answer.
  if (session.status !== "authenticated") {
    return null;
  }
  if (!roles.includes(session.user.role)) {
    return <Forbidden />;
  }
  return <>{children}</>;
}
