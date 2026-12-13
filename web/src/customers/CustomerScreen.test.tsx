import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, manager, renderApp } from "../test/render";
import {
  ACTIVITY_PAGE,
  CUSTOMER_AUDIT_PAGE,
  DEBTOR_DETAIL,
  OWNER_DETAIL,
  OWNER_PANEL,
  PAYMENT,
  PAYMENT_PAGE,
  PURCHASE_PAGE,
  PURCHASE_PAGE_MIXED,
} from "../test/customers";

/**
 * `/customers/:id` — the header, the tabs, the payment receipt, the owner panel's settlement gate,
 * the purchase history's sales surface, and the cashier's read-only view (customers PRD §3.2,
 * §3.3, §3.5, §4.4, §6; spec §4).
 */

let paymentPosts: { body: unknown; key: string | null }[] = [];
let ownerPosts: { body: unknown }[] = [];
let settlementPosts: { path: string; body: unknown; key: string | null }[] = [];
let purchaseRequests: URL[] = [];
let auditRequests: URL[] = [];

beforeEach(() => {
  paymentPosts = [];
  ownerPosts = [];
  settlementPosts = [];
  purchaseRequests = [];
  auditRequests = [];
});

function serveCustomer(detail = DEBTOR_DETAIL): void {
  server.use(
    http.get(apiUrl(`/customers/${detail.id}`), () => HttpResponse.json(detail)),
  );
  server.use(
    http.get(apiUrl(`/customers/${detail.id}/activity`), () => HttpResponse.json(ACTIVITY_PAGE)),
  );
  server.use(
    http.get(apiUrl(`/customers/${detail.id}/payments`), () => HttpResponse.json(PAYMENT_PAGE)),
  );
  server.use(
    http.get(apiUrl(`/customers/${detail.id}/owner`), () => HttpResponse.json(OWNER_PANEL)),
  );
  server.use(
    http.get(apiUrl(`/customers/${detail.id}/audit`), ({ request }) => {
      auditRequests.push(new URL(request.url));
      return HttpResponse.json(CUSTOMER_AUDIT_PAGE);
    }),
  );
  server.use(
    http.get(apiUrl(`/sales-manager/customers/${detail.id}/purchases`), ({ request }) => {
      purchaseRequests.push(new URL(request.url));
      return HttpResponse.json(PURCHASE_PAGE);
    }),
  );
  server.use(
    http.post(apiUrl(`/customers/${detail.id}/payments`), async ({ request }) => {
      paymentPosts.push({
        body: await request.json(),
        key: request.headers.get("Idempotency-Key"),
      });
      return HttpResponse.json(PAYMENT, { status: 201 });
    }),
  );
  server.use(
    http.post(apiUrl(`/customers/${detail.id}/owner`), async ({ request }) => {
      ownerPosts.push({ body: await request.json() });
      return HttpResponse.json(detail);
    }),
  );
  server.use(
    http.post(apiUrl("/contributions/:id/settle"), async ({ request, params }) => {
      settlementPosts.push({
        path: `/contributions/${String(params.id)}/settle`,
        body: await request.json(),
        key: request.headers.get("Idempotency-Key"),
      });
      return HttpResponse.json(
        {
          id: 4,
          contribution_id: 5,
          contribution_reference: "CONTRIB-000005",
          amount: "50.00",
          operator_id: 2,
          operator_name: "Mary Manager",
          at: "2026-12-12T11:00:00+11:00",
        },
        { status: 201 },
      );
    }),
  );
}

describe("the customer detail", () => {
  it("prints the credit panel's three figures from the payload", async () => {
    serveCustomer(OWNER_DETAIL);
    renderApp({
      route: "/customers/1",
      session: { status: "authenticated", user: manager() },
    });

    const credit = await screen.findByTestId("credit-panel");
    expect(await within(credit).findByTestId("credit-limit")).toHaveTextContent("$1,000.00");
    expect(await within(credit).findByTestId("credit-balance")).toHaveTextContent("$250.00");
    expect(await within(credit).findByTestId("credit-available")).toHaveTextContent("$750.00");
    expect(within(credit).getByTestId("credit-eligibility")).toHaveTextContent(
      "On Account available",
    );
    expect(screen.getByTestId("customer-status")).toHaveTextContent("Active");
  });

  it("renders the activity ledger with the server's running balances and signs", async () => {
    serveCustomer();
    renderApp({
      route: "/customers/2?tab=activity",
      session: { status: "authenticated", user: manager() },
    });

    const panel = await screen.findByTestId("activity-panel");
    expect(await within(panel).findByTestId("activity-row-52")).toBeInTheDocument();
    await waitFor(() =>
      expect(within(panel).getByTestId("activity-amount-52")).toHaveTextContent("−$20.00"),
    );
    await waitFor(() =>
      expect(within(panel).getByTestId("activity-amount-51")).toHaveTextContent("+$30.00"),
    );
    await waitFor(() =>
      expect(within(panel).getByTestId("activity-balance-52")).toHaveTextContent("$10.00"),
    );
    expect(within(panel).getByText("On account charge")).toBeInTheDocument();
  });
});

describe("pay on account", () => {
  it("records a payment and renders its PAY- reference and balance after", async () => {
    const user = userEvent.setup();
    serveCustomer();
    renderApp({
      route: "/customers/2?tab=payments",
      session: { status: "authenticated", user: manager() },
    });

    await user.click(await screen.findByTestId("record-payment"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/Amount/), "20");
    await user.type(within(dialog).getByRole("textbox", { name: "Note" }), "part payment");
    await user.click(within(dialog).getByTestId("payment-confirm"));

    await waitFor(() => expect(paymentPosts.length).toBe(1));
    expect(paymentPosts[0]?.body).toEqual({
      amount: "20",
      method: "CASH",
      note: "PART PAYMENT",
    });
    expect(paymentPosts[0]?.key).toBeTruthy();

    const receipt = await screen.findByTestId("payment-receipt");
    expect(within(receipt).getByTestId("payment-receipt-reference")).toHaveTextContent(
      "PAY-000007",
    );
    await waitFor(() =>
      expect(within(receipt).getByTestId("payment-receipt-balance")).toHaveTextContent(
        "Balance after payment: $10.00",
      ),
    );
  });

  it("offers cheque to manager/admin only", async () => {
    const user = userEvent.setup();
    serveCustomer();
    renderApp({
      route: "/customers/2?tab=payments",
      session: { status: "authenticated", user: cashier() },
    });
    await user.click(await screen.findByTestId("record-payment"));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("combobox", { name: "Method" }));
    expect(await screen.findByRole("option", { name: "Cash" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Card" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Cheque" })).not.toBeInTheDocument();
  });

  it("binds a server 403 inline for a cashier's refused payment", async () => {
    const user = userEvent.setup();
    serveCustomer();
    server.use(
      http.post(apiUrl("/customers/2/payments"), () =>
        apiRefusal(403, "permission_denied", ""),
      ),
    );
    renderApp({
      route: "/customers/2?tab=payments",
      session: { status: "authenticated", user: cashier() },
    });
    await user.click(await screen.findByTestId("record-payment"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/Amount/), "5");
    await user.click(within(dialog).getByTestId("payment-confirm"));

    expect(await within(dialog).findByText("You are not allowed to do that.")).toBeInTheDocument();
  });
});

describe("the owner flag", () => {
  it("shows the API's refusal, naming the current owner, when a second owner is set", async () => {
    const user = userEvent.setup();
    serveCustomer(DEBTOR_DETAIL);
    server.use(
      http.post(apiUrl("/customers/2/owner"), () =>
        apiRefusal(422, "owner_exists", "ADA OWNER is already the owner account; clear that flag first."),
      ),
    );
    renderApp({
      route: "/customers/2",
      session: { status: "authenticated", user: manager() },
    });
    await user.click(await screen.findByTestId("set-owner"));

    const dialog = await screen.findByTestId("owner-set-dialog");
    await user.type(within(dialog).getByRole("textbox", { name: "Reason" }), "taking over");
    await user.click(within(dialog).getByTestId("owner-set-confirm"));

    const refusal = await within(dialog).findByTestId("owner-set-error");
    expect(refusal).toHaveTextContent(
      "ADA OWNER is already the owner account; clear that flag first.",
    );
  });

  it("shows the API's refusal when the owner still has unapplied contributions", async () => {
    const user = userEvent.setup();
    serveCustomer(OWNER_DETAIL);
    server.use(
      http.post(apiUrl("/customers/1/owner"), () =>
        apiRefusal(
          422,
          "owner_contributions_unapplied",
          "Cannot clear the owner flag while owner contributions have an unapplied remainder (120.00).",
        ),
      ),
    );
    renderApp({
      route: "/customers/1",
      session: { status: "authenticated", user: manager() },
    });
    await user.click(await screen.findByTestId("clear-owner"));

    const dialog = await screen.findByTestId("owner-clear-dialog");
    await user.type(within(dialog).getByRole("textbox", { name: "Reason" }), "moving the flag");
    await user.click(within(dialog).getByTestId("owner-clear-confirm"));

    const refusal = await within(dialog).findByTestId("owner-clear-error");
    expect(refusal).toHaveTextContent(
      "Cannot clear the owner flag while owner contributions have an unapplied remainder (120.00).",
    );
  });
});

describe("the owner panel's settlement gate", () => {
  it("shows the figures to a cashier with no settlement action", async () => {
    serveCustomer(OWNER_DETAIL);
    renderApp({
      route: "/customers/1?tab=owner",
      session: { status: "authenticated", user: cashier() },
    });

    const panel = await screen.findByTestId("owner-panel");
    await waitFor(() =>
      expect(within(panel).getByTestId("owner-charge-balance")).toHaveTextContent("$250.00"),
    );
    await waitFor(() =>
      expect(within(panel).getByTestId("owner-unapplied-total")).toHaveTextContent("$120.00"),
    );
    expect(within(panel).getAllByText("CONTRIB-000005").length).toBeGreaterThan(0);
    expect(within(panel).queryByTestId("owner-apply-5")).not.toBeInTheDocument();
    expect(settlementPosts).toEqual([]);
  });

  it("lets a manager apply a settlement, on the inventory surface", async () => {
    const user = userEvent.setup();
    serveCustomer(OWNER_DETAIL);
    renderApp({
      route: "/customers/1?tab=owner",
      session: { status: "authenticated", user: manager() },
    });

    const panel = await screen.findByTestId("owner-panel");
    await user.click(await within(panel).findByTestId("owner-apply-5"));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("settlement-ceilings")).toHaveTextContent(
      "Contribution remaining:",
    );
    await user.type(within(dialog).getByLabelText(/Amount/), "50");
    await user.click(within(dialog).getByTestId("settlement-confirm"));

    await waitFor(() => expect(settlementPosts.length).toBe(1));
    expect(settlementPosts[0]).toMatchObject({
      path: "/contributions/5/settle",
      body: { amount: "50" },
    });
    expect(settlementPosts[0]?.key).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });
});

describe("the purchase history", () => {
  it("reads the sales manager's surface, not a customers route", async () => {
    serveCustomer(OWNER_DETAIL);
    renderApp({
      route: "/customers/1?tab=purchases",
      session: { status: "authenticated", user: manager() },
    });

    const panel = await screen.findByTestId("purchases-panel");
    await waitFor(() => expect(purchaseRequests.length).toBeGreaterThan(0));
    expect(purchaseRequests.at(-1)?.pathname).toBe(
      "/api/sales-manager/customers/1/purchases",
    );
    const row = within(panel).getByTestId("purchase-000123");
    expect(await within(row).findByText("$125.50")).toBeInTheDocument();
    expect(within(row).getByTestId("purchase-receipt-000123")).toHaveAttribute(
      "href",
      "/receipt/000123",
    );
    expect(within(panel).getByTestId("purchases-count")).toHaveTextContent("1 purchase");
  });

  it("prints the operator, the line count and every tender method on a row", async () => {
    serveCustomer(OWNER_DETAIL);
    server.use(
      http.get(apiUrl("/sales-manager/customers/1/purchases"), ({ request }) => {
        purchaseRequests.push(new URL(request.url));
        return HttpResponse.json(PURCHASE_PAGE_MIXED);
      }),
    );
    renderApp({
      route: "/customers/1?tab=purchases",
      session: { status: "authenticated", user: manager() },
    });

    const panel = await screen.findByTestId("purchases-panel");
    const split = await within(panel).findByTestId("purchase-000123");
    for (const heading of ["Operator", "Lines", "Tenders"]) {
      expect(within(panel).getByRole("columnheader", { name: heading })).toBeInTheDocument();
    }

    expect(within(split).getByTestId("purchase-operator-000123")).toHaveTextContent(
      "Carl Cashier",
    );
    expect(within(split).getByTestId("purchase-lines-000123")).toHaveTextContent("3");
    expect(within(split).getByTestId("purchase-tenders-000123")).toHaveTextContent("CASH");
    expect(within(split).getByTestId("purchase-tenders-000123")).toHaveTextContent("ON ACCOUNT");

    const single = within(panel).getByTestId("purchase-000124");
    expect(within(single).getByTestId("purchase-operator-000124")).toHaveTextContent(
      "Mary Manager",
    );
    expect(within(single).getByTestId("purchase-lines-000124")).toHaveTextContent("1");
    expect(within(single).getByTestId("purchase-tenders-000124")).toHaveTextContent("CARD");
    expect(within(single).getByTestId("purchase-tenders-000124")).not.toHaveTextContent(
      "ON ACCOUNT",
    );
    expect(within(panel).getByTestId("purchases-count")).toHaveTextContent("2 purchases");
  });
});

describe("the audit tab", () => {
  it("is read by a manager and absent for a cashier", async () => {
    serveCustomer(OWNER_DETAIL);
    const view = renderApp({
      route: "/customers/1?tab=audit",
      session: { status: "authenticated", user: manager() },
    });

    const panel = await screen.findByTestId("customer-audit-panel");
    await waitFor(() => expect(auditRequests.length).toBeGreaterThan(0));
    expect(within(panel).getByText("Credit limit")).toBeInTheDocument();
    expect(within(panel).getByText("150.00")).toBeInTheDocument();

    view.unmount();
    renderApp({
      route: "/customers/1?tab=audit",
      session: { status: "authenticated", user: cashier() },
    });
    await screen.findByTestId("credit-panel");
    expect(screen.queryByTestId("tab-audit")).not.toBeInTheDocument();
    expect(screen.queryByTestId("customer-audit-panel")).not.toBeInTheDocument();
  });
});

describe("a cashier's customer detail", () => {
  it("reads every panel with no edit, archive or owner write", async () => {
    serveCustomer(DEBTOR_DETAIL);
    renderApp({
      route: "/customers/2",
      session: { status: "authenticated", user: cashier() },
    });

    await screen.findByTestId("credit-panel");
    expect(screen.queryByTestId("edit-customer")).not.toBeInTheDocument();
    expect(screen.queryByTestId("archive-customer")).not.toBeInTheDocument();
    expect(screen.queryByTestId("set-owner")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tab-audit")).not.toBeInTheDocument();
    expect(screen.getByTestId("tab-payments")).toBeInTheDocument();
  });
});
