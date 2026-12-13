import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, manager, renderApp } from "../test/render";
import {
  ARCHIVED,
  ARCHIVED_DETAIL,
  CUSTOMER_PAGE,
  DEBTOR,
  DEBTOR_DETAIL,
  DEFAULTS,
  OWNER,
  OWNER_DETAIL,
  PLAIN,
  customerDetail,
} from "../test/customers";
import type { Page } from "../api/page";
import type { CustomerRow } from "./api";

/**
 * `/customers` — the list, the create form's credit rules, the archive refusal and the cashier's
 * view (customers PRD §1.4, §2.2, §2.3, §5; spec §4).
 *
 * The rows print the server's strings; the credit columns print "—" when the profile is off; the
 * create form's limit is the App Settings default it was handed; and the archive refusal is the
 * API's sentence, verbatim.
 */

let listRequests: URL[] = [];
let created: unknown[] = [];
let posted: { path: string; body: unknown }[] = [];
let defaultsRequests = 0;

function serveCustomers(rows: Page<CustomerRow> = CUSTOMER_PAGE): void {
  server.use(
    http.get(apiUrl("/customers"), ({ request }) => {
      listRequests.push(new URL(request.url));
      return HttpResponse.json(rows);
    }),
  );
  for (const detail of [OWNER_DETAIL, DEBTOR_DETAIL, ARCHIVED_DETAIL]) {
    server.use(
      http.get(apiUrl(`/customers/${detail.id}`), () => HttpResponse.json(detail)),
    );
  }
  server.use(
    http.get(apiUrl("/settings/defaults"), () => {
      defaultsRequests += 1;
      return HttpResponse.json(DEFAULTS);
    }),
  );
  server.use(
    http.post(apiUrl("/customers"), async ({ request }) => {
      created.push(await request.json());
      return HttpResponse.json({ ...DEBTOR_DETAIL, id: 9, name: "NEW CUSTOMER" }, { status: 201 });
    }),
  );
  server.use(http.get(apiUrl("/customers/9"), () => HttpResponse.json(customerDetail({ id: 9, name: "NEW CUSTOMER" }))));
}

beforeEach(() => {
  listRequests = [];
  created = [];
  posted = [];
  defaultsRequests = 0;
});

describe("the customer list", () => {
  it("prints the PRD columns, the owner badge and '—' for a disabled profile", async () => {
    serveCustomers();
    renderApp({ route: "/customers", session: { status: "authenticated", user: manager() } });

    const list = await screen.findByTestId("customer-list");
    const owner = within(list).getByTestId("customer-row-1");
    expect(within(owner).getByText("ADA OWNER")).toBeInTheDocument();
    expect(within(owner).getByTestId("owner-badge-1")).toBeInTheDocument();
    expect(await within(owner).findByText("$1,000.00")).toBeInTheDocument();
    expect(await within(owner).findByText("$250.00")).toBeInTheDocument();
    expect(await within(owner).findByText("$750.00")).toBeInTheDocument();

    const plain = within(list).getByTestId("customer-row-3");
    // Three credit cells plus the contact hint, all "—": no credit profile, no email, no phone.
    expect(within(plain).getAllByText("—")).toHaveLength(4);
    // A row with no email prints its phone as the contact hint.
    expect(within(list).getByTestId("customer-row-2")).toHaveTextContent("555-0122");
  });

  it("puts the status, owner, credit and sort filters into the request", async () => {
    const user = userEvent.setup();
    serveCustomers();
    renderApp({ route: "/customers", session: { status: "authenticated", user: manager() } });
    await screen.findByTestId("customer-list");

    await user.click(screen.getByRole("combobox", { name: "Owner" }));
    await user.click(await screen.findByRole("option", { name: "Owner only" }));
    await waitFor(() => expect(listRequests.at(-1)?.searchParams.get("owner")).toBe("true"));

    await user.click(screen.getByRole("combobox", { name: "Credit" }));
    await user.click(await screen.findByRole("option", { name: "Credit enabled" }));
    await waitFor(() => expect(listRequests.at(-1)?.searchParams.get("credit")).toBe("true"));

    await user.click(screen.getByRole("combobox", { name: "Sort" }));
    await user.click(await screen.findByRole("option", { name: "Balance" }));
    await waitFor(() => expect(listRequests.at(-1)?.searchParams.get("sort")).toBe("balance"));

    await user.click(screen.getByRole("combobox", { name: "Status" }));
    await user.click(await screen.findByRole("option", { name: "Archived" }));
    await waitFor(() => expect(listRequests.at(-1)?.searchParams.get("status")).toBe("archived"));
  });

  it("pages from the server's count", async () => {
    const user = userEvent.setup();
    serveCustomers({
      count: 60,
      page: 1,
      page_size: 25,
      pages: 3,
      results: [OWNER, DEBTOR, PLAIN],
    });
    renderApp({ route: "/customers", session: { status: "authenticated", user: manager() } });
    await screen.findByTestId("customer-list");

    expect(screen.getByTestId("customer-page-position")).toHaveTextContent("Rows 1–25 of 60");
    expect(screen.getByTestId("customer-page-position")).toHaveTextContent("Page 1 of 3");
    await user.click(screen.getByTestId("customer-page-next"));
    await waitFor(() => expect(listRequests.at(-1)?.searchParams.get("page")).toBe("2"));
  });
});

describe("the create form's credit profile", () => {
  it("prefills the limit from the global default and offers an initial balance only here", async () => {
    const user = userEvent.setup();
    serveCustomers();
    renderApp({
      route: "/customers",
      session: { status: "authenticated", user: manager() },
      withProbe: true,
    });
    await screen.findByTestId("customer-list");

    await user.click(screen.getByTestId("new-customer"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByRole("textbox", { name: "Name" }), "new customer");
    // No profile: no limit and no initial balance yet.
    expect(within(dialog).queryByLabelText("Initial balance")).not.toBeInTheDocument();

    await user.click(within(dialog).getByLabelText("Credit profile enabled"));
    await waitFor(() => expect(defaultsRequests).toBeGreaterThan(0));
    const limit = within(dialog).getByLabelText("Credit limit");
    await waitFor(() => expect(limit).toHaveValue(DEFAULTS.default_credit_limit));

    await user.type(within(dialog).getByLabelText("Initial balance"), "25");
    await user.click(within(dialog).getByTestId("customer-save"));

    await waitFor(() => expect(created.length).toBe(1));
    expect(created[0]).toMatchObject({
      name: "NEW CUSTOMER",
      credit_enabled: true,
      credit_limit: DEFAULTS.default_credit_limit,
      initial_balance: "25",
    });
    // The record it just made opens (§1.2).
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/customers/9"),
    );
  });
});

describe("archive and restore", () => {
  it("shows the API's archive refusal verbatim, with the balance it names", async () => {
    const user = userEvent.setup();
    serveCustomers();
    server.use(
      http.post(apiUrl("/customers/2/archive"), () =>
        apiRefusal(
          422,
          "archive_balance_outstanding",
          "Cannot archive a customer with an outstanding balance (30.00).",
          { credit_balance: "30.00" },
        ),
      ),
    );
    renderApp({ route: "/customers", session: { status: "authenticated", user: manager() } });
    await screen.findByTestId("customer-list");

    await user.click(screen.getByTestId("customer-status-2"));
    const dialog = await screen.findByTestId("customer-archive-dialog");
    await user.type(within(dialog).getByRole("textbox", { name: "Reason" }), "no longer trading");
    await user.click(within(dialog).getByTestId("customer-archive-confirm"));

    const refusal = await within(dialog).findByTestId("customer-archive-error");
    expect(refusal).toHaveTextContent(
      "Cannot archive a customer with an outstanding balance (30.00).",
    );
  });

  it("restores an archived customer with a reason", async () => {
    const user = userEvent.setup();
    serveCustomers({ ...CUSTOMER_PAGE, results: [ARCHIVED] });
    server.use(
      http.post(apiUrl("/customers/6/restore"), async ({ request }) => {
        posted.push({ path: "/customers/6/restore", body: await request.json() });
        return HttpResponse.json({ ...ARCHIVED_DETAIL, is_active: true, status: "ACTIVE" });
      }),
    );
    renderApp({ route: "/customers", session: { status: "authenticated", user: manager() } });
    await screen.findByTestId("customer-list");

    await user.click(screen.getByTestId("customer-status-6"));
    const dialog = await screen.findByTestId("customer-restore-dialog");
    await user.type(within(dialog).getByRole("textbox", { name: "Reason" }), "returned");
    await user.click(within(dialog).getByTestId("customer-restore-confirm"));

    await waitFor(() =>
      expect(posted).toEqual([{ path: "/customers/6/restore", body: { reason: "returned" } }]),
    );
  });
});

describe("a cashier's customer list", () => {
  it("has no create or row-write affordance", async () => {
    serveCustomers();
    renderApp({ route: "/customers", session: { status: "authenticated", user: cashier() } });
    await screen.findByTestId("customer-list");

    expect(screen.queryByTestId("new-customer")).not.toBeInTheDocument();
    expect(screen.queryByTestId("customer-edit-1")).not.toBeInTheDocument();
    expect(screen.queryByTestId("customer-status-1")).not.toBeInTheDocument();
    expect(screen.getByTestId("customer-view-1")).toBeInTheDocument();
    expect(defaultsRequests).toBe(0);
  });
});
