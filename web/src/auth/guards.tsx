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

/**
 * `/change-password?returnTo=<path>` — where a forced change interrupted the caller, so a
 * successful change resumes there instead of dropping them on the dashboard (§3, users §3.6).
 */
export function changePasswordPathFor(pathname: string, search = ""): string {
  const returnTo = encodeURIComponent(`${pathname}${search}`);
  return `${CHANGE_PASSWORD_PATH}?returnTo=${returnTo}`;
}

/**
 * The `returnTo` a screen may navigate to: one of this app's paths, never another origin and
 * never another auth screen (a sign-in that returns to `/login` would loop). Anything else is
 * discarded and the caller lands on the dashboard.
 */
export function safeReturnTo(raw: string | null): string | null {
  if (!raw || !raw.startsWith("/") || raw.startsWith("//")) {
    return null;
  }
  const [path] = raw.split("?");
  if (path === LOGIN_PATH || path === CHANGE_PASSWORD_PATH) {
    return null;
  }
  return raw;
}

/**
 * The `returnTo` a route carried, already vetted. Read off `useLocation().search` rather than
 * `useSearchParams`: the latter drags react-router's URL-search-params compatibility chunk into the
 * bundle, and that chunk names an external URL the build guard forbids (frontend.md §1, §8).
 */
export function returnToFromSearch(search: string): string | null {
  return safeReturnTo(new URLSearchParams(search).get("returnTo"));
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
  // A forced change outranks every other route (frontend.md §3, users.md §3.6). The interrupted
  // address rides along, so completing the change lands the caller back where they were going.
  if (session.user.must_change_password && location.pathname !== CHANGE_PASSWORD_PATH) {
    return (
      <Navigate to={changePasswordPathFor(location.pathname, location.search)} replace />
    );
  }
  return <>{children}</>;
}

/** Everything inside the app frame: signed in, and past any forced password change. */
export function RequireSession({ children }: PropsWithChildren) {
  return <SignedInOnly>{children}</SignedInOnly>;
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
