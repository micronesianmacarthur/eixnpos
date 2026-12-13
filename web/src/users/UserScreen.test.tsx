import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { manager, renderApp } from "../test/render";
import { ADMIN_DETAIL, AUDIT_PAGE, CASHIER_DETAIL, LOCKED_DETAIL } from "../test/users";
import type { StaffDetail } from "./api";

/**
 * `/users/{id}` — the identity and credential cards, the reset that never echoes, the optimistic
 * lock's refusal and the permission-gated trail (users PRD §5.2, §7, §9; spec §4).
 */

type Posted = { path: string; body: unknown };
let posted: Posted[] = [];
let auditRequests = 0;

function serveDetail(detail: StaffDetail = CASHIER_DETAIL): void {
  server.use(http.get(apiUrl(`/users/${detail.id}`), () => HttpResponse.json(detail)));
  server.use(
    http.get(apiUrl(`/users/${detail.id}/audit`), () => {
      auditRequests += 1;
      return HttpResponse.json(AUDIT_PAGE);
    }),
  );
  server.use(
    http.post(apiUrl(`/users/${detail.id}/reset-password`), async ({ request }) => {
      posted.push({ path: "reset-password", body: await request.json() });
      return HttpResponse.json({
        ...detail,
        credentials: {
          ...detail.credentials,
          password: {
            set: true,
            changed_at: "2026-12-13T15:00:00+11:00",
            changed_by: { id: 99, display_name: "MARY MANAGER", username: "mary.manager", self: false },
          },
          must_change_password: true,
        },
      });
    }),
  );
  server.use(
    http.post(apiUrl(`/users/${detail.id}/reset-pin`), async ({ request }) => {
      posted.push({ path: "reset-pin", body: await request.json() });
      return HttpResponse.json(detail);
    }),
  );
}

beforeEach(() => {
  posted = [];
  auditRequests = 0;
});

describe("the user detail", () => {
  it("renders the identity and credential state, and the lockout's remaining minutes", async () => {
    serveDetail(LOCKED_DETAIL);
    renderApp({
      route: "/users/3",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });

    expect(await screen.findByTestId("user-heading")).toHaveTextContent("CARL CASHIER");
    const credentials = await screen.findByTestId("user-credentials");
    expect(within(credentials).getByText("Set 1 Dec 2026, 11:30 by MARY MANAGER")).toBeInTheDocument();
    expect(within(credentials).getByText("Set", { exact: true })).toBeInTheDocument();
    expect(within(credentials).getByText("Yes")).toBeInTheDocument();
    expect(within(credentials).getByTestId("user-lockout")).toHaveTextContent(
      "Locked — 7 minutes remaining",
    );
  });

  it("shows the trail newest first with actors and field changes", async () => {
    serveDetail();
    renderApp({
      route: "/users/3",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });

    const audit = await screen.findByTestId("user-audit");
    expect(await within(audit).findByText("Sign-in")).toBeInTheDocument();
    expect(within(audit).getByText("Updated")).toBeInTheDocument();
    expect(within(audit).getByText("555-0103 → 555-0199")).toBeInTheDocument();
    expect(within(audit).getByText("10.0.0.12")).toBeInTheDocument();
  });

  it("never echoes the reset password: it sends it once and confirms without it", async () => {
    const user = userEvent.setup();
    const secret = "correct-horse-battery";
    serveDetail();
    renderApp({
      route: "/users/3",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });
    await screen.findByTestId("user-credentials");

    await user.click(screen.getByTestId("user-reset-password-open"));
    const dialog = await screen.findByTestId("user-reset-password-dialog");
    await user.type(within(dialog).getByLabelText("New password"), secret);
    await user.type(within(dialog).getByLabelText("Reason"), "Operator forgot it.");
    await user.click(screen.getByTestId("user-reset-password-confirm"));

    const done = await screen.findByTestId("user-reset-password-done");
    expect(done).toHaveTextContent("Password set");
    expect(done).toHaveTextContent("not shown again");
    // The value went to the server once and exists nowhere on the screen afterwards.
    expect(posted).toEqual([
      { path: "reset-password", body: { value: secret, reason: "Operator forgot it." } },
    ]);
    expect(screen.queryByText(secret)).not.toBeInTheDocument();
  });

  it("binds a stale edit to the API's version-conflict sentence with a Refresh", async () => {
    const user = userEvent.setup();
    serveDetail();
    server.use(
      http.patch(apiUrl("/users/3"), () =>
        apiRefusal(
          409,
          "version_conflict",
          "This account was updated by someone else — reload and retry.",
        ),
      ),
    );
    renderApp({
      route: "/users/3",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });
    await screen.findByTestId("user-credentials");

    await user.click(screen.getByTestId("user-detail-edit"));
    const dialog = await screen.findByTestId("user-edit-dialog");
    await user.clear(within(dialog).getByLabelText("Display name"));
    await user.type(within(dialog).getByLabelText("Display name"), "carl new");
    await user.click(screen.getByTestId("user-form-save"));

    expect(
      await screen.findByText("This account was updated by someone else — reload and retry."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeInTheDocument();
  });

  it("gives a manager no trail for an admin account, and asks for none", async () => {
    serveDetail(ADMIN_DETAIL);
    renderApp({
      route: "/users/1",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });

    expect(await screen.findByTestId("user-audit-denied")).toHaveTextContent(
      "Only an admin can read an admin account's audit trail.",
    );
    expect(auditRequests).toBe(0);
    // And no write affordance on that account either (PRD §2.3).
    expect(screen.queryByTestId("user-detail-edit")).not.toBeInTheDocument();
    expect(screen.queryByTestId("user-detail-set-role")).not.toBeInTheDocument();
    expect(screen.queryByTestId("user-reset-password-open")).not.toBeInTheDocument();
  });

  it("offers no self role change or archive on your own account", async () => {
    serveDetail({ ...CASHIER_DETAIL, ...manager({ id: 3, role: "MANAGER" }) });
    renderApp({
      route: "/users/3",
      session: { status: "authenticated", user: manager({ id: 3 }) },
    });

    await screen.findByTestId("user-credentials");
    expect(await screen.findByTestId("user-self-note")).toBeInTheDocument();
    expect(screen.queryByTestId("user-detail-set-role")).not.toBeInTheDocument();
    expect(screen.queryByTestId("user-detail-archive")).not.toBeInTheDocument();
    expect(screen.queryByTestId("user-reset-password-open")).not.toBeInTheDocument();
  });
});

describe("the role change", () => {
  it("requires a reason and sends the chosen role", async () => {
    const user = userEvent.setup();
    serveDetail();
    server.use(
      http.post(apiUrl("/users/3/role"), async ({ request }) => {
        posted.push({ path: "role", body: await request.json() });
        return HttpResponse.json({ ...CASHIER_DETAIL, role: "MANAGER" });
      }),
    );
    renderApp({
      route: "/users/3",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });
    await screen.findByTestId("user-credentials");

    await user.click(screen.getByTestId("user-detail-set-role"));
    const dialog = await screen.findByTestId("user-role-dialog");
    await user.click(within(dialog).getByTestId("user-role-confirm"));
    // Empty reason: refused locally with the server's sentence, nothing sent.
    expect(within(dialog).getByText("A reason is required.")).toBeInTheDocument();
    expect(posted).toHaveLength(0);

    await user.type(within(dialog).getByLabelText("Reason"), "Now on the floor.");
    await user.click(within(dialog).getByTestId("user-role-confirm"));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toEqual({ path: "role", body: { role: "MANAGER", reason: "Now on the floor." } });
  });
});
