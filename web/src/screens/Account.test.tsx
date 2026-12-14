import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { SESSION_QUERY_KEY, type SessionUser } from "../auth/session";
import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, manager, renderApp, renderLiveApp, signedIn } from "../test/render";

/**
 * `/account` — My account (users PRD §5.3, §3.7; spec §6; frontend.md §2).
 *
 * The screen is two independent credential forms under a read-only identity block. The tests cover
 * what the PRD promises: the identity is not editable, the server's field errors land on their
 * inputs while the typed values survive, a success re-seeds the cached identity, and a taken PIN is
 * a field error on the PIN rather than a record that changed underneath.
 */

function sessionIs(user: SessionUser) {
  server.use(http.get(apiUrl("/auth/me"), () => HttpResponse.json(user)));
}

async function fillPassword({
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

async function fillPin({
  password = "old-password",
  pin = "4321",
}: { password?: string; pin?: string } = {}) {
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText(/^Your password/), password);
  await user.type(screen.getByLabelText(/^New PIN/), pin);
  await user.click(screen.getByRole("button", { name: "Change PIN" }));
}

describe("the identity block", () => {
  it("shows display name, username and role read-only, and says where a rename goes", () => {
    renderApp({ route: "/account", session: signedIn(manager()) });

    expect(screen.getByRole("heading", { level: 1, name: "My account" })).toBeInTheDocument();
    // Read-only means text: the identity is a definition list, not inputs that could submit it.
    expect(screen.getAllByRole("definition").map((value) => value.textContent)).toEqual([
      "Mary Manager",
      "mary.manager",
      "Manager",
    ]);
    expect(screen.getByText(/read-only/i)).toBeInTheDocument();
    expect(screen.getByText(/display name is changed by a manager/i)).toBeInTheDocument();

    // Both credential forms are on the same screen, and neither is the forced-change screen.
    expect(screen.getByRole("heading", { level: 2, name: "Password" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "PIN" })).toBeInTheDocument();
    expect(screen.queryByTestId("forced-change-banner")).not.toBeInTheDocument();
  });

  it("is reachable by a cashier, who sees no App Settings door from here", () => {
    renderApp({ route: "/account", session: signedIn(cashier()) });

    expect(screen.getAllByRole("definition").map((value) => value.textContent)).toEqual([
      "Carl Cashier",
      "carl.cashier",
      "Cashier",
    ]);
    expect(screen.getByRole("button", { name: "Change password" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Change PIN" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "App Settings" })).not.toBeInTheDocument();
  });

  it("is not the forced-change screen: a flagged account is sent to /change-password", () => {
    renderApp({
      route: "/account",
      session: signedIn(cashier({ must_change_password: true })),
      withProbe: true,
    });

    // `/change-password` stays the one screen that clears the flag (frontend.md §3, users §3.6).
    expect(screen.getByTestId("location")).toHaveTextContent(
      "/change-password?returnTo=%2Faccount",
    );
  });
});

describe("the password form", () => {
  it("binds a wrong current password to its input and keeps what was typed", async () => {
    sessionIs(manager());
    server.use(
      http.post(apiUrl("/auth/password"), () =>
        apiRefusal(400, "validation_error", "The request is invalid.", {
          current: "The current password is incorrect.",
        }),
      ),
    );

    renderLiveApp({ route: "/account" });
    await fillPassword();

    expect(await screen.findByText("The current password is incorrect.")).toBeInTheDocument();
    expect(screen.getByLabelText(/^Current password/)).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText(/^Current password/)).toHaveValue("old-password");
    expect(screen.getByLabelText(/^New password/)).toHaveValue("new-password-1");
    expect(screen.getByLabelText(/^Confirm new password/)).toHaveValue("new-password-1");
    expect(screen.getByTestId("location")).toHaveTextContent("/account");
  });

  it("binds a password the policy refuses to the new-password input", async () => {
    sessionIs(manager());
    server.use(
      http.post(apiUrl("/auth/password"), () =>
        apiRefusal(400, "validation_error", "The request is invalid.", {
          new: "A password must be at least 8 characters.",
        }),
      ),
    );

    renderLiveApp({ route: "/account" });
    await fillPassword({ next: "short", confirm: "short" });

    expect(
      await screen.findByText("A password must be at least 8 characters."),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/^New password/)).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText(/^New password/)).toHaveValue("short");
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

    renderLiveApp({ route: "/account" });
    await fillPassword({ confirm: "new-password-2" });

    expect(await screen.findByText("The passwords do not match.")).toBeInTheDocument();
    expect(posts).toBe(0);
  });

  it("seeds the cached identity from the answer, clears the form and says so", async () => {
    sessionIs(manager());
    // The fixture moves the display name so the answer is distinguishable from the identity the
    // session query already held: a password change normally leaves the identity untouched, and an
    // unchanged payload could not show whether the screen adopted the response at all.
    const answered = manager({ display_name: "Mary Renamed" });
    server.use(http.post(apiUrl("/auth/password"), () => HttpResponse.json(answered)));

    const { queryClient } = renderLiveApp({ route: "/account" });

    await fillPassword();

    expect(await screen.findByText("Your password has been changed.")).toBeInTheDocument();
    await waitFor(() => expect(queryClient.getQueryData(SESSION_QUERY_KEY)).toEqual(answered));
    // The identity block and the top bar read that same query, so both now show the answer.
    expect(await screen.findByRole("button", { name: "Mary Renamed" })).toBeInTheDocument();
    expect(screen.getByLabelText(/^Current password/)).toHaveValue("");
    expect(screen.getByLabelText(/^New password/)).toHaveValue("");
    expect(screen.getByLabelText(/^Confirm new password/)).toHaveValue("");
  });
});

describe("the PIN form", () => {
  it("shows a taken PIN on the PIN input, once, and never echoes the PIN", async () => {
    sessionIs(cashier());
    server.use(
      http.post(apiUrl("/auth/pin"), () =>
        apiRefusal(409, "pin_in_use", "That PIN is already in use. Choose another PIN."),
      ),
    );

    renderLiveApp({ route: "/account" });
    await fillPin({ pin: "1111" });

    const message = "That PIN is already in use. Choose another PIN.";
    await waitFor(() =>
      expect(screen.getByLabelText(/^New PIN/)).toHaveAccessibleDescription(message),
    );
    expect(screen.getByLabelText(/^New PIN/)).toHaveAttribute("aria-invalid", "true");
    // The field carries the sentence; a banner repeating it would only say it twice.
    expect(screen.getAllByText(message)).toHaveLength(1);
    // The PIN itself is masked: the screen shows a secret it never prints back.
    expect(screen.getByLabelText(/^New PIN/)).toHaveAttribute("type", "password");
  });

  it("binds a wrong password to the confirmation input, not to the PIN", async () => {
    sessionIs(cashier());
    server.use(
      http.post(apiUrl("/auth/pin"), () =>
        apiRefusal(400, "validation_error", "The request is invalid.", {
          current_password: "The current password is incorrect.",
        }),
      ),
    );

    renderLiveApp({ route: "/account" });
    await fillPin();

    const password = await screen.findByLabelText(/^Your password/);
    await waitFor(() =>
      expect(password).toHaveAccessibleDescription("The current password is incorrect."),
    );
    expect(screen.getByLabelText(/^New PIN/)).not.toHaveAttribute("aria-invalid", "true");
  });

  it("clears the form on success and drops the PIN from the DOM", async () => {
    sessionIs(cashier());
    server.use(http.post(apiUrl("/auth/pin"), () => HttpResponse.json(cashier())));

    renderLiveApp({ route: "/account" });
    await fillPin({ pin: "4321" });

    expect(await screen.findByText("Your PIN has been changed.")).toBeInTheDocument();
    expect(screen.getByLabelText(/^Your password/)).toHaveValue("");
    expect(screen.getByLabelText(/^New PIN/)).toHaveValue("");
    expect(screen.queryByDisplayValue("4321")).not.toBeInTheDocument();
  });
});
