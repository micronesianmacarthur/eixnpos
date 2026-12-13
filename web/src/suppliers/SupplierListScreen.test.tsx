import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, manager, renderApp } from "../test/render";
import { ACME_DETAIL, AUDIT_PAGE, ISLAND_DETAIL, SUPPLIER_PAGE } from "../test/suppliers";
import type { SupplierDetail } from "./api";

/**
 * `/suppliers` — the list, the detail panel, the duplicate link, the archive confirmation and the
 * cashier's read-only view (suppliers PRD §1.4, §1.5, §4, §5; spec §6).
 *
 * Every assertion comes from a payload: the rows print the server's strings and figures, the panel
 * prints the count and the receiving history the API relayed, and each interaction is asserted by
 * the request it produces — the only thing that decides what the server answers.
 */

let listRequests: URL[] = [];
let detailRequests: URL[] = [];
let auditRequests: URL[] = [];
let posted: { path: string; body: unknown }[] = [];
let patched: { path: string; body: unknown }[] = [];

function serveSuppliers(): void {
  server.use(
    http.get(apiUrl("/suppliers"), ({ request }) => {
      listRequests.push(new URL(request.url));
      return HttpResponse.json(SUPPLIER_PAGE);
    }),
  );
  for (const detail of [ACME_DETAIL, ISLAND_DETAIL]) {
    server.use(
      http.get(apiUrl(`/suppliers/${detail.id}`), ({ request }) => {
        detailRequests.push(new URL(request.url));
        return HttpResponse.json(detail);
      }),
    );
  }
  server.use(
    http.get(apiUrl("/suppliers/:id/audit"), ({ request }) => {
      auditRequests.push(new URL(request.url));
      return HttpResponse.json(AUDIT_PAGE);
    }),
  );
  server.use(
    http.post(apiUrl("/suppliers"), async ({ request }) => {
      posted.push({ path: "/suppliers", body: await request.json() });
      return HttpResponse.json(ACME_DETAIL, { status: 201 });
    }),
  );
  server.use(
    http.patch(apiUrl("/suppliers/:id"), async ({ request, params }) => {
      patched.push({
        path: `/suppliers/${String(params.id)}`,
        body: await request.json(),
      });
      return HttpResponse.json(ACME_DETAIL);
    }),
  );
  server.use(
    http.post(apiUrl("/suppliers/:id/archive"), async ({ request, params }) => {
      posted.push({
        path: `/suppliers/${String(params.id)}/archive`,
        body: await request.json(),
      });
      return HttpResponse.json({
        supplier: archived(ACME_DETAIL),
        active_product_count: 12,
      });
    }),
  );
}

function archived(detail: SupplierDetail): SupplierDetail {
  return {
    ...detail,
    is_active: false,
    status: "ARCHIVED",
    display_name: `${detail.name} (archived)`,
  };
}

beforeEach(() => {
  listRequests = [];
  detailRequests = [];
  auditRequests = [];
  posted = [];
  patched = [];
});

describe("the supplier list", () => {
  it("prints every PRD column from the payload, with the server's archived suffix", async () => {
    serveSuppliers();
    renderApp({ route: "/suppliers", session: { status: "authenticated", user: manager() } });

    const list = await screen.findByTestId("supplier-list");
    const acme = within(list).getByTestId("supplier-row-4");
    expect(within(acme).getByText("ACME SUPPLY")).toBeInTheDocument();
    expect(within(acme).getByText("JANE DOE")).toBeInTheDocument();
    expect(within(acme).getByText("555-0100")).toBeInTheDocument();
    expect(within(acme).getByText("12")).toBeInTheDocument();
    expect(within(acme).getByText("10 Dec 2026, 09:00")).toBeInTheDocument();
    expect(within(acme).getByText("Active")).toBeInTheDocument();

    const island = within(list).getByTestId("supplier-row-5");
    // The archived suffix and the "—" for both empty optionals and a zero count (§4.1).
    expect(within(island).getByText("ISLAND IMPORTS (archived)")).toBeInTheDocument();
    expect(within(island).getAllByText("—")).toHaveLength(3);
    expect(within(island).getByText("Never")).toBeInTheDocument();
    expect(within(island).getByText("Archived")).toBeInTheDocument();
  });

  it("puts the search and the status filter into the request, returning to page 1", async () => {
    const user = userEvent.setup();
    serveSuppliers();
    renderApp({ route: "/suppliers", session: { status: "authenticated", user: manager() } });
    await screen.findByTestId("supplier-list");

    await user.type(screen.getByRole("textbox", { name: "Search" }), "acme");
    // The field uppercases as typed (frontend.md §7), and the search is debounced.
    await waitFor(() =>
      expect(listRequests.at(-1)?.searchParams.get("search")).toBe("ACME"),
    );

    await user.click(screen.getByRole("combobox", { name: "Status" }));
    await user.click(await screen.findByRole("option", { name: "Archived" }));
    await waitFor(() =>
      expect(listRequests.at(-1)?.searchParams.get("status")).toBe("archived"),
    );
    expect(listRequests.at(-1)?.searchParams.get("page")).toBe("1");
  });

  it("opens the detail panel with the three inventory figures and the audit trail", async () => {
    serveSuppliers();
    renderApp({
      route: "/suppliers?supplier=4",
      session: { status: "authenticated", user: manager() },
    });

    const panel = await screen.findByTestId("supplier-panel");
    expect(within(panel).getByTestId("supplier-figure-products")).toHaveTextContent("12");
    expect(within(panel).getByTestId("supplier-figure-last-receiving")).toHaveTextContent(
      "10 Dec 2026, 09:00",
    );
    const receiving = within(panel).getByTestId("supplier-receiving-71");
    expect(within(receiving).getByText("INV-77")).toBeInTheDocument();
    expect(await within(receiving).findByText("$240.00")).toBeInTheDocument();

    const audit = await within(panel).findByTestId("supplier-audit");
    await waitFor(() => expect(auditRequests.length).toBeGreaterThan(0));
    expect(auditRequests.at(-1)?.pathname).toBe("/api/suppliers/4/audit");
    expect(within(audit).getByText("Mary Manager")).toBeInTheDocument();
    expect(within(audit).getByText("555-0100")).toBeInTheDocument();
  });
});

describe("the duplicate answer", () => {
  it("names the existing supplier and links to its panel", async () => {
    const user = userEvent.setup();
    serveSuppliers();
    server.use(
      http.post(apiUrl("/suppliers"), () =>
        HttpResponse.json(
          {
            error: {
              code: "supplier_exists",
              message: "A supplier with this name already exists.",
              fields: { existing: { id: 5, name: "ISLAND IMPORTS" } },
            },
          },
          { status: 409 },
        ),
      ),
    );
    renderApp({ route: "/suppliers", session: { status: "authenticated", user: manager() } });
    await screen.findByTestId("supplier-list");

    await user.click(screen.getByTestId("new-supplier"));
    const dialog = await screen.findByRole("dialog");
    const name = within(dialog).getByRole("textbox", { name: "Name" });
    await user.type(name, "island imports");
    expect(name).toHaveValue("ISLAND IMPORTS");
    await user.click(within(dialog).getByTestId("supplier-save"));

    const warning = await within(dialog).findByTestId("supplier-duplicate");
    expect(warning).toHaveTextContent("SUPPLIER ALREADY EXISTS");
    await user.click(within(warning).getByTestId("supplier-use-existing"));

    // The screen links the existing id: its panel is read, and the form is gone.
    await waitFor(() => expect(detailRequests.some((url) => url.pathname.endsWith("/5"))).toBe(true));
    const panel = await screen.findByTestId("supplier-panel");
    expect(within(panel).getByText("ISLAND IMPORTS")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });
});

describe("the supplier writes", () => {
  it("requires a reason and states the active-product count before archiving", async () => {
    const user = userEvent.setup();
    serveSuppliers();
    renderApp({
      route: "/suppliers?supplier=4",
      session: { status: "authenticated", user: manager() },
    });
    const panel = await screen.findByTestId("supplier-panel");
    await user.click(within(panel).getByTestId("supplier-change-status"));

    const dialog = await screen.findByTestId("supplier-archive-dialog");
    expect(within(dialog).getByTestId("supplier-archive-warning")).toHaveTextContent(
      "Archive ACME SUPPLY? 12 active products list this supplier as their default.",
    );

    await user.click(within(dialog).getByTestId("supplier-archive-confirm"));
    expect(within(dialog).getByText("A reason is required to archive a supplier.")).toBeInTheDocument();
    expect(posted).toEqual([]);

    await user.type(
      within(dialog).getByRole("textbox", { name: "Reason" }),
      "stopped trading",
    );
    await user.click(within(dialog).getByTestId("supplier-archive-confirm"));
    await waitFor(() =>
      expect(posted).toEqual([
        { path: "/suppliers/4/archive", body: { reason: "stopped trading" } },
      ]),
    );
  });

  it("sends the version it loaded on an edit, so a stale save is the server's 409", async () => {
    const user = userEvent.setup();
    serveSuppliers();
    renderApp({
      route: "/suppliers?supplier=4&edit=1",
      session: { status: "authenticated", user: manager() },
    });
    const dialog = await screen.findByRole("dialog");
    const phone = within(dialog).getByRole("textbox", { name: "Phone" });
    await user.clear(phone);
    await user.type(phone, "555-0133");
    await user.click(within(dialog).getByTestId("supplier-save"));

    await waitFor(() => expect(patched.length).toBe(1));
    expect(patched[0]?.path).toBe("/suppliers/4");
    expect(patched[0]?.body).toMatchObject({ phone: "555-0133", version: 3 });
  });

  it("binds a stale edit's 409 to its refresh action", async () => {
    const user = userEvent.setup();
    serveSuppliers();
    server.use(
      http.patch(apiUrl("/suppliers/4"), () =>
        apiRefusal(409, "version_conflict", "This supplier was updated by someone else — reload and retry."),
      ),
    );
    renderApp({
      route: "/suppliers?supplier=4&edit=1",
      session: { status: "authenticated", user: manager() },
    });
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByTestId("supplier-save"));

    expect(
      await screen.findByText("This supplier was updated by someone else — reload and retry."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeInTheDocument();
  });
});

describe("a cashier's supplier view", () => {
  it("reads the list and the panel with no write affordance and no audit trail", async () => {
    serveSuppliers();
    renderApp({
      route: "/suppliers?supplier=4",
      session: { status: "authenticated", user: cashier() },
    });

    await screen.findByTestId("supplier-list");
    expect(screen.queryByTestId("new-supplier")).not.toBeInTheDocument();
    expect(screen.queryByTestId("supplier-quick-add")).not.toBeInTheDocument();
    expect(screen.queryByTestId("supplier-edit-4")).not.toBeInTheDocument();
    expect(screen.queryByTestId("supplier-status-4")).not.toBeInTheDocument();

    const panel = await screen.findByTestId("supplier-panel");
    expect(within(panel).queryByTestId("supplier-edit")).not.toBeInTheDocument();
    expect(within(panel).queryByTestId("supplier-change-status")).not.toBeInTheDocument();
    expect(within(panel).queryByTestId("supplier-audit")).not.toBeInTheDocument();
    // The figures and the contact details are still read (§"Users and permissions").
    expect(within(panel).getByTestId("supplier-figure-products")).toHaveTextContent("12");
    expect(within(panel).getByText("JANE DOE")).toBeInTheDocument();
    expect(auditRequests).toEqual([]);
  });
});
