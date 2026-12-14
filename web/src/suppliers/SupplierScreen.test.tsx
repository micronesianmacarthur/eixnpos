/**
 * `/suppliers/:id` — the detail page (suppliers PRD §4.2, §5; spec §7, §8 "Detail page").
 *
 * The page is asserted the way the spec states it: the four cards come from one
 * `GET /api/suppliers/{id}`, a cashier gets no audit card and no audit request, an unknown id is a
 * not-found state inside the shell, and mounting the route directly — which is what a browser
 * refresh does — lands on the same supplier.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, manager, renderApp } from "../test/render";
import { ACME_DETAIL, AUDIT_PAGE, ISLAND_DETAIL } from "../test/suppliers";

let detailRequests: URL[] = [];
let auditRequests: URL[] = [];
let posted: { path: string; body: unknown }[] = [];
let patched: { path: string; body: unknown }[] = [];

function serveDetail(): void {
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
        supplier: { ...ACME_DETAIL, is_active: false, status: "ARCHIVED" },
        active_product_count: 12,
      });
    }),
  );
}

beforeEach(() => {
  detailRequests = [];
  auditRequests = [];
  posted = [];
  patched = [];
});

describe("the supplier detail page", () => {
  it("renders PRD §4.2's four cards from one GET", async () => {
    serveDetail();
    renderApp({ route: "/suppliers/4", session: { status: "authenticated", user: manager() } });

    const identity = await screen.findByTestId("supplier-identity-card");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("ACME SUPPLY");
    expect(screen.getByTestId("supplier-status")).toHaveTextContent("Active");
    expect(within(identity).getByText("JANE DOE")).toBeInTheDocument();
    expect(within(identity).getByText("555-0100")).toBeInTheDocument();
    expect(within(identity).getByText("ORDERS@ACME.EXAMPLE")).toBeInTheDocument();
    expect(within(identity).getByText("12 DOCK ROAD")).toBeInTheDocument();
    expect(within(identity).getByTestId("supplier-edit")).toBeInTheDocument();
    expect(within(identity).getByTestId("supplier-change-status")).toHaveTextContent("Archive");

    const products = screen.getByTestId("supplier-products-card");
    expect(within(products).getByText("12 active products list this supplier as their default.")).toBeInTheDocument();
    const product = within(products).getByTestId("supplier-product-17");
    // Each row links to the Inventory product screen (PRD §4.2 card 2).
    expect(within(product).getByRole("link", { name: "OIL 5L" })).toHaveAttribute(
      "href",
      "/inventory/product/17",
    );
    expect(within(product).getByText("acme-0001")).toBeInTheDocument();
    expect(within(product).getByText("4.5")).toBeInTheDocument();

    const receivings = screen.getByTestId("supplier-receivings-card");
    const receiving = within(receivings).getByTestId("supplier-receiving-71");
    expect(within(receiving).getByText("INV-77")).toBeInTheDocument();
    expect(await within(receiving).findByText("$240.00")).toBeInTheDocument();

    const audit = await screen.findByTestId("supplier-audit-card");
    expect(await within(audit).findByTestId("supplier-audit")).toBeInTheDocument();
    expect(within(audit).getByText("Mary Manager")).toBeInTheDocument();
    expect(within(audit).getByText("555-0100")).toBeInTheDocument();
    await waitFor(() => expect(auditRequests.at(-1)?.pathname).toBe("/api/suppliers/4/audit"));

    // One read answers the page; the audit trail is its own paged read (spec §5, §6).
    expect(detailRequests).toHaveLength(1);
    expect(detailRequests[0]?.pathname).toBe("/api/suppliers/4");
  });

  it("shows a cashier every card but the audit trail, and asks for no audit", async () => {
    serveDetail();
    renderApp({ route: "/suppliers/4", session: { status: "authenticated", user: cashier() } });

    const identity = await screen.findByTestId("supplier-identity-card");
    expect(within(identity).getByText("JANE DOE")).toBeInTheDocument();
    expect(within(identity).queryByTestId("supplier-edit")).not.toBeInTheDocument();
    expect(within(identity).queryByTestId("supplier-change-status")).not.toBeInTheDocument();
    expect(screen.getByTestId("supplier-products-card")).toBeInTheDocument();
    expect(screen.getByTestId("supplier-receivings-card")).toBeInTheDocument();

    // The audit trail follows users.md §7: hidden, not disabled (PRD §4.2 card 4, §5).
    expect(screen.queryByTestId("supplier-audit-card")).not.toBeInTheDocument();
    await waitFor(() => expect(detailRequests).toHaveLength(1));
    expect(auditRequests).toEqual([]);
  });

  it("renders an archived supplier badged, with Restore instead of Archive", async () => {
    serveDetail();
    renderApp({ route: "/suppliers/5", session: { status: "authenticated", user: manager() } });

    const identity = await screen.findByTestId("supplier-identity-card");
    expect(screen.getByTestId("supplier-status")).toHaveTextContent("Archived");
    expect(within(identity).getByTestId("supplier-change-status")).toHaveTextContent("Restore");
    // Empty optionals are omitted rather than printed as blank labels (PRD UI/UX).
    expect(within(identity).queryByText("Phone:")).not.toBeInTheDocument();
    expect(
      within(screen.getByTestId("supplier-products-card")).getByTestId("supplier-products-empty"),
    ).toBeInTheDocument();
  });

  it("is a not-found state for an unknown id, inside the shell", async () => {
    serveDetail();
    server.use(
      http.get(apiUrl("/suppliers/999"), () =>
        apiRefusal(404, "not_found", "No supplier matches this address."),
      ),
    );
    renderApp({ route: "/suppliers/999", session: { status: "authenticated", user: manager() } });

    const missing = await screen.findByTestId("supplier-missing");
    expect(within(missing).getByText("Supplier not found")).toBeInTheDocument();
    expect(within(missing).getByRole("link", { name: "Back to suppliers" })).toHaveAttribute(
      "href",
      "/suppliers",
    );
    // The shell is still around it: the menu is up, so this is a page, not a blank screen.
    expect(screen.getByRole("navigation")).toBeInTheDocument();
  });

  it("treats a non-numeric id as not found without asking the server", async () => {
    serveDetail();
    renderApp({
      route: "/suppliers/not-a-supplier",
      session: { status: "authenticated", user: manager() },
    });

    expect(await screen.findByTestId("supplier-missing")).toBeInTheDocument();
    expect(detailRequests).toEqual([]);
  });

  it("edits and archives its own supplier with the dialogs the list uses", async () => {
    const user = userEvent.setup();
    serveDetail();
    renderApp({ route: "/suppliers/4", session: { status: "authenticated", user: manager() } });
    await screen.findByTestId("supplier-identity-card");

    await user.click(screen.getByTestId("supplier-edit"));
    const form = await screen.findByRole("dialog");
    const phone = within(form).getByRole("textbox", { name: "Phone" });
    await user.clear(phone);
    await user.type(phone, "555-0133");
    await user.click(within(form).getByTestId("supplier-save"));

    await waitFor(() => expect(patched).toHaveLength(1));
    expect(patched[0]?.path).toBe("/suppliers/4");
    expect(patched[0]?.body).toMatchObject({ phone: "555-0133", version: 3 });

    await user.click(screen.getByTestId("supplier-change-status"));
    const archive = await screen.findByTestId("supplier-archive-dialog");
    expect(within(archive).getByTestId("supplier-archive-warning")).toHaveTextContent(
      "Archive ACME SUPPLY? 12 active products list this supplier as their default.",
    );
    await user.type(within(archive).getByRole("textbox", { name: "Reason" }), "stopped trading");
    await user.click(within(archive).getByTestId("supplier-archive-confirm"));

    await waitFor(() =>
      expect(posted).toEqual([
        { path: "/suppliers/4/archive", body: { reason: "stopped trading" } },
      ]),
    );
  });
});
