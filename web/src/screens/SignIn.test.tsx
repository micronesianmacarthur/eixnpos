import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { DEFAULT_SHOP, apiRefusal, apiUrl, server } from "../test/msw";
import { manager, renderApp, renderLiveApp } from "../test/render";
import type { SessionUser } from "../auth/session";

/**
 * `/login` (users §3.1, frontend.md §2-§3, §9).
 *
 * The tests go through the real client and MSW: the sign-in form, the §4 error rows, the
 * `returnTo` hand-off and the shell's session query are exercised together, because the thing
 * that breaks is the seam between them — a 401 the form treats as a redirect, a `returnTo` the
 * guard ignores, a flag that is read from the wrong field.
 */

/** An anonymous caller: `/auth/me` answers the middleware's 401 (users.md §3). */
function signedOut() {
  server.use(
    http.get(apiUrl("/auth/me"), () =>
      apiRefusal(401, "not_authenticated", "Authentication credentials were not provided."),
    ),
  );
}

function loginAnswers(user: SessionUser, mustChangePassword = false) {
  server.use(
    http.post(apiUrl("/auth/login"), () =>
      HttpResponse.json({
        user,
        must_change_password: mustChangePassword,
        landing: "/dashboard",
      }),
    ),
  );
}

async function signInWith(username: string, secret: string) {
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText("Username"), username);
  await user.type(screen.getByLabelText("Secret"), secret);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  return user;
}

describe("the sign-in card", () => {
  it("lands on the address the guard interrupted, not the dashboard", async () => {
    signedOut();
    loginAnswers(manager());

    renderLiveApp({ route: "/login?returnTo=%2Finventory" });
    await signInWith("mary.manager", "hunter2!");

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/inventory"),
    );
    expect(screen.getByRole("heading", { level: 1, name: "Inventory" })).toBeInTheDocument();
  });

  it("lands on the dashboard when no returnTo was carried", async () => {
    signedOut();
    loginAnswers(manager());

    renderLiveApp({ route: "/login" });
    await signInWith("mary.manager", "hunter2!");

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/dashboard"),
    );
    expect(screen.getByRole("heading", { level: 1, name: "Dashboard" })).toBeInTheDocument();
  });

  it("shows the wait a locked account is given, in the server's own words", async () => {
    signedOut();
    server.use(
      http.post(apiUrl("/auth/login"), () =>
        apiRefusal(429, "locked", "This account is locked. Try again in 7 minutes."),
      ),
    );

    renderLiveApp({ route: "/login" });
    await signInWith("mary.manager", "hunter2!");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("This account is locked. Try again in 7 minutes.");
    // The lockout is not a session: the caller stays on the sign-in screen with their username.
    expect(screen.getByTestId("location")).toHaveTextContent("/login");
    expect(screen.getByLabelText("Username")).toHaveValue("mary.manager");
  });

  it("gives one generic refusal for a wrong secret and for an archived account alike", async () => {
    signedOut();
    // An archived account is refused by `user_can_authenticate` as an invalid credential
    // (users.md §3, PRD §3.1): the API deliberately cannot tell the screen which cause it was.
    server.use(
      http.post(apiUrl("/auth/login"), () =>
        apiRefusal(401, "invalid_credentials", "Username or secret is incorrect."),
      ),
    );

    renderLiveApp({ route: "/login" });
    await signInWith("archived.person", "hunter2!");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Username or secret is incorrect.");
    expect(document.body.textContent).not.toMatch(/archiv/i);
  });

  it("sends a flagged account to the change screen first, keeping the returnTo", async () => {
    signedOut();
    loginAnswers(manager({ must_change_password: true }), true);

    renderLiveApp({ route: "/login?returnTo=%2Fclose" });
    await signInWith("mary.manager", "hunter2!");

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent(
        "/change-password?returnTo=%2Fclose",
      ),
    );
    expect(screen.getByRole("heading", { level: 1, name: "Change password" })).toBeInTheDocument();
  });

  it("says the session ended when the guard sent the caller here", () => {
    renderApp({
      route: "/login?returnTo=%2Fdashboard",
      session: { status: "anonymous", expired: true },
    });

    expect(screen.getByRole("status")).toHaveTextContent("Your session has ended. Sign in again.");
  });

  it("keeps username and secret exactly as typed — the two inputs the uppercase rule exempts", async () => {
    signedOut();
    server.use(http.post(apiUrl("/auth/login"), () => apiRefusal(401, "invalid_credentials", "")));

    renderLiveApp({ route: "/login" });
    await signInWith("Mary.Manager", "hunter2!");

    expect(await screen.findByRole("alert")).toHaveTextContent("Username or secret is incorrect.");
    expect(screen.getByLabelText("Username")).toHaveValue("Mary.Manager");
  });
});

describe("the business identity on the sign-in card", () => {
  it("renders the name and logo the API answers, and never the project name", async () => {
    signedOut();
    server.use(
      http.get(apiUrl("/shop"), () =>
        HttpResponse.json({
          ...DEFAULT_SHOP,
          business_name: "Kai's Corner Store",
          logo_url: "/media/logos/logo.png",
        }),
      ),
    );

    renderLiveApp({ route: "/login" });

    expect(await screen.findByTestId("business-name")).toHaveTextContent("Kai's Corner Store");
    expect(screen.getByTestId("business-logo")).toHaveAttribute("src", "/media/logos/logo.png");
    expect(document.body.textContent).not.toMatch(/eixn/i);
  });

  it("still offers the way in when the identity read is refused", async () => {
    signedOut();
    server.use(
      http.get(apiUrl("/shop"), () => apiRefusal(503, "server_error", "The settings are unavailable.")),
    );

    renderLiveApp({ route: "/login" });

    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
    expect(screen.queryByTestId("business-name")).not.toBeInTheDocument();
  });
});
