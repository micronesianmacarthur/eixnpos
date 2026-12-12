import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, manager, renderApp, renderLiveApp, signedIn } from "../test/render";
import type { SessionUser } from "../auth/session";

/**
 * `/change-password` (users §3.6, frontend.md §2-§3, §9).
 *
 * Two modes over one form: the forced change a flagged account cannot leave, and the self-service
 * change. The tests cover the guard that enforces the first, the banner that explains it, the
 * server's field errors landing on their inputs, and the resume-after-change hand-off.
 */

function sessionIs(user: SessionUser) {
  server.use(http.get(apiUrl("/auth/me"), () => HttpResponse.json(user)));
}

async function fillAndSubmit({
  current = "old-password",
  next = "new-password-1",
  confirm = "new-password-1",
}: { current?: string; next?: string; confirm?: string } = {}) {
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText(/^Current password/), current);
  await user.type(screen.getByLabelText(/^New password/), next);
  await user.type(screen.getByLabelText(/^Confirm new password/), confirm);
  await user.click(screen.getByRole("button", { name: "Change password" }));
}

describe("the forced password change", () => {
  it("forces the screen for every other route and carries the interrupted address", () => {
    renderApp({
      route: "/inventory?tab=stock",
      session: signedIn(cashier({ must_change_password: true })),
      withProbe: true,
    });

    expect(screen.getByTestId("location")).toHaveTextContent(
      "/change-password?returnTo=%2Finventory%3Ftab%3Dstock",
    );
    expect(screen.getByRole("heading", { level: 1, name: "Change password" })).toBeInTheDocument();
    expect(screen.getByTestId("forced-change-banner")).toHaveTextContent(
      "You cannot use any other screen until your password is changed.",
    );
  });

  it("keeps working from the dashboard too, never letting the flag through", () => {
    renderApp({
      route: "/dashboard",
      session: signedIn(manager({ must_change_password: true })),
      withProbe: true,
    });

    expect(screen.getByTestId("location")).toHaveTextContent(
      "/change-password?returnTo=%2Fdashboard",
    );
  });

  it("resumes the interrupted route after the change, and clears the flag", async () => {
    sessionIs(manager({ must_change_password: true }));
    server.use(http.post(apiUrl("/auth/password"), () => HttpResponse.json(manager())));

    renderLiveApp({ route: "/change-password?returnTo=%2Finventory" });
    await fillAndSubmit();

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/inventory"));
    expect(screen.getByRole("heading", { level: 1, name: "Inventory" })).toBeInTheDocument();
  });
});

describe("the self-service change", () => {
  it("has no forced banner and lands on the dashboard when nothing interrupted it", async () => {
    sessionIs(manager());
    server.use(http.post(apiUrl("/auth/password"), () => HttpResponse.json(manager())));

    renderLiveApp({ route: "/change-password" });
    expect(screen.queryByTestId("forced-change-banner")).not.toBeInTheDocument();

    await fillAndSubmit();

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/dashboard"),
    );
  });

  it("binds the server's field errors to their inputs and keeps what was typed", async () => {
    sessionIs(manager());
    server.use(
      http.post(apiUrl("/auth/password"), () =>
        apiRefusal(400, "validation_error", "The request is invalid.", {
          current: "The current password is incorrect.",
        }),
      ),
    );

    renderLiveApp({ route: "/change-password" });
    await fillAndSubmit();

    expect(await screen.findByText("The current password is incorrect.")).toBeInTheDocument();
    expect(screen.getByLabelText(/^Current password/)).toHaveValue("old-password");
    expect(screen.getByLabelText(/^New password/)).toHaveValue("new-password-1");
    expect(screen.getByTestId("location")).toHaveTextContent("/change-password");
  });

  it("never sends the form when the two new passwords disagree", async () => {
    let posts = 0;
    sessionIs(manager());
    server.use(
      http.post(apiUrl("/auth/password"), () => {
        posts += 1;
        return HttpResponse.json(manager());
      }),
    );

    renderLiveApp({ route: "/change-password" });
    await fillAndSubmit({ confirm: "new-password-2" });

    expect(await screen.findByText("The passwords do not match.")).toBeInTheDocument();
    expect(posts).toBe(0);
    expect(screen.getByTestId("location")).toHaveTextContent("/change-password");
  });
});
