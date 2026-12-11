import { useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useMemo, useRef, type PropsWithChildren } from "react";

import { ApiError } from "../api/client";
import { presentApiError } from "../api/errors";
import { expireSession, onSessionExpired, useResourceQuery } from "../api/query";
import { fetchSession, type SessionUser } from "./session";

/**
 * Who the shell thinks the caller is.
 *
 * `anonymous` is a 401 — the normal "no session" answer, not a failure — and it carries `expired`
 * when the caller *was* signed in and the session ended underneath them (frontend.md §3, F7), so
 * the sign-in screen can say so. `unavailable` is anything else (the network, a 5xx): the shell
 * says so instead of pretending the user is signed out, and a signed-in cashier is never bounced to
 * a login screen by a flaky request (frontend.md §4, §8).
 */
export type SessionState =
  | { status: "loading" }
  | { status: "anonymous"; expired?: boolean }
  | { status: "authenticated"; user: SessionUser }
  | { status: "unavailable"; message: string };

const SessionContext = createContext<SessionState | null>(null);

/**
 * The context itself, exported so a test can hand the shell a session without a network round
 * trip. A test that needs the whole path — query, 401, expiry, redirect — renders `AuthProvider`
 * instead, with MSW at the network boundary (frontend.md §9).
 */
export { SessionContext };

function toState(
  pending: boolean,
  user: SessionUser | undefined,
  error: unknown,
  hadSession: boolean,
): SessionState {
  if (pending) {
    return { status: "loading" };
  }
  if (error) {
    if (error instanceof ApiError && error.status === 401) {
      return { status: "anonymous", expired: hadSession };
    }
    return { status: "unavailable", message: presentApiError(error).message };
  }
  if (user) {
    return { status: "authenticated", user };
  }
  return { status: "anonymous" };
}

export function AuthProvider({ children }: PropsWithChildren) {
  const queryClient = useQueryClient();
  // The session query's policy — no retry on 401, `staleTime: 0` — comes from `api/query.ts`, so
  // there is one freshness rule for the session rather than one here and one there (§6).
  const query = useResourceQuery("session", fetchSession);

  // A 401 on the session query is indistinguishable between "never signed in" and "signed out";
  // remembering that a user was here is what lets the second one say the session ended.
  const hadSession = useRef(false);

  useEffect(() => {
    if (query.data) {
      hadSession.current = true;
    }
  }, [query.data]);

  // Any other 401 ends the session once (§4): the cache is dropped and the session is re-read,
  // which flips this provider to `anonymous` and lets the guard redirect with `returnTo`.
  useEffect(
    () => onSessionExpired(() => queueMicrotask(() => expireSession(queryClient))),
    [queryClient],
  );

  const state = useMemo(
    () => toState(query.isPending, query.data, query.error, hadSession.current),
    [query.isPending, query.data, query.error],
  );

  return <SessionContext.Provider value={state}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionState {
  const state = useContext(SessionContext);
  if (!state) {
    throw new Error("useSession must be used inside AuthProvider");
  }
  return state;
}
