import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, manager, renderApp, signedIn } from "../test/render";
import {
  HANDOFF_CASHIER,
  HANDOFF_NO_SESSION,
  HANDOFF_RETURN,
  HANDOFF_VOID,
  MIXED_RECEIPT,
  PAGE_ONE,
  PAGE_TWO,
  POSTED_SALE_ROW,
  RETURN_DETAIL,
  RETURN_ROW,
  SALE_DETAIL,
  SALE_DETAIL_VOIDED,
  SALE_ROW,
  SESSIONS,
  STAFF_PAGE,
  VOIDED_RECEIPT,
  page,
  row,
} from "../test/salesManager";
import type { LedgerPage } from "./api";

/**
 * `/sales-manager` — the ledger, its filters, its footer and its drawer (PRD §1-§7, spec §7).
 *
 * The list is asserted from the payload, not from a re-implementation of it: the rows print in the
 * server's order with the server's strings, the footer prints the server's `totals` over the whole
 * filtered set (page 2 still describes 148 rows), and every filter is asserted by the query string
 * it produces — which is the only thing that decides what the server answers. The drawer's two
 * documents, the receipt's title parity, and the hand-off for each role follow.
 */

/** Every `GET /api/sales-manager/rows` the screen made, in order, with its query. */
let rowRequests: URL[] = [];

function serveRows(resolve: (url: URL) => LedgerPage): void {
  server.use(
    http.get(apiUrl("/sales-manager/rows"), ({ request }) => {
      const url = new URL(request.url);
      rowRequests.push(url);
      return HttpResponse.json(resolve(url));
    }),
  );
}

function lastRequest(): URL {
  const last = rowRequests.at(-1);
  if (!last) {
    throw new Error("the screen made no rows request");
  }
  return last;
}

/** The shop's currency arrives from `/api/shop`; until it does every amount renders as `…`. */
async function showsMoney(testId: string, text: string) {
  await waitFor(() => expect(screen.getByTestId(testId)).toHaveTextContent(text));
}

/**
 * Opens the card's advanced tier: session, the date range, customer name and cashier live behind
 * it (spec §7, PRD §6). A test that drives one of those five opens the tier first, exactly as an
 * operator would; the region is collapsed by default.
 */
async function openAdvanced(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByTestId("advanced-toggle"));
}

beforeEach(() => {
  rowRequests = [];
  server.use(http.get(apiUrl("/close"), () => HttpResponse.json(SESSIONS)));
  server.use(http.get(apiUrl("/users"), () => HttpResponse.json(STAFF_PAGE)));
  server.use(
    http.get(apiUrl("/customers/search"), ({ request }) => {
      const term = new URL(request.url).searchParams.get("q") ?? "";
      return HttpResponse.json(
        term.toUpperCase() === "ACM"
          ? [
              {
                id: 4,
                name: "ACME LTD",
                contact: null,
                credit_enabled: false,
                credit_balance: "0.00",
                available_credit: "0.00",
              },
            ]
          : [],
      );
    }),
  );
});

describe("the ledger", () => {
  it("prints a sale and a return row with every column of PRD §1", async () => {
    serveRows(() => PAGE_ONE);
    renderApp({ route: "/sales-manager" });

    await screen.findByTestId("ledger");

    const sale = screen.getByTestId("row-SALE-000123");
    expect(within(sale).getByText("000123")).toBeInTheDocument();
    expect(within(sale).getByText("SALE")).toBeInTheDocument();
    expect(within(sale).getByText("12 Dec 2026, 11:59")).toBeInTheDocument();
    expect(within(sale).getByText("S-000012")).toBeInTheDocument();
    expect(within(sale).getByText("OPEN")).toBeInTheDocument();
    expect(within(sale).getByText("Walk-in")).toBeInTheDocument();
    expect(within(sale).getByText("Carl Cashier")).toBeInTheDocument();
    expect(within(sale).getByText("CASH")).toBeInTheDocument();
    expect(within(sale).getByText("Completed")).toBeInTheDocument();
    await showsMoney("row-total-000123", "$84.50");

    const ret = screen.getByTestId("row-RETURN-RET-000045");
    expect(within(ret).getByText("RETURN")).toBeInTheDocument();
    expect(within(ret).getByText("RET-000045")).toBeInTheDocument();
    expect(within(ret).getByText("Return")).toBeInTheDocument();
    expect(within(ret).getByText("Mary Manager")).toBeInTheDocument();
    await showsMoney("row-total-RET-000045", "-$12.00");
  });

  it("prints the footer's four figures over the whole filtered set, never the page (PRD §4)", async () => {
    // Page 2 of a 148-row set: two rows on screen, and the footer still describes all 148.
    serveRows(() => PAGE_TWO);
    renderApp({ route: "/sales-manager?page=2" });

    await screen.findByTestId("ledger");

    await waitFor(() =>
      expect(screen.getByTestId("totals")).toHaveTextContent(
        "142 sales · $4,310.25 · 6 returns · -$210.00",
      ),
    );
    expect(screen.getByTestId("page-position")).toHaveTextContent("Row 26 of 26");
    expect(screen.getByTestId("page-position")).toHaveTextContent("Page 2 of 2");
  });

  it("says which empty state applies (PRD §1)", async () => {
    serveRows(() =>
      page([], { count: 0 }),
    );
    renderApp({ route: "/sales-manager?session=7" });

    expect(await screen.findByTestId("ledger-empty")).toHaveTextContent(
      "No sales yet in this session.",
    );
  });

  it("shows the filtered empty state when the filters exclude everything", async () => {
    serveRows(() => page([], { count: 0 }));
    renderApp({ route: "/sales-manager?state=VOIDED" });

    expect(await screen.findByTestId("ledger-empty")).toHaveTextContent(
      "No sales match these filters.",
    );
  });
});

describe("the paging regression with tied timestamps", () => {
  it("renders the server's order across a page boundary, with no duplicates and no gaps", async () => {
    const user = userEvent.setup();
    serveRows((url) => (url.searchParams.get("page") === "2" ? PAGE_TWO : PAGE_ONE));
    renderApp({ route: "/sales-manager" });

    await screen.findByTestId("ledger");
    // Page 1: the tie at 12:00 is ordered RETURN first — the server's tie-break (`occurred_at
    // DESC, kind, number DESC`), rendered exactly as delivered.
    const firstPage = screen.getAllByRole("row").slice(1).map((line) => line.getAttribute("data-testid"));
    expect(firstPage).toEqual(["row-RETURN-RET-000045", "row-SALE-000123"]);

    await user.click(screen.getByTestId("page-next"));
    await waitFor(() => expect(lastRequest().searchParams.get("page")).toBe("2"));

    await waitFor(() =>
      expect(screen.queryByTestId("row-SALE-000123")).not.toBeInTheDocument(),
    );
    const secondPage = screen.getAllByRole("row").slice(1).map((line) => line.getAttribute("data-testid"));
    // The second row of the tie lands on page 2, in the server's order: nothing repeats, nothing
    // is skipped (the client never sorts or slices the merged set itself).
    expect(secondPage).toEqual(["row-RETURN-RET-000046", "row-SALE-000121"]);
    expect(new Set([...firstPage, ...secondPage]).size).toBe(4);
  });

  it("returns to page 1 when a filter changes, and keeps the rest of the filters", async () => {
    const user = userEvent.setup();
    serveRows((url) => (url.searchParams.get("page") === "2" ? PAGE_TWO : PAGE_ONE));
    renderApp({ route: "/sales-manager?page=2&payment=CASH" });

    await screen.findByTestId("ledger");

    await user.click(screen.getByLabelText("State"));
    await user.click(await screen.findByRole("option", { name: "Voided" }));

    await waitFor(() => expect(lastRequest().searchParams.get("state")).toBe("VOIDED"));
    expect(lastRequest().searchParams.get("page")).toBeNull();
    expect(lastRequest().searchParams.get("payment")).toBe("CASH");
  });
});

describe("the filters", () => {
  it("debounces the search box and sends it as digits only (PRD §5, spec §7)", async () => {
    const user = userEvent.setup();
    serveRows(() => PAGE_ONE);
    renderApp({ route: "/sales-manager" });

    await screen.findByTestId("ledger");
    await user.type(screen.getByLabelText("Search a number"), "RET-45");

    await waitFor(() => expect(lastRequest().searchParams.get("q")).toBe("45"));
    expect(screen.getByTestId("chip-q")).toHaveTextContent("Search: RET-45");
  });

  it("narrows by session, payment, type and cashier with the server's own names", async () => {
    const user = userEvent.setup();
    serveRows(() => PAGE_ONE);
    renderApp({ route: "/sales-manager" });

    await screen.findByTestId("ledger");

    await openAdvanced(user);
    await user.click(screen.getByLabelText("Session"));
    await user.click(await screen.findByRole("option", { name: /S-000011/ }));
    await waitFor(() => expect(lastRequest().searchParams.get("session")).toBe("8"));

    await user.click(screen.getByLabelText("Payment"));
    await user.click(await screen.findByRole("option", { name: "On account" }));
    await waitFor(() => expect(lastRequest().searchParams.get("payment")).toBe("ON_ACCOUNT"));

    await user.click(screen.getByLabelText("Type"));
    await user.click(await screen.findByRole("option", { name: "Returns" }));
    await waitFor(() => expect(lastRequest().searchParams.get("type")).toBe("RETURNS"));

    await user.click(screen.getByLabelText("Cashier"));
    await user.click(await screen.findByRole("option", { name: "Mary Manager" }));
    await waitFor(() => expect(lastRequest().searchParams.get("cashier")).toBe("2"));
  });

  it("filters by customer id, or by the walk-in literal (PRD §6)", async () => {
    const user = userEvent.setup();
    serveRows(() => PAGE_ONE);
    renderApp({ route: "/sales-manager" });

    await screen.findByTestId("ledger");

    await openAdvanced(user);
    await user.type(screen.getByLabelText("Customer name"), "ACM");
    await user.click(await screen.findByTestId("customer-hit-4"));
    await waitFor(() => expect(lastRequest().searchParams.get("customer")).toBe("4"));

    await user.click(screen.getByTestId("customer-walk-in"));
    await waitFor(() => expect(lastRequest().searchParams.get("customer")).toBe("WALK_IN"));
  });

  it("keeps the single date and the range mutually exclusive (PRD §6)", async () => {
    const user = userEvent.setup();
    serveRows(() => PAGE_ONE);
    renderApp({ route: "/sales-manager" });

    await screen.findByTestId("ledger");

    // The single date is a daily filter; the range lives behind Advanced.
    fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2026-12-06" } });
    await waitFor(() => expect(lastRequest().searchParams.get("date")).toBe("2026-12-06"));

    await openAdvanced(user);
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-12-01" } });
    await waitFor(() => expect(lastRequest().searchParams.get("date_from")).toBe("2026-12-01"));
    expect(lastRequest().searchParams.get("date")).toBeNull();
    expect(screen.getByTestId("chip-date_from")).toHaveTextContent("From: 1 Dec 2026");
    expect(screen.queryByTestId("chip-date")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-12-06" } });
    await waitFor(() => expect(lastRequest().searchParams.get("date_to")).toBe("2026-12-06"));
    expect(lastRequest().searchParams.get("date_from")).toBe("2026-12-01");
    expect(lastRequest().searchParams.get("date")).toBeNull();
  });

  it("clears every filter at once", async () => {
    const user = userEvent.setup();
    serveRows(() => PAGE_ONE);
    renderApp({ route: "/sales-manager?state=VOIDED&payment=CARD&page=2" });

    await screen.findByTestId("ledger");
    await user.click(screen.getByTestId("clear-all"));

    await waitFor(() => expect(rowRequests.at(-1)?.searchParams.toString()).toBe(""));
    expect(screen.queryByTestId("filter-chips")).not.toBeInTheDocument();
  });
});

describe("the filter tiers", () => {
  it("keeps the five advanced inputs out of the DOM until Advanced is pressed (criterion 15)", async () => {
    const user = userEvent.setup();
    serveRows(() => PAGE_ONE);
    renderApp({ route: "/sales-manager" });

    await screen.findByTestId("ledger");

    // The filters reached for daily are on the row.
    expect(screen.getByLabelText("Search a number")).toBeInTheDocument();
    expect(screen.getByLabelText("Date")).toBeInTheDocument();
    expect(screen.getByLabelText("Payment")).toBeInTheDocument();
    expect(screen.getByLabelText("State")).toBeInTheDocument();
    expect(screen.getByLabelText("Type")).toBeInTheDocument();

    // The rare ones are not rendered at all — absent from the DOM, not hidden with styles.
    for (const label of ["Session", "From", "To", "Customer name", "Cashier"]) {
      expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
    }

    const toggle = screen.getByTestId("advanced-toggle");
    expect(toggle).toHaveTextContent(/^Advanced$/); // no count: nothing is narrowing the list
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    const regionId = toggle.getAttribute("aria-controls");
    expect(regionId).not.toBeNull();

    const requests = rowRequests.length;
    await user.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    // A plain block, not a dialog: `aria-controls` names the region, and tab order walks into it.
    const region = screen.getByTestId("advanced-filters");
    expect(region).toHaveAttribute("id", regionId);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    for (const label of ["Session", "From", "To", "Customer name", "Cashier"]) {
      expect(within(region).getByLabelText(label)).toBeInTheDocument();
    }
    // Presenting the tier is not a filter change: nothing was requested.
    expect(rowRequests).toHaveLength(requests);
  });

  it("opens on the first render when the URL carries an advanced filter (PRD §6)", async () => {
    serveRows(() => PAGE_ONE);

    const session = renderApp({ route: "/sales-manager?session=8" });
    await screen.findByTestId("ledger");

    let toggle = screen.getByTestId("advanced-toggle");
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveTextContent("Advanced (1)");
    expect(screen.getByLabelText("Session")).toBeInTheDocument();
    expect(lastRequest().searchParams.get("session")).toBe("8");

    session.unmount();

    // The range is two of the five, so the button says so and both inputs are there.
    renderApp({ route: "/sales-manager?date_from=2026-12-01&date_to=2026-12-06" });
    await screen.findByTestId("ledger");

    toggle = screen.getByTestId("advanced-toggle");
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveTextContent("Advanced (2)");
    expect(screen.getByLabelText("From")).toHaveValue("2026-12-01");
    expect(screen.getByLabelText("To")).toHaveValue("2026-12-06");
  });

  it("collapsing an applied session filter clears nothing (criterion 15)", async () => {
    const user = userEvent.setup();
    serveRows(() => PAGE_ONE);
    renderApp({ route: "/sales-manager?session=8" });

    await screen.findByTestId("ledger");
    const toggle = screen.getByTestId("advanced-toggle");
    expect(toggle).toHaveTextContent("Advanced (1)");
    await waitFor(() =>
      expect(screen.getByTestId("chip-session")).toHaveTextContent("Session: S-000011"),
    );

    const requests = rowRequests.length;
    await user.click(toggle); // collapse

    await waitFor(() => expect(screen.queryByLabelText("Session")).not.toBeInTheDocument());
    // The URL, the chip, the count and the request are exactly as they were.
    expect(toggle).toHaveTextContent("Advanced (1)");
    expect(screen.getByTestId("chip-session")).toHaveTextContent("Session: S-000011");
    expect(rowRequests).toHaveLength(requests);
    expect(lastRequest().searchParams.get("session")).toBe("8");
    // Only the advanced tier went away; the daily filters stay.
    expect(screen.getByLabelText("Search a number")).toBeInTheDocument();
    expect(screen.getByLabelText("Date")).toBeInTheDocument();

    // Reopening shows the same filter, still applied and still in the URL.
    await user.click(toggle);
    expect(screen.getByLabelText("Session")).toBeInTheDocument();

    // Removing the chip works while the tier is collapsed, and the count goes with it.
    await user.click(toggle);
    await waitFor(() => expect(screen.queryByLabelText("Session")).not.toBeInTheDocument());
    fireEvent.click(within(screen.getByTestId("chip-session")).getByTestId("CancelIcon"));

    await waitFor(() => expect(lastRequest().searchParams.get("session")).toBeNull());
    await waitFor(() => expect(screen.queryByTestId("chip-session")).not.toBeInTheDocument());
    expect(screen.getByTestId("advanced-toggle")).toHaveTextContent(/^Advanced$/);
    expect(screen.queryByLabelText("Session")).not.toBeInTheDocument();
  });
});

describe("the sale drawer", () => {
  it("shows the header, the lines with returned quantities, the tenders and the reversals", async () => {
    server.use(
      http.get(apiUrl("/sales-manager/sales/000123"), () => HttpResponse.json(SALE_DETAIL)),
      http.get(apiUrl("/sales-manager/sales/000123/handoff"), () =>
        HttpResponse.json(HANDOFF_VOID),
      ),
    );
    serveRows(() => page([SALE_ROW]));
    renderApp({ route: "/sales-manager" });

    await screen.findByTestId("ledger");
    await userEvent.setup().click(screen.getByTestId("row-SALE-000123"));

    const drawer = await screen.findByTestId("detail-drawer");
    expect(within(drawer).getByTestId("detail-number")).toHaveTextContent("000123");
    expect(within(drawer).getByTestId("detail-state")).toHaveTextContent("Partially returned");
    expect(within(drawer).getByText("S-000012")).toBeInTheDocument();
    expect(within(drawer).getByText("Walk-in")).toBeInTheDocument();
    // The sale's own time appears in the header and again on its tender line.
    expect(within(drawer).getAllByText("12 Dec 2026, 14:32").length).toBeGreaterThan(0);

    const line = within(drawer).getByTestId("detail-line-BEV-0001");
    expect(within(line).getByText("COFFEE")).toBeInTheDocument();
    expect(within(line).getByText("2")).toBeInTheDocument();
    await waitFor(() => expect(within(line).getByText("$5.00")).toBeInTheDocument());
    // The quantity already back: PRD §2's "qty already returned where any".
    expect(within(drawer).getByTestId("detail-returned-BEV-0001")).toHaveTextContent("1");
    expect(within(drawer).getByTestId("detail-returned-BEV-0002")).toHaveTextContent("—");

    const tender = within(drawer).getByTestId("detail-tender-11");
    expect(within(tender).getByText("CASH")).toBeInTheDocument();
    await waitFor(() => expect(tender).toHaveTextContent("$20.00"));
    expect(tender).toHaveTextContent("Carl Cashier");

    const reversal = within(drawer).getByTestId("detail-reversal-RET-000045");
    expect(reversal).toHaveTextContent("12 Dec 2026, 15:02 by Mary Manager");
    await waitFor(() => expect(reversal).toHaveTextContent("$5.00"));

    // Read-only: the drawer carries no editable control at all (PRD §2, acceptance 13).
    expect(within(drawer).queryAllByRole("textbox")).toHaveLength(0);
    expect(within(drawer).queryAllByRole("spinbutton")).toHaveLength(0);
    expect(within(drawer).queryAllByRole("combobox")).toHaveLength(0);
  });

  it("carries the void record on a voided sale", async () => {
    server.use(
      http.get(apiUrl("/sales-manager/sales/000123"), () => HttpResponse.json(SALE_DETAIL_VOIDED)),
      http.get(apiUrl("/sales-manager/sales/000123/handoff"), () =>
        HttpResponse.json(HANDOFF_CASHIER),
      ),
    );
    serveRows(() => page([row({ state: "VOIDED" })]));
    renderApp({ route: "/sales-manager?sale=000123" });

    const drawer = await screen.findByTestId("detail-drawer");
    expect(await within(drawer).findByTestId("detail-void")).toHaveTextContent("RANG TWICE");
    expect(within(drawer).getByTestId("detail-void")).toHaveTextContent(
      "Voided 12 Dec 2026, 15:20 by Mary Manager",
    );
  });
});

describe("the return drawer", () => {
  it("shows restock flags, refunds, the reason, the operator and the approver (PRD §2)", async () => {
    server.use(
      http.get(apiUrl("/sales-manager/returns/RET-000045"), () => HttpResponse.json(RETURN_DETAIL)),
    );
    serveRows(() => page([RETURN_ROW]));
    renderApp({ route: "/sales-manager" });

    await screen.findByTestId("ledger");
    await userEvent.setup().click(screen.getByTestId("row-RETURN-RET-000045"));

    const drawer = await screen.findByTestId("detail-drawer");
    expect(within(drawer).getByTestId("detail-number")).toHaveTextContent("RET-000045");
    expect(within(drawer).getByText("S-000012")).toBeInTheDocument();
    expect(within(drawer).getByText("DAMAGED ON THE WAY HOME")).toBeInTheDocument();
    // The operator and the approver are the same person here, and both are named.
    expect(within(drawer).getAllByText("Mary Manager")).toHaveLength(2);

    expect(within(drawer).getByTestId("detail-restock-BEV-0001")).toHaveTextContent(
      "Back to stock",
    );
    expect(within(drawer).getByTestId("detail-restock-BEV-0002")).toHaveTextContent(
      "Not restocked",
    );

    const refunds = within(drawer).getByTestId("detail-refunds");
    expect(within(refunds).getByText("CASH")).toBeInTheDocument();
    await waitFor(() => expect(refunds).toHaveTextContent("$4.00"));
    expect(refunds).toHaveTextContent("Customer has no outstanding balance");

    // The return links to the sale it reverses (PRD §1).
    expect(within(drawer).getByTestId("detail-original-sale")).toHaveTextContent("000118");
  });
});

describe("the receipt tab", () => {
  it("renders the same title and void marker the till's receipt screen renders (PRD §3)", async () => {
    server.use(
      http.get(apiUrl("/sales-manager/sales/000123"), () => HttpResponse.json(SALE_DETAIL)),
      http.get(apiUrl("/sales-manager/sales/000123/handoff"), () =>
        HttpResponse.json(HANDOFF_VOID),
      ),
      http.get(apiUrl("/sales-manager/sales/000123/receipt"), () =>
        HttpResponse.json(VOIDED_RECEIPT),
      ),
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(VOIDED_RECEIPT)),
    );
    serveRows(() => page([SALE_ROW]));

    const first = renderApp({ route: "/sales-manager?sale=000123" });
    const drawer = await screen.findByTestId("detail-drawer");
    await userEvent.setup().click(within(drawer).getByRole("tab", { name: "Receipt" }));

    const receipt = await within(drawer).findByTestId("detail-receipt");
    // The drawer and the till render the one `ReceiptDocument`: same title, same marker.
    expect(await within(receipt).findByTestId("receipt-title")).toHaveTextContent("RECEIPT");
    expect(within(receipt).getByTestId("receipt-voided")).toHaveTextContent("RANG TWICE");

    first.unmount();
    renderApp({ route: "/receipt/000123" });
    expect(await screen.findByRole("heading", { level: 1, name: "RECEIPT" })).toBeInTheDocument();
    expect(screen.getByTestId("receipt-voided")).toHaveTextContent("RANG TWICE");

    // Display only: no print, download or email action anywhere (PRD §3).
    expect(screen.queryByRole("button", { name: /print/i })).not.toBeInTheDocument();
  });

  it("prints a mixed sale as RECEIPT + INVOICE under one number", async () => {
    server.use(
      http.get(apiUrl("/sales-manager/sales/000123"), () => HttpResponse.json(SALE_DETAIL)),
      http.get(apiUrl("/sales-manager/sales/000123/handoff"), () =>
        HttpResponse.json(HANDOFF_VOID),
      ),
      http.get(apiUrl("/sales-manager/sales/000123/receipt"), () =>
        HttpResponse.json(MIXED_RECEIPT),
      ),
    );
    serveRows(() => page([SALE_ROW]));
    renderApp({ route: "/sales-manager?sale=000123" });

    const drawer = await screen.findByTestId("detail-drawer");
    await userEvent.setup().click(within(drawer).getByRole("tab", { name: "Receipt" }));

    await waitFor(() =>
      expect(within(drawer).getByTestId("receipt-title")).toHaveTextContent("RECEIPT + INVOICE"),
    );
  });
});

describe("the hand-off", () => {
  it("shows Void to a cashier in the open session and hands off to the till's void mode", async () => {
    const user = userEvent.setup();
    server.use(
      http.get(apiUrl("/sales-manager/sales/000123"), () => HttpResponse.json(SALE_DETAIL)),
      http.get(apiUrl("/sales-manager/sales/000123/handoff"), ({ request }) => {
        const action = new URL(request.url).searchParams.get("action");
        return HttpResponse.json(action === "VOID" ? HANDOFF_VOID : HANDOFF_VOID);
      }),
    );
    serveRows(() => page([SALE_ROW]));
    renderApp({ route: "/sales-manager?sale=000123", session: signedIn(cashier()), withProbe: true });

    const drawer = await screen.findByTestId("detail-drawer");
    expect(await within(drawer).findByTestId("detail-void-action")).toBeInTheDocument();
    // The server's payload carries no Return for a cashier, and the screen renders none — not a
    // disabled button, nothing in the DOM at all (spec §6, acceptance 11).
    expect(within(drawer).queryByTestId("detail-return-action")).not.toBeInTheDocument();
    expect(within(drawer).queryByText(/Return this sale/)).not.toBeInTheDocument();

    await user.click(within(drawer).getByTestId("detail-void-action"));
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/sale?mode=void&sale=000123"),
    );
  });

  it("shows Return to a manager for a posted sale and lands in the till's return mode", async () => {
    const user = userEvent.setup();
    server.use(
      http.get(apiUrl("/sales-manager/sales/000118"), () =>
        HttpResponse.json({ ...SALE_DETAIL, number: "000118", session: { ref: "S-000011", state: "POSTED" } }),
      ),
      http.get(apiUrl("/sales-manager/sales/000118/handoff"), () => HttpResponse.json(HANDOFF_RETURN)),
    );
    serveRows(() => page([POSTED_SALE_ROW]));
    renderApp({ route: "/sales-manager?sale=000118", session: signedIn(manager()), withProbe: true });

    const drawer = await screen.findByTestId("detail-drawer");
    const action = await within(drawer).findByTestId("detail-return-action");
    expect(action).not.toBeDisabled();
    expect(within(drawer).queryByTestId("detail-void-action")).not.toBeInTheDocument();

    await user.click(action);
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/sale?mode=return&sale=000118"),
    );
  });

  it("disables Return with the server's reason when no session is open (PRD §7)", async () => {
    server.use(
      http.get(apiUrl("/sales-manager/sales/000118"), () =>
        HttpResponse.json({ ...SALE_DETAIL, number: "000118", session: { ref: "S-000011", state: "POSTED" } }),
      ),
      http.get(apiUrl("/sales-manager/sales/000118/handoff"), () =>
        HttpResponse.json(HANDOFF_NO_SESSION),
      ),
    );
    serveRows(() => page([POSTED_SALE_ROW]));
    renderApp({ route: "/sales-manager?sale=000118", session: signedIn(manager()) });

    const drawer = await screen.findByTestId("detail-drawer");
    const action = await within(drawer).findByTestId("detail-return-action");
    expect(action).toBeDisabled();
    expect(within(drawer).getByText("Open a trading session to record a return.")).toBeInTheDocument();
  });

  it("names Return when the hand-off answers 409 and re-renders the row (PRD acceptance 12)", async () => {
    const user = userEvent.setup();
    let posted = false;
    serveRows(() => page([posted ? POSTED_SALE_ROW : SALE_ROW]));
    server.use(
      http.get(apiUrl("/sales-manager/sales/000123"), () =>
        HttpResponse.json(
          posted
            ? { ...SALE_DETAIL, session: { ref: "S-000011", state: "POSTED" } }
            : SALE_DETAIL,
        ),
      ),
      http.get(apiUrl("/sales-manager/sales/000123/handoff"), ({ request }) => {
        const action = new URL(request.url).searchParams.get("action");
        if (action === "VOID") {
          // The session posted between the list loading and the click: the till's own sentence.
          posted = true;
          return apiRefusal(409, "use_return", "This sale's session was posted — use Return instead.", {
            sale: "000123",
          });
        }
        return HttpResponse.json(posted ? HANDOFF_RETURN : HANDOFF_VOID);
      }),
    );

    renderApp({ route: "/sales-manager?sale=000123", session: signedIn(manager()) });
    const drawer = await screen.findByTestId("detail-drawer");
    await user.click(await within(drawer).findByTestId("detail-void-action"));

    const conflict = await within(drawer).findByTestId("detail-conflict");
    expect(conflict).toHaveTextContent("This sale's session was posted — use Return instead.");

    // The row re-renders from the server: posted now, and Return is the action it offers.
    await waitFor(() =>
      expect(screen.getByTestId("row-SALE-000118")).toBeInTheDocument(),
    );
    expect(screen.queryByTestId("row-SALE-000123")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(within(drawer).getByTestId("detail-return-action")).toBeInTheDocument(),
    );
  });

  it("omits Return for a cashier on a posted sale, leaving the server the control (spec §6)", async () => {
    server.use(
      http.get(apiUrl("/sales-manager/sales/000118"), () =>
        HttpResponse.json({ ...SALE_DETAIL, number: "000118", session: { ref: "S-000011", state: "POSTED" } }),
      ),
      http.get(apiUrl("/sales-manager/sales/000118/handoff"), () => HttpResponse.json(HANDOFF_CASHIER)),
    );
    serveRows(() => page([POSTED_SALE_ROW]));
    renderApp({ route: "/sales-manager?sale=000118", session: signedIn(cashier()) });

    const drawer = await screen.findByTestId("detail-drawer");
    expect(await within(drawer).findByTestId("detail-no-action")).toHaveTextContent(
      "Returns are recorded by a manager or an admin.",
    );
    expect(within(drawer).queryByTestId("detail-return-action")).not.toBeInTheDocument();
    expect(within(drawer).queryByTestId("detail-void-action")).not.toBeInTheDocument();
  });
});

describe("the keyboard", () => {
  it("focuses the search box on / and opens the focused row on Enter (PRD §UI)", async () => {
    const user = userEvent.setup();
    server.use(
      http.get(apiUrl("/sales-manager/sales/000123"), () => HttpResponse.json(SALE_DETAIL)),
      http.get(apiUrl("/sales-manager/sales/000123/handoff"), () => HttpResponse.json(HANDOFF_VOID)),
    );
    serveRows(() => page([SALE_ROW]));
    renderApp({ route: "/sales-manager" });

    await screen.findByTestId("ledger");
    await user.keyboard("/");
    expect(screen.getByLabelText("Search a number")).toHaveFocus();

    screen.getByTestId("row-SALE-000123").focus();
    await user.keyboard("{ArrowDown}");
    await user.keyboard("{Enter}");

    expect(await screen.findByTestId("detail-drawer")).toBeInTheDocument();
    expect(screen.getByTestId("detail-number")).toHaveTextContent("000123");
  });
});
