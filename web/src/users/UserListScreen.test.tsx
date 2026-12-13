import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { manager, renderApp } from "../test/render";
import { STAFF_PAGE, staffDetail } from "../test/users";
import type { Page } from "../api/page";
import type { StaffRow } from "./api";

/**
 * `/users` — the list, its filters, the authority-gated actions and the New user form
 * (users PRD §2.3, §5.1; spec §4).
 *
 * The manager in these tests is id 99 (not the row's id 2), so "own account" rules are exercised
 * deliberately rather than by accident.
 */

let listRequests: URL[] = [];
let created: unknown[] = [];

function serveStaff(rows: Page<StaffRow> = STAFF_PAGE): void {
  server.use(
    http.get(apiUrl("/users"), ({ request }) => {
      listRequests.push(new URL(request.url));
      return HttpResponse.json(rows);
    }),
  );
  server.use(
    http.post(apiUrl("/users"), async ({ request }) => {
      created.push(await request.json());
      return HttpResponse.json(
        staffDetail({ id: 9, display_name: "NEW CASHIER", username: "new.cashier" }),
        { status: 201 },
      );
    }),
  );
  for (const id of [1, 2, 3, 7, 9]) {
    server.use(
      http.get(apiUrl(`/users/${id}`), () =>
        HttpResponse.json(staffDetail({ id, display_name: `USER ${id}` })),
      ),
    );
  }
  server.use(
    http.get(apiUrl("/users/9/audit"), () =>
      HttpResponse.json({ count: 0, page: 1, page_size: 10, pages: 1, results: [] }),
    ),
  );
}

beforeEach(() => {
  listRequests = [];
  created = [];
});

describe("the staff list", () => {
  it("prints the PRD columns, the contact fallback and 'Never'", async () => {
    serveStaff();
    renderApp({
      route: "/users",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });

    const list = await screen.findByTestId("user-list");
    const admin = within(list).getByTestId("user-row-1");
    expect(within(admin).getByText("ADA ADMIN")).toBeInTheDocument();
    expect(within(admin).getByText("ada.admin")).toBeInTheDocument();
    expect(within(admin).getByText("Admin")).toBeInTheDocument();
    expect(within(admin).getByText("ada@example.com")).toBeInTheDocument();

    // No email: the contact column falls back to the phone; the manager has never signed in.
    const managerRow = within(list).getByTestId("user-row-2");
    expect(within(managerRow).getByText("MARY@EXAMPLE.COM")).toBeInTheDocument();
    expect(within(managerRow).getByText("Never")).toBeInTheDocument();
    const cashierRow = within(list).getByTestId("user-row-3");
    expect(within(cashierRow).getByText("555-0103")).toBeInTheDocument();
  });

  it("sends the default view, then the role and status filters", async () => {
    const user = userEvent.setup();
    serveStaff();
    renderApp({
      route: "/users",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });
    await screen.findByTestId("user-list");

    expect(listRequests[0]?.searchParams.get("status")).toBe("active");
    expect(listRequests[0]?.searchParams.get("role")).toBe("all");

    await user.click(screen.getByRole("combobox", { name: "Role" }));
    await user.click(await screen.findByRole("option", { name: "Manager" }));
    await waitFor(() => expect(listRequests.at(-1)?.searchParams.get("role")).toBe("MANAGER"));

    await user.click(screen.getByRole("combobox", { name: "Status" }));
    await user.click(await screen.findByRole("option", { name: "Archived" }));
    await waitFor(() => expect(listRequests.at(-1)?.searchParams.get("status")).toBe("archived"));
  });

  it("gives a manager no write action on an admin row, and no archive on their own", async () => {
    serveStaff();
    renderApp({
      route: "/users",
      session: { status: "authenticated", user: manager({ id: 2 }) },
    });

    const list = await screen.findByTestId("user-list");
    const admin = within(list).getByTestId("user-row-1");
    expect(within(admin).getByTestId("user-view-1")).toBeInTheDocument();
    expect(within(admin).queryByTestId("user-edit-1")).not.toBeInTheDocument();
    expect(within(admin).queryByTestId("user-archive-1")).not.toBeInTheDocument();

    // Id 2 is the signed-in manager: edit is theirs, archive and role change are a peer's job.
    const self = within(list).getByTestId("user-row-2");
    expect(within(self).getByTestId("user-edit-2")).toBeInTheDocument();
    expect(within(self).queryByTestId("user-archive-2")).not.toBeInTheDocument();

    const cashier = within(list).getByTestId("user-row-3");
    expect(within(cashier).getByTestId("user-archive-3")).toBeInTheDocument();
  });

  it("offers a manager two roles, never Admin, in the New user form", async () => {
    const user = userEvent.setup();
    serveStaff();
    renderApp({
      route: "/users",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });
    await screen.findByTestId("user-list");

    await user.click(screen.getByTestId("new-user"));
    const dialog = await screen.findByTestId("user-create-dialog");
    await user.click(within(dialog).getByRole("combobox", { name: "Role" }));

    expect(await screen.findByRole("option", { name: "Cashier" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Manager" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Admin" })).not.toBeInTheDocument();
  });

  it("offers all three roles to an admin", async () => {
    const user = userEvent.setup();
    serveStaff();
    renderApp({
      route: "/users",
      session: {
        status: "authenticated",
        user: manager({ id: 99, role: "ADMIN", display_name: "ADA ADMIN" }),
      },
    });
    await screen.findByTestId("user-list");

    await user.click(screen.getByTestId("new-user"));
    const dialog = await screen.findByTestId("user-create-dialog");
    await user.click(within(dialog).getByRole("combobox", { name: "Role" }));

    expect(await screen.findByRole("option", { name: "Admin" })).toBeInTheDocument();
  });

  it("creates with the typed credentials and the account's forced change note", async () => {
    const user = userEvent.setup();
    serveStaff();
    renderApp({
      route: "/users",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });
    await screen.findByTestId("user-list");

    await user.click(screen.getByTestId("new-user"));
    const dialog = await screen.findByTestId("user-create-dialog");
    expect(within(dialog).getByText(/must change password/i)).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Display name"), "new cashier");
    await user.type(within(dialog).getByLabelText("Username"), "new.cashier");
    await user.type(within(dialog).getByLabelText("Initial password"), "correct horse");
    await user.type(within(dialog).getByLabelText("Initial PIN"), "4321");
    await user.click(screen.getByTestId("user-form-save"));

    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({
      display_name: "NEW CASHIER",
      username: "new.cashier",
      role: "CASHIER",
      password: "correct horse",
      pin: "4321",
    });
  });

  it("shows a refusal it cannot bind to a field verbatim", async () => {
    const user = userEvent.setup();
    serveStaff();
    server.use(
      http.post(apiUrl("/users/3/archive"), () =>
        apiRefusal(
          422,
          "last_active_admin",
          "This is the last active admin — promote another admin first.",
        ),
      ),
    );
    renderApp({
      route: "/users",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });
    await screen.findByTestId("user-list");

    await user.click(screen.getByTestId("user-archive-3"));
    const dialog = await screen.findByTestId("user-archive-dialog");
    await user.type(within(dialog).getByLabelText("Reason"), "Left the shop.");
    await user.click(screen.getByTestId("user-reason-confirm"));

    expect(
      await within(dialog).findByText(
        "This is the last active admin — promote another admin first.",
      ),
    ).toBeInTheDocument();
  });

  it("shows the empty states the PRD words", async () => {
    serveStaff({ count: 0, page: 1, page_size: 25, pages: 0, results: [] });
    renderApp({
      route: "/users",
      session: { status: "authenticated", user: manager({ id: 99 }) },
    });

    expect(await screen.findByTestId("user-list-empty")).toHaveTextContent(
      "No staff accounts yet — create the first one.",
    );
  });
});
