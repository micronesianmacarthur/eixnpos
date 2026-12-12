import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { cashier, renderApp, signedIn } from "../test/render";
import { apiRefusal, apiUrl, server } from "../test/msw";
import {
  RETURN_PREVIEW,
  RETURN_RECEIPT,
  RETURN_REVERSAL,
} from "../test/sales";

/**
 * Return mode — `/sale?mode=return&sale=<number>` (sales PRD §10; sales-manager §7 hand-off).
 *
 * A return pays money back against a posted sale, so the screen is manager/admin only, requires a
 * reason, and posts a `RET-` document into the session that is open now. The tests hold it to the
 * PRD's own list: the read-only header and the remaining quantities, the restock toggle, the
 * suggested split and its re-allocation, the credit-capped refund note, the two refusals bound to
 * the inputs they are about, and the posted document.
 */

function serveReturn() {
  server.use(
    http.post(apiUrl("/sales/000123/return/preview"), () => HttpResponse.json(RETURN_PREVIEW)),
    http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(RETURN_RECEIPT)),
  );
}

async function openReturn() {
  renderApp({ route: "/sale?mode=return&sale=000123", withProbe: true });
  await screen.findByRole("heading", { level: 1, name: "Return sale 000123" });
  await screen.findByTestId("return-preview");
}

function coffeeRow(): HTMLElement {
  return screen.getByTestId("return-line-BEV-0001");
}

function coffeeQuantity(): HTMLInputElement {
  return screen.getByLabelText("Return quantity for COFFEE") as HTMLInputElement;
}

describe("return mode", () => {
  it("loads the posted sale read-only and shows what is left on every line", async () => {
    serveReturn();
    await openReturn();

    // The original header, read-only: number, date, operator, customer and the sale's session.
    expect(screen.getByTestId("return-sale-number")).toHaveTextContent("000123");
    expect(screen.getByText("11 Dec 2026, 09:41")).toBeInTheDocument();
    expect(screen.getByText("Carl Cashier")).toBeInTheDocument();
    expect(screen.getByText("ANA KEPA")).toBeInTheDocument();
    expect(screen.getByText("Session S-000012")).toBeInTheDocument();
    // A return posts into the session that is open now, not the sale's (PRD §10.2).
    expect(screen.getByText(/posts into S-000013/)).toBeInTheDocument();

    // The untouched line: sold 2, returned 0, remaining 2, quantity 0 by default, restocking.
    const coffee = coffeeRow();
    expect(within(coffee).getByText("COFFEE")).toBeInTheDocument();
    expect(within(coffee).getAllByText("2")).toHaveLength(2);
    expect(within(coffee).getByText("0")).toBeInTheDocument();
    expect(coffeeQuantity().value).toBe("0");
    expect(screen.getByRole("switch", { name: "Return COFFEE to stock" })).toBeChecked();

    // A line with nothing remaining is not selectable: no field, no toggle that does anything.
    const tea = screen.getByTestId("return-line-BEV-0002");
    expect(within(tea).getByText("Nothing left")).toBeInTheDocument();
    expect(screen.queryByLabelText("Return quantity for TEA")).not.toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Return TEA to stock" })).toBeDisabled();

    // Nothing selected, so there is no refund to suggest yet.
    expect(
      within(screen.getByTestId("return-refunds")).getByText(
        "Nothing has been selected to refund yet.",
      ),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByTestId("returned-value")).toHaveTextContent("$0.00"),
    );
  });

  it("refuses a quantity over what remains and posts nothing until something is selected", async () => {
    const user = userEvent.setup();
    serveReturn();
    let received = false;
    server.use(
      http.post(apiUrl("/sales/000123/return"), () => {
        received = true;
        return HttpResponse.json(RETURN_REVERSAL, { status: 201 });
      }),
    );
    await openReturn();

    // Nothing selected yet: the refusal is inline, not a request the server answers.
    await user.click(screen.getByRole("button", { name: /Post return/ }));
    expect(await screen.findByText("Select at least one line to return.")).toBeInTheDocument();
    expect(received).toBe(false);

    // More than the line has left is refused on the field itself (PRD §10.2, §12).
    const quantity = coffeeQuantity();
    await user.clear(quantity);
    await user.type(quantity, "3");
    expect(await screen.findByText("Only 2.000 remains on this line.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Post return/ }));
    expect(received).toBe(false);
  });

  it("suggests the pro-rata split and lets the operator re-allocate it", async () => {
    const user = userEvent.setup();
    serveReturn();
    let posted: Record<string, unknown> | null = null;
    server.use(
      http.post(apiUrl("/sales/000123/return"), async ({ request }) => {
        posted = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(RETURN_REVERSAL, { status: 201 });
      }),
    );
    await openReturn();

    // One of the two coffees: 5.00 of the line's 10.00. The server's 5.71/4.29 shares scale to
    // 2.85/2.15 — each share half-up, the residual cent off the largest (decision S10).
    const quantity = coffeeQuantity();
    await user.clear(quantity);
    await user.type(quantity, "1");

    expect(screen.getByTestId("returned-value")).toHaveTextContent("$5.00");
    const cash = screen.getByLabelText("Refund amount Cash") as HTMLInputElement;
    const onAccount = screen.getByLabelText("Refund amount On account") as HTMLInputElement;
    expect(cash.value).toBe("2.85");
    expect(onAccount.value).toBe("2.15");
    expect(screen.getByTestId("refund-total")).toHaveTextContent("$5.00");
    expect(screen.queryByTestId("refund-difference")).not.toBeInTheDocument();

    // Moving the cash share leaves the split short of the returned value…
    await user.clear(cash);
    await user.type(cash, "2.00");
    expect(screen.getByTestId("refund-total")).toHaveTextContent("$4.15");
    expect(screen.getByTestId("refund-difference")).toBeInTheDocument();

    // …and balancing it out is the operator's allocation, which is what gets posted.
    await user.clear(onAccount);
    await user.type(onAccount, "3.00");
    expect(screen.getByTestId("refund-total")).toHaveTextContent("$5.00");
    expect(screen.queryByTestId("refund-difference")).not.toBeInTheDocument();

    await user.type(screen.getByLabelText("Reason"), "wrong size");
    await user.click(screen.getByRole("button", { name: /Post return/ }));

    await waitFor(() => expect(posted).not.toBeNull());
    expect(posted).toMatchObject({
      lines: [
        { line_id: 1, qty: "1.000", restock: true },
        { line_id: 2, qty: "0.000", restock: true },
      ],
      refunds: [
        { method: "CASH", amount: "2.00" },
        { method: "ON_ACCOUNT", amount: "3.00" },
      ],
      reason: "WRONG SIZE",
    });
  });

  it("posts the restock toggle with every line and omits the refunds it did not touch", async () => {
    const user = userEvent.setup();
    serveReturn();
    let posted: Record<string, unknown> | null = null;
    let key: string | null = null;
    server.use(
      http.post(apiUrl("/sales/000123/return"), async ({ request }) => {
        key = request.headers.get("Idempotency-Key");
        posted = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(RETURN_REVERSAL, { status: 201 });
      }),
    );
    await openReturn();

    const quantity = coffeeQuantity();
    await user.clear(quantity);
    await user.type(quantity, "1");
    // The operator takes the coffee back but does not want it on the shelf (PRD §10.3, §10.5).
    await user.click(screen.getByRole("switch", { name: "Return COFFEE to stock" }));
    expect(screen.getByRole("switch", { name: "Return COFFEE to stock" })).not.toBeChecked();

    await user.type(screen.getByLabelText("Reason"), "damaged on the way home");
    fireEvent.keyDown(window, { key: "Enter", ctrlKey: true });

    await waitFor(() => expect(posted).not.toBeNull());
    expect(posted).toEqual({
      lines: [
        { line_id: 1, qty: "1.000", restock: false },
        { line_id: 2, qty: "0.000", restock: true },
      ],
      reason: "DAMAGED ON THE WAY HOME",
    });
    // The untouched panel means "the server's suggested split", not an empty refund.
    expect(key).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i);
  });

  it("shows the posted RET- document, the credit-capped note, and leaves the mode", async () => {
    const user = userEvent.setup();
    serveReturn();
    server.use(
      http.post(apiUrl("/sales/000123/return"), () =>
        HttpResponse.json(RETURN_REVERSAL, { status: 201 }),
      ),
    );
    await openReturn();

    const quantity = coffeeQuantity();
    await user.clear(quantity);
    await user.type(quantity, "1");

    // The panel says what an on-account reversal can and cannot do (PRD §10.4): a share the
    // customer's balance cannot absorb is paid in cash, with the server's explanation on the row.
    expect(screen.getByTestId("refund-credit")).toHaveTextContent(/excess is forced to cash/);

    await user.type(screen.getByLabelText("Reason"), "damaged on the way home");
    await user.click(screen.getByRole("button", { name: /Post return/ }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Return RET-000045 posted" }),
    ).toBeInTheDocument();
    const posted = screen.getByTestId("return-posted");
    expect(posted).toHaveTextContent("RET-000045");
    expect(posted).toHaveTextContent("S-000013");
    expect(posted).toHaveTextContent("$5.00");
    expect(posted).toHaveTextContent("sale 000123");

    // The lines and their stock, from the document the server wrote.
    const line = screen.getByTestId("posted-line-BEV-0001");
    expect(within(line).getByText("COFFEE")).toBeInTheDocument();
    expect(within(line).getByText("1")).toBeInTheDocument();
    expect(within(line).getByText("Back to stock")).toBeInTheDocument();

    // The on-account share the balance could not absorb came back as cash, with PRD §10.4's
    // own sentence (decision S8).
    expect(screen.getByTestId("return-posted-refunds")).toHaveTextContent("Cash");
    expect(screen.getByTestId("return-posted-refunds")).toHaveTextContent("$4.00");
    expect(screen.getByTestId("return-posted-refunds")).toHaveTextContent("On account");
    expect(screen.getByTestId("refund-note")).toHaveTextContent(
      "Customer has no outstanding balance — this portion is refunded in cash.",
    );
    expect(screen.getByTestId("return-posted-total")).toHaveTextContent("$5.00");
    expect(screen.getByText("Reason: DAMAGED ON THE WAY HOME")).toBeInTheDocument();

    // Still in the mode until the operator leaves it; then back to the sale's row.
    expect(screen.getByTestId("location")).toHaveTextContent("/sale?mode=return&sale=000123");
    await user.click(screen.getByRole("button", { name: /Done/ }));
    expect(screen.getByTestId("location")).toHaveTextContent("/sales-manager?sale=000123");
  });

  it("binds a 409 over_return to the line whose quantity changed under the operator", async () => {
    const user = userEvent.setup();
    serveReturn();
    let attempts = 0;
    server.use(
      http.post(apiUrl("/sales/000123/return"), () => {
        attempts += 1;
        return apiRefusal(
          409,
          "over_return",
          "COFFEE has 1.000 left to return; 2.000 was requested.",
          { line_id: "1", remaining: "1.000", requested: "2.000" },
        );
      }),
    );
    await openReturn();

    const quantity = coffeeQuantity();
    await user.clear(quantity);
    await user.type(quantity, "2");
    await user.type(screen.getByLabelText("Reason"), "damaged on the way home");
    await user.click(screen.getByRole("button", { name: /Post return/ }));

    const message = await within(coffeeRow()).findByText(
      "COFFEE has 1.000 left to return; 2.000 was requested.",
    );
    expect(message).toBeInTheDocument();
    // The field is marked, and the form kept its values (frontend.md §4, §12).
    expect(coffeeQuantity()).toHaveAttribute("aria-invalid", "true");
    expect(coffeeQuantity().value).toBe("2");
    expect(screen.getByLabelText("Reason")).toHaveValue("DAMAGED ON THE WAY HOME");
    // A 409 offers the refresh that re-reads the figures which moved.
    expect(within(screen.getByTestId("return-preview")).getByRole("button", { name: "Refresh" }))
      .toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/sale?mode=return&sale=000123");
    expect(attempts).toBe(1);
  });

  it("binds a 422 refund_mismatch to the refund panel and keeps the allocation", async () => {
    const user = userEvent.setup();
    serveReturn();
    server.use(
      http.post(apiUrl("/sales/000123/return"), () =>
        apiRefusal(
          422,
          "refund_mismatch",
          "Refunds add up to 2.00, but the returned lines are worth 5.00.",
          { refunds: "2.00", returned_value: "5.00" },
        ),
      ),
    );
    await openReturn();

    const quantity = coffeeQuantity();
    await user.clear(quantity);
    await user.type(quantity, "1");
    await user.clear(screen.getByLabelText("Refund amount Cash"));
    await user.type(screen.getByLabelText("Refund amount Cash"), "1.00");
    await user.clear(screen.getByLabelText("Refund amount On account"));
    await user.type(screen.getByLabelText("Refund amount On account"), "1.00");

    await user.type(screen.getByLabelText("Reason"), "damaged on the way home");
    await user.click(screen.getByRole("button", { name: /Post return/ }));

    const panel = screen.getByTestId("return-refunds");
    expect(
      await within(panel).findByText(
        "Refunds add up to 2.00, but the returned lines are worth 5.00.",
      ),
    ).toBeInTheDocument();
    // Both refund fields are marked, and the typed allocation survived the refusal.
    expect(screen.getByLabelText("Refund amount Cash")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Refund amount On account")).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    expect(screen.getByLabelText("Refund amount Cash")).toHaveValue("1.00");
    expect(screen.getByLabelText("Refund amount On account")).toHaveValue("1.00");
    expect(screen.getByTestId("refund-total")).toHaveTextContent("$2.00");
    expect(screen.getByTestId("returned-value")).toHaveTextContent("$5.00");
    expect(screen.getByTestId("location")).toHaveTextContent("/sale?mode=return&sale=000123");
  });

  it("asks before abandoning the mode and posts nothing when the operator cancels", async () => {
    const user = userEvent.setup();
    serveReturn();
    await openReturn();

    fireEvent.keyDown(window, { key: "Escape" });
    let dialog = await screen.findByRole("dialog", { name: "Leave return mode?" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByTestId("location")).toHaveTextContent("/sale?mode=return&sale=000123");

    fireEvent.keyDown(window, { key: "Escape" });
    dialog = await screen.findByRole("dialog", { name: "Leave return mode?" });
    await user.click(within(dialog).getByRole("button", { name: "Leave" }));
    expect(screen.getByTestId("location")).toHaveTextContent("/sales-manager?sale=000123");
  });

  it("opens the shortcut overlay, which covers this mode too", async () => {
    serveReturn();
    await openReturn();

    fireEvent.keyDown(window, { key: "?" });
    const overlay = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    expect(within(overlay).getByText(/post the reversal in void or return mode/)).toBeInTheDocument();
    expect(
      within(overlay).getByText(/leave void or return mode \(with confirmation\)/),
    ).toBeInTheDocument();
  });

  it("shows a cashier the 403 page when they deep-link the mode", async () => {
    // The route guard is the affordance; the server's 403 is the control (frontend.md §2-§3).
    renderApp({
      route: "/sale?mode=return&sale=000123",
      session: signedIn(cashier()),
      withProbe: true,
    });

    expect(
      await screen.findByRole("heading", { level: 1, name: "You are not allowed to do that" }),
    ).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/403");
    expect(screen.queryByRole("heading", { name: /Return sale/ })).not.toBeInTheDocument();
  });
});
