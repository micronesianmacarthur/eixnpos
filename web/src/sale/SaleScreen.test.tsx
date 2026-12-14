import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Big from "big.js";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, renderApp, signedIn } from "../test/render";
import { customer, OPEN_SESSION, page, product, receipt, RECEIPT, SALE } from "../test/sales";

/**
 * `/sale` (sales PRD §1-§8, §11; frontend.md §2-§7).
 *
 * The screen is exercised through the real client, the real query layer and the §4 error mapping,
 * with MSW at the network boundary — the seam where a wrong status, a lost idempotency key or a
 * money string turned into a number would show up.
 */

/** The handlers every till render needs: the open session and the category panel's read. */
function serveTill(searchHits: unknown[] = []) {
  server.use(
    http.get(apiUrl("/session/current"), () => HttpResponse.json({ session: OPEN_SESSION })),
    http.get(apiUrl("/categories"), () => HttpResponse.json(page([]))),
    http.get(apiUrl("/sales/search"), () => HttpResponse.json(searchHits)),
  );
}

async function addCoffee(user: ReturnType<typeof userEvent.setup>) {
  await user.type(await screen.findByLabelText("Search products"), "coff");
  // The search is debounced (PRD §3.1): wait for the hit before confirming it with Enter.
  await screen.findByTestId("search-hit-BEV-0001");
  await user.keyboard("{Enter}");
  await screen.findByTestId("cart-line-BEV-0001");
}

describe("the till's session bar", () => {
  it("shows the open session in the shop's own terms", async () => {
    serveTill();
    renderApp({ route: "/sale" });

    expect(await screen.findByTestId("session-ref")).toHaveTextContent("S-000012");
    expect(screen.getByTestId("session-opened-by")).toHaveTextContent("Open 06:12 by Mary Manager");
    expect(screen.getByTestId("session-age")).toHaveTextContent("open for 312 min");
    // The currency arrives with the shop's settings, so the amount settles a tick later.
    await waitFor(() =>
      expect(screen.getByTestId("session-float")).toHaveTextContent("float $200.00"),
    );
  });

  it("with no session, says so, offers Open session and posts the prefilled float", async () => {
    const user = userEvent.setup();
    let posted: unknown = null;
    server.use(
      http.get(apiUrl("/session/current"), () => HttpResponse.json({ session: null })),
      http.get(apiUrl("/close/suggested-float"), () =>
        HttpResponse.json({ suggested_float: "150.00" }),
      ),
      http.post(apiUrl("/session"), async ({ request }) => {
        posted = await request.json();
        return HttpResponse.json({ session: OPEN_SESSION }, { status: 201 });
      }),
      http.get(apiUrl("/categories"), () => HttpResponse.json(page([]))),
    );

    renderApp({ route: "/sale", withProbe: true });

    expect(await screen.findByText("No session open")).toBeInTheDocument();
    expect(
      screen.getByText("The till is closed until a session is open"),
    ).toBeInTheDocument();
    // The session guard is a prompt, never a redirect loop (frontend.md §2).
    expect(screen.getByTestId("location")).toHaveTextContent("/sale");

    await user.click(screen.getByRole("button", { name: "Open session" }));
    const dialog = await screen.findByRole("dialog", { name: "Open trading session" });
    const floatInput = within(dialog).getByLabelText("Opening float");
    await waitFor(() => expect(floatInput).toHaveValue("150.00"));

    await user.click(within(dialog).getByRole("button", { name: "Open session" }));

    await waitFor(() => expect(posted).toEqual({ opening_float: "150.00" }));
    expect(await screen.findByTestId("session-ref")).toHaveTextContent("S-000012");
    expect(screen.queryByText("No session open")).not.toBeInTheDocument();
  });
});

describe("the till's search", () => {
  it("shows nothing for an empty term and never asks the server", async () => {
    let asked = false;
    server.use(
      http.get(apiUrl("/session/current"), () => HttpResponse.json({ session: OPEN_SESSION })),
      http.get(apiUrl("/categories"), () => HttpResponse.json(page([]))),
      http.get(apiUrl("/sales/search"), () => {
        asked = true;
        return HttpResponse.json([]);
      }),
    );

    renderApp({ route: "/sale" });
    await screen.findByTestId("session-ref");

    expect(screen.queryByLabelText("Product results")).not.toBeInTheDocument();
    expect(screen.queryByText("No products match.")).not.toBeInTheDocument();
    expect(asked).toBe(false);
  });

  it("adds the focused hit on Enter, and removal asks first", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    renderApp({ route: "/sale" });

    await addCoffee(user);

    const row = screen.getByTestId("cart-line-BEV-0001");
    expect(within(row).getByText("COFFEE")).toBeInTheDocument();
    expect(within(row).getByLabelText("Quantity for COFFEE")).toHaveValue("1.000");
    expect(within(row).getByTestId("line-total-BEV-0001")).toHaveTextContent("$5.00");
    expect(screen.getByTestId("cart-total")).toHaveTextContent("$5.00");
    // The product joins the recents quick-pick (PRD §3.2).
    expect(screen.getByTestId("recent-BEV-0001")).toHaveTextContent("BEV-0001 COFFEE");
    // The input keeps the operator's focus after an add (PRD §3.1).
    expect(screen.getByLabelText("Search products")).toHaveFocus();

    await user.click(screen.getByRole("button", { name: "Remove COFFEE" }));
    const dialog = await screen.findByRole("dialog", { name: "Remove this line?" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Remove this line?" })).not.toBeInTheDocument(),
    );
    expect(screen.getByTestId("cart-line-BEV-0001")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Remove COFFEE" }));
    const again = await screen.findByRole("dialog", { name: "Remove this line?" });
    await user.click(within(again).getByRole("button", { name: "Remove line" }));

    expect(screen.queryByTestId("cart-line-BEV-0001")).not.toBeInTheDocument();
    expect(screen.getByText(/The cart is empty/)).toBeInTheDocument();
  });

  it("browses a category and adds from it", async () => {
    const user = userEvent.setup();
    serveTill();
    server.use(
      http.get(apiUrl("/categories"), () =>
        HttpResponse.json(page([{ id: 9, name: "BEVERAGES", is_archived: false }])),
      ),
      http.get(apiUrl("/products"), () => HttpResponse.json(page([product()]))),
    );
    renderApp({ route: "/sale" });

    await user.click(await screen.findByRole("button", { name: "BEVERAGES" }));
    await user.click(await screen.findByTestId("category-hit-BEV-0001"));

    expect(await screen.findByTestId("cart-line-BEV-0001")).toBeInTheDocument();
  });

  it("asks a non-stock product for its quantity before opening a line", async () => {
    const user = userEvent.setup();
    serveTill([product({ kind: "NON_STOCK", on_hand_qty: "0.000" })]);
    renderApp({ route: "/sale" });

    await user.type(await screen.findByLabelText("Search products"), "coff");
    await screen.findByTestId("search-hit-BEV-0001");
    await user.keyboard("{Enter}");

    const dialog = await screen.findByRole("dialog", { name: "COFFEE" });
    const qty = within(dialog).getByLabelText("Quantity");
    await user.clear(qty);
    await user.type(qty, "0.750");
    await user.click(within(dialog).getByRole("button", { name: "Add to cart" }));

    const row = await screen.findByTestId("cart-line-BEV-0001");
    expect(within(row).getByLabelText("Quantity for COFFEE")).toHaveValue("0.750");
  });
});

describe("the till's customer", () => {
  it("attaches from the F2 modal and shows the credit hint", async () => {
    const user = userEvent.setup();
    serveTill();
    server.use(
      http.get(apiUrl("/customers/search"), () => HttpResponse.json([customer()])),
    );
    renderApp({ route: "/sale" });
    await screen.findByTestId("session-ref");

    expect(screen.getByTestId("customer-summary")).toHaveTextContent("Walk-in");

    await user.keyboard("{F2}");
    const dialog = await screen.findByRole("dialog", { name: "Attach a customer" });
    await user.type(within(dialog).getByLabelText("Search customers"), "ana");

    await user.click(await screen.findByTestId("customer-hit-4"));

    await waitFor(() =>
      expect(screen.getByTestId("customer-summary")).toHaveTextContent("Customer: ANA KEPA"),
    );
    expect(screen.getByTestId("customer-summary")).toHaveTextContent(
      "credit balance $20.00, $80.00 available",
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Attach a customer" })).not.toBeInTheDocument(),
    );
  });
});

describe("the till's completion", () => {
  it("reuses the intent's idempotency key across a retry, then navigates to the receipt", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    const keys: string[] = [];
    const bodies: unknown[] = [];
    let attempts = 0;
    server.use(
      http.post(apiUrl("/sales/complete"), async ({ request }) => {
        keys.push(request.headers.get("Idempotency-Key") ?? "");
        bodies.push(await request.json());
        attempts += 1;
        if (attempts === 1) {
          return apiRefusal(500, "server_error", "The server fell over.");
        }
        return HttpResponse.json({ sale: SALE, receipt: RECEIPT }, { status: 201 });
      }),
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(RECEIPT)),
    );

    renderApp({ route: "/sale", withProbe: true });
    await addCoffee(user);
    await user.type(screen.getByLabelText("Cash received"), "20.00");

    await user.click(screen.getByRole("button", { name: /Complete sale/ }));
    // The cart survives the failure, and the second attempt is the same intent. The server's own
    // message wins over the §4 table's fallback (frontend.md §4).
    await screen.findByText("The server fell over.");
    expect(screen.getByTestId("cart-line-BEV-0001")).toBeInTheDocument();

    // Ctrl+Enter is the keyboard's complete (PRD §11), and it replays the same key.
    fireEvent.keyDown(window, { key: "Enter", ctrlKey: true });

    // A cash sale stops at the change due dialog before its receipt (PRD §7).
    const change = await screen.findByRole("dialog", { name: "Change due" });
    await user.click(within(change).getByRole("button", { name: "Done" }));

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/receipt/000123"),
    );
    expect(
      await screen.findByRole("heading", { level: 1, name: "RECEIPT" }),
    ).toBeInTheDocument();
    // The cart is cleared: the till's table is gone alongside the screen.
    expect(screen.queryByRole("table", { name: "Sale cart" })).not.toBeInTheDocument();

    expect(keys).toHaveLength(2);
    expect(keys[0]).toBe(keys[1]);
    expect(keys[0]).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,
    );
    expect(bodies[1]).toEqual({
      cart: { customer: null, lines: [{ product_id: 1, qty: "1.000" }] },
      tenders: [{ method: "CASH", amount: "20.00", change_due: "15.00" }],
    });
  });

  it("binds a 422 to the cash input and leaves the cart standing", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    server.use(
      http.post(apiUrl("/sales/complete"), () =>
        apiRefusal(
          422,
          "tender_mismatch",
          "Tenders add up to 5.00, but the sale total is 6.00.",
          { tendered: "5.00", total: "6.00" },
        ),
      ),
    );

    renderApp({ route: "/sale" });
    await addCoffee(user);
    await user.type(screen.getByLabelText("Cash received"), "10.00");
    await user.click(screen.getByRole("button", { name: /Complete sale/ }));

    // The summary sentence is shown once as the screen's alert, and the same sentence is bound to
    // the cash input it belongs to (frontend.md §4, row 422).
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Tenders add up to 5.00, but the sale total is 6.00.",
    );
    const cash = screen.getByLabelText("Cash received");
    expect(cash).toHaveAttribute("aria-invalid", "true");
    await waitFor(() =>
      expect(cash).toHaveAccessibleDescription(
        "Tenders add up to 5.00, but the sale total is 6.00.",
      ),
    );
    // Nothing in the cart was rebuilt to show the refusal (frontend.md §4, row 422).
    expect(screen.getByTestId("cart-line-BEV-0001")).toBeInTheDocument();
    expect(screen.getByTestId("cart-total")).toHaveTextContent("$5.00");
  });
});

describe("leaving the till with a cart", () => {
  it("asks before navigating away and keeps the cart until the leave is confirmed", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    renderApp({ route: "/sale", withProbe: true });
    await addCoffee(user);

    await user.click(screen.getByRole("link", { name: "Dashboard" }));
    const dialog = await screen.findByRole("dialog", { name: "Leave the sale?" });
    expect(screen.getByTestId("location")).toHaveTextContent("/sale");

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Leave the sale?" })).not.toBeInTheDocument(),
    );
    expect(screen.getByTestId("location")).toHaveTextContent("/sale");
    expect(screen.getByTestId("cart-line-BEV-0001")).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: "Dashboard" }));
    const again = await screen.findByRole("dialog", { name: "Leave the sale?" });
    await user.click(within(again).getByRole("button", { name: "Leave" }));

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/dashboard"),
    );
  });
});

describe("the till's keyboard map", () => {
  it("F1 returns to the search, and ? lists the shortcuts", async () => {
    serveTill();
    renderApp({ route: "/sale" });
    await screen.findByTestId("session-ref");
    const search = screen.getByLabelText("Search products");

    search.blur();
    expect(search).not.toHaveFocus();
    fireEvent.keyDown(window, { key: "F1" });
    expect(search).toHaveFocus();

    fireEvent.keyDown(window, { key: "?" });
    const dialog = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    expect(within(dialog).getByText(/Complete the sale/)).toBeInTheDocument();
    expect(within(dialog).getByText("F2")).toBeInTheDocument();
    expect(within(dialog).getByText("F4")).toBeInTheDocument();
    // The help states F3's selection, not just its focus (spec §7's Shortcuts).
    expect(within(dialog).getByText(/selecting its quantity/)).toBeInTheDocument();
    // F5 is the till's Cash received field, listed in PRD §11's order: after F4, before Enter.
    expect(within(dialog).getByText("F5")).toBeInTheDocument();
    expect(within(dialog).getByText(/cash received/i)).toBeInTheDocument();
    const listed = dialog.textContent ?? "";
    expect(listed.indexOf("F4")).toBeLessThan(listed.indexOf("F5"));
    expect(listed.indexOf("F5")).toBeLessThan(listed.indexOf("Enter"));
  });

  it("F3 focuses the first line and Delete asks before removing it", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    renderApp({ route: "/sale" });
    await addCoffee(user);

    fireEvent.keyDown(window, { key: "F3" });
    const qty = screen.getByLabelText("Quantity for COFFEE") as HTMLInputElement;
    expect(qty).toHaveFocus();
    // PRD §11's F3 selects the quantity as it focuses it, so the next keystroke replaces "1.000"
    // rather than appending to it (spec §7's Shortcuts).
    expect(qty.value).toBe("1.000");
    expect(qty.selectionStart).toBe(0);
    expect(qty.selectionEnd).toBe(qty.value.length);

    // Delete inside a text field deletes a character, so the shortcut applies once the field is
    // left (PRD §11's Delete is "remove the focused line", not "remove while editing").
    qty.blur();
    fireEvent.keyDown(window, { key: "Delete" });
    expect(await screen.findByRole("dialog", { name: "Remove this line?" })).toBeInTheDocument();
  });

  it("F3 on an empty cart does nothing and does not throw", async () => {
    serveTill();
    renderApp({ route: "/sale" });
    await screen.findByTestId("session-ref");
    expect(screen.getByText(/The cart is empty/)).toBeInTheDocument();

    expect(() => fireEvent.keyDown(window, { key: "F3" })).not.toThrow();

    // No line to focus, so nothing took focus and the cart still says it is empty.
    expect(screen.queryByLabelText(/^Quantity for /)).not.toBeInTheDocument();
    expect(screen.getByText(/The cart is empty/)).toBeInTheDocument();
  });

  it("F5 focuses Cash received, cancels the browser's reload and opens no panel", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    renderApp({ route: "/sale" });
    await addCoffee(user);

    const cash = screen.getByLabelText("Cash received") as HTMLInputElement;
    cash.blur();
    expect(cash).not.toHaveFocus();

    // F5 is the browser's reload: the shortcut has to cancel it (PRD §11).
    const event = new KeyboardEvent("keydown", { key: "F5", cancelable: true, bubbles: true });
    window.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);

    expect(cash).toHaveFocus();
    // The field takes the amount directly; F5 does not open the tender panel (PRD §11, spec §7).
    expect(screen.queryByRole("dialog", { name: "Tenders" })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("F5 is ignored while a dialog owns the focus", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    renderApp({ route: "/sale" });
    await addCoffee(user);

    const dialog = await openTenders();
    const card = within(dialog).getByLabelText("Card amount");
    await user.click(card);
    expect(card).toHaveFocus();

    fireEvent.keyDown(window, { key: "F5" });

    // A modal owns the focus: F5 neither takes it nor reaches the till behind the panel.
    expect(card).toHaveFocus();
    expect(screen.getByLabelText("Cash received")).not.toHaveFocus();
    expect(screen.getByRole("dialog", { name: "Tenders" })).toBeInTheDocument();

    // The shortcut itself is live — the panel is what suppressed it, not a dead key.
    await user.click(within(dialog).getByRole("button", { name: "Back to cart" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Tenders" })).not.toBeInTheDocument(),
    );
    fireEvent.keyDown(window, { key: "F5" });
    expect(screen.getByLabelText("Cash received")).toHaveFocus();
  });
});

/** Two coffees: the $10.00 sale every tender test splits. */
async function addTwoCoffees(user: ReturnType<typeof userEvent.setup>) {
  await addCoffee(user);
  const qty = screen.getByLabelText("Quantity for COFFEE");
  await user.clear(qty);
  await user.type(qty, "2");
  await user.keyboard("{Enter}");
  await waitFor(() => expect(screen.getByTestId("cart-total")).toHaveTextContent("$10.00"));
}

function openTenders() {
  fireEvent.keyDown(window, { key: "F4" });
  return screen.findByRole("dialog", { name: "Tenders" });
}

/** The server's own settlement rule, applied to the posted body (validation.py's tender check). */
function settledBy(body: { tenders: { amount: string; change_due?: string }[] }): string {
  return body.tenders
    .reduce((sum, tender) => sum.plus(tender.amount).minus(tender.change_due ?? "0.00"), new Big(0))
    .toFixed(2);
}

describe("the till's tender split", () => {
  it("splits a sale across methods and settles the server's figure to the cent", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    let body: { tenders: { amount: string; change_due?: string }[] } | null = null;
    server.use(
      http.post(apiUrl("/sales/complete"), async ({ request }) => {
        body = (await request.json()) as typeof body;
        return HttpResponse.json({ sale: SALE, receipt: RECEIPT }, { status: 201 });
      }),
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(RECEIPT)),
    );

    renderApp({ route: "/sale", withProbe: true });
    await addTwoCoffees(user);

    const dialog = await openTenders();
    await user.type(within(dialog).getByLabelText("Card amount"), "4.00");
    // The amount due updates after every line (PRD §6.2).
    expect(within(dialog).getByTestId("tender-due")).toHaveTextContent("$6.00");
    await user.type(within(dialog).getByLabelText("Cash amount"), "6.00");
    expect(within(dialog).getByTestId("tender-due")).toHaveTextContent("$0.00");
    expect(within(dialog).getByTestId("tender-change")).toHaveTextContent("$0.00");

    await user.click(within(dialog).getByRole("button", { name: /Complete sale/ }));

    await waitFor(() => expect(body).not.toBeNull());
    expect(body!.tenders).toEqual([
      { method: "CASH", amount: "6.00" },
      { method: "CARD", amount: "4.00" },
    ]);
    // The split the till posted settles exactly the total the server's receipt states.
    expect(settledBy(body!)).toBe(RECEIPT.total);
    // A cash line means the acknowledgement comes before the receipt (PRD §7).
    const change = await screen.findByRole("dialog", { name: "Change due" });
    await user.click(within(change).getByRole("button", { name: "Done" }));
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/receipt/000123"),
    );
  });

  it("records change on the cash line only", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    let body: { tenders: { method: string; amount: string; change_due?: string }[] } | null = null;
    server.use(
      http.post(apiUrl("/sales/complete"), async ({ request }) => {
        body = (await request.json()) as typeof body;
        return HttpResponse.json({ sale: SALE, receipt: RECEIPT }, { status: 201 });
      }),
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(RECEIPT)),
    );

    renderApp({ route: "/sale" });
    await addTwoCoffees(user);

    const dialog = await openTenders();
    await user.type(within(dialog).getByLabelText("Card amount"), "4.00");
    await user.type(within(dialog).getByLabelText("Cash amount"), "20.00");
    expect(within(dialog).getByTestId("tender-change")).toHaveTextContent("$14.00");

    await user.click(within(dialog).getByRole("button", { name: /Complete sale/ }));
    await waitFor(() => expect(body).not.toBeNull());

    const card = body!.tenders.find((tender) => tender.method === "CARD");
    const cash = body!.tenders.find((tender) => tender.method === "CASH");
    expect(cash).toEqual({ method: "CASH", amount: "20.00", change_due: "14.00" });
    // No change is ever recorded on a non-cash line (sales PRD §6.1; validation._clean_tender).
    expect(card).toEqual({ method: "CARD", amount: "4.00" });
    expect(Object.keys(card!)).not.toContain("change_due");
    expect(settledBy(body!)).toBe(RECEIPT.total);
  });

  it("takes a cheque from a manager and refuses the line to a cashier", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    let body: { tenders: { method: string; amount: string }[] } | null = null;
    server.use(
      http.post(apiUrl("/sales/complete"), async ({ request }) => {
        body = (await request.json()) as typeof body;
        return HttpResponse.json({ sale: SALE, receipt: RECEIPT }, { status: 201 });
      }),
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(RECEIPT)),
    );

    renderApp({ route: "/sale" });
    await addTwoCoffees(user);

    const dialog = await openTenders();
    const cheque = within(dialog).getByLabelText("Cheque amount");
    expect(cheque).toBeEnabled();
    await user.type(cheque, "10.00");
    await user.click(within(dialog).getByRole("button", { name: /Complete sale/ }));

    await waitFor(() => expect(body).not.toBeNull());
    expect(body!.tenders).toEqual([{ method: "CHEQUE", amount: "10.00" }]);
  });

  it("shows a cashier a cheque line they cannot take", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    renderApp({ route: "/sale", session: signedIn(cashier()) });
    await addTwoCoffees(user);

    const dialog = await openTenders();
    expect(within(dialog).getByLabelText("Cheque amount")).toBeDisabled();
    expect(
      within(dialog).getByText("A cheque is a manager's or admin's to take."),
    ).toBeInTheDocument();
  });

  it("completes a cashier's On Account sale inside the limit with no approval", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    let body:
      | { tenders: { method: string; amount: string }[]; approvals?: unknown[] }
      | null = null;
    server.use(
      http.get(apiUrl("/customers/search"), () => HttpResponse.json([customer()])),
      http.post(apiUrl("/sales/complete"), async ({ request }) => {
        body = (await request.json()) as typeof body;
        return HttpResponse.json({ sale: SALE, receipt: RECEIPT }, { status: 201 });
      }),
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(RECEIPT)),
    );

    // Paying on account is a cashier capability, not a credit override (users PRD §4.1).
    renderApp({ route: "/sale", session: signedIn(cashier()) });
    await addTwoCoffees(user);

    // Attach the credit customer (F2), then split the payment with their account.
    fireEvent.keyDown(window, { key: "F2" });
    const picker = await screen.findByRole("dialog", { name: "Attach a customer" });
    await user.type(within(picker).getByLabelText("Search customers"), "ana");
    await user.click(await screen.findByTestId("customer-hit-4"));

    const dialog = await openTenders();
    expect(
      within(dialog).getByText("ANA KEPA — balance $20.00, $80.00 available"),
    ).toBeInTheDocument();

    const onAccount = within(dialog).getByLabelText("On account amount");
    await user.type(onAccount, "100.00");
    // The ceiling is the available credit, shown inline — it is not an approval prompt.
    expect(
      within(dialog).getByText("Only $80.00 of credit is available."),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: /Complete sale/ })).toBeDisabled();

    await user.clear(onAccount);
    await user.type(onAccount, "10.00");
    await user.click(within(dialog).getByRole("button", { name: /Complete sale/ }));

    await waitFor(() => expect(body).not.toBeNull());
    expect(body!.tenders).toEqual([{ method: "ON_ACCOUNT", amount: "10.00" }]);
    // No manager's PIN stands between a cashier and a credit sale (sales spec §9 S6).
    expect(body).not.toHaveProperty("approvals");
    expect(screen.queryByRole("dialog", { name: /Manager approval/ })).not.toBeInTheDocument();
  });

  it("renders the server's credit refusal inline, never an approval prompt", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    // The client's figure is a hint: the account moves under the loaded customer, so the server's
    // `charge_account` refusal is what decides (customers PRD §2.4).
    server.use(
      http.get(apiUrl("/customers/search"), () => HttpResponse.json([customer()])),
      http.post(apiUrl("/sales/complete"), () =>
        apiRefusal(
          422,
          "credit_limit_exceeded",
          "ANA KEPA has 5.00 of available credit; 10.00 requested.",
          { customer_id: "4", amount: "10.00", available_credit: "5.00" },
        ),
      ),
    );

    renderApp({ route: "/sale", session: signedIn(cashier()) });
    await addTwoCoffees(user);

    fireEvent.keyDown(window, { key: "F2" });
    const picker = await screen.findByRole("dialog", { name: "Attach a customer" });
    await user.type(within(picker).getByLabelText("Search customers"), "ana");
    await user.click(await screen.findByTestId("customer-hit-4"));

    const dialog = await openTenders();
    await user.type(within(dialog).getByLabelText("On account amount"), "10.00");
    await user.click(within(dialog).getByRole("button", { name: /Complete sale/ }));

    expect(
      await screen.findByText("ANA KEPA has 5.00 of available credit; 10.00 requested."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: /Manager approval/ })).not.toBeInTheDocument();
  });
});

describe("the till's approvals", () => {
  it("carries an approved price override into the completion body", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    let body:
      | {
          cart: { lines: { unit_price?: string }[] };
          approvals?: { action: string; approver: string; pin: string; reason: string }[];
        }
      | null = null;
    server.use(
      http.post(apiUrl("/sales/complete"), async ({ request }) => {
        body = (await request.json()) as typeof body;
        return HttpResponse.json({ sale: SALE, receipt: RECEIPT }, { status: 201 });
      }),
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(RECEIPT)),
    );

    renderApp({ route: "/sale", session: signedIn(cashier()) });
    await addCoffee(user);

    await user.click(screen.getByRole("button", { name: "Override the price for COFFEE" }));
    const price = await screen.findByRole("dialog", { name: "Override the price — COFFEE" });
    const priceField = within(price).getByLabelText("New unit price");
    await user.clear(priceField);
    await user.type(priceField, "4.50");
    await user.click(within(price).getByRole("button", { name: "Set price" }));

    await user.click(screen.getByRole("button", { name: /Complete sale/ }));

    // A cashier cannot override alone: the modal asks for the supervisor (users PRD §4.3).
    const approval = await screen.findByRole("dialog", {
      name: "Manager approval — Price override",
    });
    expect(within(approval).getByTestId("approval-summary")).toHaveTextContent(
      "BEV-0001 COFFEE: $5.00 → $4.50",
    );
    await user.type(within(approval).getByLabelText("Supervisor username"), "mary.manager");
    await user.type(within(approval).getByLabelText("PIN"), "1234");
    await user.type(within(approval).getByLabelText("Reason"), "damaged box");
    await user.click(within(approval).getByRole("button", { name: "Approve" }));

    await waitFor(() => expect(body).not.toBeNull());
    expect(body!.cart.lines[0]!.unit_price).toBe("4.50");
    expect(body!.approvals).toEqual([
      {
        action: "PRICE_OVERRIDE",
        approver: "mary.manager",
        pin: "1234",
        reason: "DAMAGED BOX",
      },
    ]);
  });

  it("carries an approved line discount into the completion body", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    let body:
      | {
          cart: { lines: { discount_pct?: string }[] };
          approvals?: { action: string }[];
        }
      | null = null;
    server.use(
      http.post(apiUrl("/sales/complete"), async ({ request }) => {
        body = (await request.json()) as typeof body;
        return HttpResponse.json({ sale: SALE, receipt: RECEIPT }, { status: 201 });
      }),
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(RECEIPT)),
    );

    renderApp({ route: "/sale", session: signedIn(cashier()) });
    await addCoffee(user);

    await user.click(screen.getByRole("combobox"));
    await user.click(await screen.findByRole("option", { name: "Percent" }));
    const value = screen.getByLabelText("Discount value for COFFEE");
    await user.type(value, "10");
    await user.keyboard("{Enter}");

    await user.click(screen.getByRole("button", { name: /Complete sale/ }));
    const approval = await screen.findByRole("dialog", {
      name: "Manager approval — Line discount",
    });
    await user.type(within(approval).getByLabelText("Supervisor username"), "mary.manager");
    await user.type(within(approval).getByLabelText("PIN"), "1234");
    await user.type(within(approval).getByLabelText("Reason"), "loyal customer");
    await user.click(within(approval).getByRole("button", { name: "Approve" }));

    await waitFor(() => expect(body).not.toBeNull());
    expect(body!.cart.lines[0]!.discount_pct).toBe("10.00");
    expect(body!.approvals).toEqual([expect.objectContaining({ action: "LINE_DISCOUNT" })]);
  });

  it("keeps the cart when the supervisor's PIN is refused", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    server.use(
      http.post(apiUrl("/sales/complete"), () =>
        apiRefusal(403, "approver_ineligible", "Username or PIN is incorrect."),
      ),
    );

    renderApp({ route: "/sale", session: signedIn(cashier()) });
    await addCoffee(user);
    await user.click(screen.getByRole("button", { name: "Override the price for COFFEE" }));
    const price = await screen.findByRole("dialog", { name: "Override the price — COFFEE" });
    const priceField = within(price).getByLabelText("New unit price");
    await user.clear(priceField);
    await user.type(priceField, "4.50");
    await user.click(within(price).getByRole("button", { name: "Set price" }));

    await user.click(screen.getByRole("button", { name: /Complete sale/ }));
    let approval = await screen.findByRole("dialog", {
      name: "Manager approval — Price override",
    });
    await user.type(within(approval).getByLabelText("Supervisor username"), "mary.manager");
    await user.type(within(approval).getByLabelText("PIN"), "9999");
    await user.type(within(approval).getByLabelText("Reason"), "damaged box");
    await user.click(within(approval).getByRole("button", { name: "Approve" }));

    // The server refuses the credentials, not the sale: the reason is shown and nothing in the
    // cart is rebuilt (users PRD §4.6, frontend.md §4 row 403).
    expect(await screen.findByText("Username or PIN is incorrect.")).toBeInTheDocument();
    expect(screen.getByTestId("cart-line-BEV-0001")).toBeInTheDocument();
    expect(screen.getByTestId("cart-total")).toHaveTextContent("$4.50");

    // The refused entry is dropped: the next attempt asks again rather than replaying the PIN.
    await user.click(screen.getByRole("button", { name: /Complete sale/ }));
    approval = await screen.findByRole("dialog", { name: "Manager approval — Price override" });
    expect(within(approval).getByLabelText("Supervisor username")).toHaveValue("");
  });
});

describe("the till's change due", () => {
  /** One completed sale answering with the given receipt, and the receipt read behind it. */
  function serveCompletion(answer: typeof RECEIPT) {
    server.use(
      http.post(apiUrl("/sales/complete"), () =>
        HttpResponse.json({ sale: SALE, receipt: answer }, { status: 201 }),
      ),
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(answer)),
    );
  }

  it("stops a cash sale at its change and Enter moves on to the receipt", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    serveCompletion(RECEIPT);

    renderApp({ route: "/sale", withProbe: true });
    await addCoffee(user);
    await user.type(screen.getByLabelText("Cash received"), "20.00");
    await user.click(screen.getByRole("button", { name: /Complete sale/ }));

    const dialog = await screen.findByRole("dialog", { name: "Change due" });
    expect(within(dialog).getByTestId("change-due-amount")).toHaveTextContent("$10.00");
    // The sale is complete but the operator is not: the receipt waits behind the acknowledgement.
    expect(screen.getByTestId("location")).toHaveTextContent("/sale");
    // Done takes focus the moment the dialog opens, which is what makes Enter native (PRD §7).
    expect(within(dialog).getByRole("button", { name: "Done" })).toHaveFocus();

    await user.keyboard("{Enter}");

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/receipt/000123"),
    );
    expect(await screen.findByRole("heading", { level: 1, name: "RECEIPT" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Change due" })).not.toBeInTheDocument();
  });

  it("opens for a cash sale with no change, and Escape closes it", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    // Exact change is a real case: the drawer is checked, not a figure read (PRD §7).
    serveCompletion(
      receipt({
        change_due: "0.00",
        tenders: [{ method: "CASH", label: "Cash", amount: "5.00", change_due: null }],
      }),
    );

    renderApp({ route: "/sale", withProbe: true });
    await addCoffee(user);
    await user.type(screen.getByLabelText("Cash received"), "5.00");
    await user.click(screen.getByRole("button", { name: /Complete sale/ }));

    const dialog = await screen.findByRole("dialog", { name: "Change due" });
    expect(within(dialog).getByTestId("change-due-amount")).toHaveTextContent("$0.00");

    // A click on the backdrop is not an acknowledgement: only Done or Esc closes it (PRD §7).
    fireEvent.click(document.querySelector(".MuiBackdrop-root")!);
    expect(screen.getByRole("dialog", { name: "Change due" })).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/sale");

    await user.keyboard("{Escape}");

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/receipt/000123"),
    );
  });

  it("never shows for a card-only sale, which lands on its receipt at once", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    serveCompletion(
      receipt({
        change_due: "0.00",
        tenders: [{ method: "CARD", label: "Card", amount: "5.00", change_due: null }],
      }),
    );

    renderApp({ route: "/sale", withProbe: true });
    await addCoffee(user);

    const tenders = await openTenders();
    await user.type(within(tenders).getByLabelText("Card amount"), "5.00");
    await user.click(within(tenders).getByRole("button", { name: /Complete sale/ }));

    // No cash, so nothing to acknowledge: the receipt is the first thing after the sale (PRD §7).
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/receipt/000123"),
    );
    expect(screen.queryByRole("dialog", { name: "Change due" })).not.toBeInTheDocument();
    expect(await screen.findByRole("heading", { level: 1, name: "RECEIPT" })).toBeInTheDocument();
  });

  it("ignores a zero-value cash line: no money in the drawer, no dialog", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    // A card sale the server also recorded a `0.00` cash line on. Nothing went in the drawer, so
    // there is nothing to acknowledge (PRD §7: the trigger is a cash tender above zero).
    serveCompletion(
      receipt({
        change_due: "0.00",
        tenders: [
          { method: "CASH", label: "Cash", amount: "0.00", change_due: null },
          { method: "CARD", label: "Card", amount: "5.00", change_due: null },
        ],
      }),
    );

    renderApp({ route: "/sale", withProbe: true });
    await addCoffee(user);

    const tenders = await openTenders();
    await user.type(within(tenders).getByLabelText("Card amount"), "5.00");
    await user.click(within(tenders).getByRole("button", { name: /Complete sale/ }));

    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/receipt/000123"),
    );
    expect(screen.queryByRole("dialog", { name: "Change due" })).not.toBeInTheDocument();
  });

  it("states the server's change, not the settlement the till computed", async () => {
    const user = userEvent.setup();
    serveTill([product()]);
    // The drawer's note and the recorded sale disagree: the modal states what was recorded.
    serveCompletion(
      receipt({
        change_due: "3.75",
        tenders: [{ method: "CASH", label: "Cash", amount: "50.00", change_due: "3.75" }],
      }),
    );

    renderApp({ route: "/sale", withProbe: true });
    await addCoffee(user);
    await user.type(screen.getByLabelText("Cash received"), "50.00");
    // The footer's hint is the client's arithmetic: $50.00 against a $5.00 sale.
    expect(screen.getByTestId("change-due")).toHaveTextContent("$45.00");

    await user.click(screen.getByRole("button", { name: /Complete sale/ }));

    const dialog = await screen.findByRole("dialog", { name: "Change due" });
    const amount = within(dialog).getByTestId("change-due-amount");
    expect(amount).toHaveTextContent("$3.75");
    expect(amount).not.toHaveTextContent("$45.00");
  });
});
