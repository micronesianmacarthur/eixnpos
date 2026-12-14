import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, type RenderResult } from "@testing-library/react";
import type { ReactElement, ReactNode } from "react";
import { MemoryRouter, useLocation } from "react-router";

import { App } from "../App";
import { createQueryClient } from "../api/query";
import { AuthProvider, SessionContext, type SessionState } from "../auth/AuthProvider";
import type { SessionUser } from "../auth/session";
import { ThemeModeProvider } from "../theme/ThemeModeProvider";

export function manager(overrides: Partial<SessionUser> = {}): SessionUser {
  return {
    id: 2,
    username: "mary.manager",
    display_name: "Mary Manager",
    role: "MANAGER",
    must_change_password: false,
    ...overrides,
  };
}

export function cashier(overrides: Partial<SessionUser> = {}): SessionUser {
  return {
    id: 3,
    username: "carl.cashier",
    display_name: "Carl Cashier",
    role: "CASHIER",
    must_change_password: false,
    ...overrides,
  };
}

export function signedIn(user: SessionUser): SessionState {
  return { status: "authenticated", user };
}

/** Prints the current location, so a test can assert a guard's redirect. */
export function LocationProbe(): ReactElement {
  const location = useLocation();
  return <p data-testid="location">{`${location.pathname}${location.search}`}</p>;
}

/**
 * Renders the real app tree at `route` with a fixed session. The session is the one seam the shell
 * card stubs; the API-client card replaces it with MSW at the network boundary (frontend.md §9).
 */
export function renderApp({
  route = "/dashboard",
  initialEntries,
  session = signedIn(manager()),
  withProbe = false,
}: {
  route?: string;
  /**
   * The history the router starts with, when a test needs one to move through. The router opens the
   * last entry, so `["/sale", "/receipt/000123"]` shows the receipt with the till one step back —
   * exactly what completing a sale leaves behind. Only the first entry carries the router's
   * `"default"` key, which is what §8.3's first-page rule tests against.
   */
  initialEntries?: string[];
  session?: SessionState;
  withProbe?: boolean;
} = {}): RenderResult {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });

  return render(
    <ThemeModeProvider>
      <QueryClientProvider client={queryClient}>
        <SessionContext.Provider value={session}>
          <MemoryRouter initialEntries={initialEntries ?? [route]}>
            {withProbe ? <LocationProbe /> : null}
            <App />
          </MemoryRouter>
        </SessionContext.Provider>
      </QueryClientProvider>
    </ThemeModeProvider>,
  );
}

/**
 * Renders the real app tree over the real client: `AuthProvider`, the app's own QueryClient and
 * the router, with MSW answering the network. This is the shape a test takes when the thing under
 * test is the client seam itself — a 401, an expiry, a refetch (frontend.md §9).
 */
export function renderLiveApp({
  route = "/dashboard",
  children,
}: {
  route?: string;
  children?: ReactNode;
} = {}): RenderResult & { queryClient: QueryClient } {
  const queryClient = createQueryClient();

  const result = render(
    <ThemeModeProvider>
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={[route]}>
            <LocationProbe />
            <App />
            {children}
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>
    </ThemeModeProvider>,
  );

  return { ...result, queryClient };
}
