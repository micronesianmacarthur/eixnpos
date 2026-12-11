import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useMemo, type PropsWithChildren } from "react";

import { ApiError } from "../api/client";
import { fetchSession, SESSION_QUERY_KEY, type SessionUser } from "./session";

/**
 * Who the shell thinks the caller is.
 *
 * `anonymous` is a 401 — the normal "no session" answer, not a failure. `unavailable` is anything
 * else (the network, a 5xx): the shell says so instead of pretending the user is signed out, and a
 * signed-in cashier is never bounced to a login screen by a flaky request (frontend.md §4, §8).
 */
export type SessionState =
  | { status: "loading" }
  | { status: "anonymous" }
  | { status: "authenticated"; user: SessionUser }
  | { status: "unavailable"; message: string };

const SessionContext = createContext<SessionState | null>(null);

/**
 * The context itself, exported so a test can hand the shell a session without a network round
 * trip — the seam MSW takes over once the API client lands (frontend.md §9).
 */
export { SessionContext };

function toState(pending: boolean, user: SessionUser | undefined, error: unknown): SessionState {
  if (pending) {
    return { status: "loading" };
  }
  if (error) {
    if (error instanceof ApiError && error.status === 401) {
      return { status: "anonymous" };
    }
    return { status: "unavailable", message: "The server could not be reached." };
  }
  if (user) {
    return { status: "authenticated", user };
  }
  return { status: "anonymous" };
}

export function AuthProvider({ children }: PropsWithChildren) {
  const query = useQuery({
    queryKey: SESSION_QUERY_KEY,
    queryFn: fetchSession,
    // A 401 is an answer, not a transient failure: retrying it only delays the login screen.
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: false,
  });

  const state = useMemo(
    () => toState(query.isPending, query.data, query.error),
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
