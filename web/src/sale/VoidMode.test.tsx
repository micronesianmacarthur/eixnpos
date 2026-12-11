import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { renderApp } from "../test/render";
import {
  CREDIT_RECEIPT,
  HANDOFF_VOID,
  RECEIPT,
  VOID_REVERSAL,
  VOIDED_RECEIPT,
} from "../test/sales";

/**
 * Void mode — `/sale?mode=void&sale=<number>` (sales PRD §9; sales-manager §7).
 *
 * The mode is entered from Sales manager's hand-off, loads the sale read-only with its reversal
 * preview, requires a reason and posts `POST /api/sales/{number}/void` with an idempotency key.
 * The tests hold the screen to the PRD's own list: the header and lines read-only, the tenders
 * that will be reversed, the stock that returns, the credit that is released, the reason the
 * server records, and Esc asking first.
 */

function serveVoid({ voided = false } = {}) {
  server.use(
    http.get(apiUrl("/sales-manager/sales/000123/handoff"), ({ request }) => {
      // The screen re-validates on load with the action it is about to take (sales-manager §5.5).
      expect(new URL(request.url).searchParams.get("action")).toBe("VOID");
      return HttpResponse.json(HANDOFF_VOID);
    }),
    http.get(apiUrl("/sales/000123/receipt"), () =>
      HttpResponse.json(voided ? VOIDED_RECEIPT : CREDIT_RECEIPT),
    ),
  );
}

describe("void mode", () => {
  it("loads the sale read-only with its reversal preview", async () => {
    serveVoid();
    renderApp({ route: "/sale?mode=void&sale=000123", withProbe: true });

    expect(
      await screen.findByRole("heading", { level: 1, name: "Void sale 000123" }),
    ).toBeInTheDocument();
    // The sale itself is the receipt payload, read back read-only.
    await screen.findByTestId("void-preview");
    // Nothing to sell with: the cart is not on screen, so no new sale can be rung under it.
    expect(screen.queryByRole("table", { name: "Sale cart" })).not.toBeInTheDocument();
    expect(screen.getByTestId("void-sale-number")).toHaveTextContent("000123");
    expect(screen.getByText(/S-000012/)).toBeInTheDocument();
    expect(screen.getByText(/Carl Cashier/)).toBeInTheDocument();

    // The stock that goes back to the shelves, with the quantity sold.
    const line = await screen.findByTestId("void-line-BEV-0001");
    expect(within(line).getByText("COFFEE")).toBeInTheDocument();
    expect(within(line).getByText("2")).toBeInTheDocument();

    // The tenders that are reversed, and the credit that is released.
    const tenders = screen.getByTestId("void-tenders");
    expect(within(tenders).getByText("Cash")).toBeInTheDocument();
    expect(within(tenders).getByText("On account")).toBeInTheDocument();
    expect(screen.getByTestId("void-refund-total")).toHaveTextContent("$15.00");
    expect(screen.getByTestId("void-credit")).toHaveTextContent("Credit released: $5.00");
    expect(screen.getByTestId("void-credit")).toHaveTextContent("ANA KEPA");
  });

  it("requires a reason and posts it with an idempotency key", async () => {
    const user = userEvent.setup();
    serveVoid();
    let posted: { reason: string } | null = null;
    let key: string | null = null;
    let received = false;
    server.use(
      http.post(apiUrl("/sales/000123/void"), async ({ request }) => {
        key = request.headers.get("Idempotency-Key");
        posted = (await request.json()) as typeof posted;
        received = true;
        return HttpResponse.json(VOID_REVERSAL, { status: 201 });
      }),
      // After the void, the till's receipt read carries the marker (PRD §9.4).
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(VOIDED_RECEIPT)),
    );

    renderApp({ route: "/sale?mode=void&sale=000123", withProbe: true });
    await screen.findByLabelText("Reason");

    // The reason is required, and the refusal is inline rather than a request the server answers.
    await user.click(screen.getByRole("button", { name: /Void this sale/ }));
    expect(await screen.findByText("A reason is required.")).toBeInTheDocument();
    expect(received).toBe(false);

    await user.type(screen.getByLabelText("Reason"), "rang twice");
    // Ctrl+Enter posts the reversal in the till's shared map (PRD §11).
    fireEvent.keyDown(window, { key: "Enter", ctrlKey: true });

    await waitFor(() => expect(posted).not.toBeNull());
    expect(posted).toEqual({ reason: "RANG TWICE" });
    expect(key).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i);

    // Success leaves the mode for the receipt, which shows the voided state.
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/receipt/000123"),
    );
    expect(await screen.findByTestId("receipt-voided")).toHaveTextContent(
      "Voided 11 Dec 2026, 09:55 by Mary Manager — RANG TWICE",
    );
  });

  it("asks before abandoning the mode on Esc", async () => {
    const user = userEvent.setup();
    serveVoid();
    renderApp({ route: "/sale?mode=void&sale=000123", withProbe: true });
    await screen.findByRole("heading", { level: 1, name: "Void sale 000123" });

    fireEvent.keyDown(window, { key: "Escape" });
    const dialog = await screen.findByRole("dialog", { name: "Leave void mode?" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Leave void mode?" })).not.toBeInTheDocument(),
    );
    expect(screen.getByTestId("location")).toHaveTextContent("/sale?mode=void&sale=000123");

    fireEvent.keyDown(window, { key: "Escape" });
    const again = await screen.findByRole("dialog", { name: "Leave void mode?" });
    await user.click(within(again).getByRole("button", { name: "Leave" }));
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/sales-manager?sale=000123"),
    );
  });

  it("shows the server's refusal when the session was posted under the hand-off", async () => {
    server.use(
      http.get(apiUrl("/sales-manager/sales/000123/handoff"), () =>
        apiRefusal(409, "use_return", "This sale's session was posted — use Return instead."),
      ),
      http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(RECEIPT)),
    );

    renderApp({ route: "/sale?mode=void&sale=000123" });

    expect(
      await screen.findByText("This sale's session was posted — use Return instead."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeInTheDocument();
  });
});
