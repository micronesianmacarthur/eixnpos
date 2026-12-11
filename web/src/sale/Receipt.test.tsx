import { screen, within } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { renderApp } from "../test/render";
import { RECEIPT, receipt } from "../test/sales";

/**
 * `/receipt/:number` (sales PRD §8.1; frontend.md §2, §5).
 *
 * The document is the server's payload rendered as text: section by section, from the title down
 * to the tenders, so a field the receipt drops or a money string formatted through a float fails
 * here rather than at the counter.
 */

describe("the receipt screen", () => {
  it("renders the sale's own figures from GET /api/sales/{number}/receipt", async () => {
    server.use(http.get(apiUrl("/sales/000123/receipt"), () => HttpResponse.json(RECEIPT)));

    renderApp({ route: "/receipt/000123" });

    expect(await screen.findByRole("heading", { level: 1, name: "RECEIPT" })).toBeInTheDocument();
    expect(screen.getByTestId("receipt-business")).toHaveTextContent("The Shop");
    expect(screen.getByTestId("receipt-number")).toHaveTextContent("000123");
    expect(screen.getByText("S-000012")).toBeInTheDocument();
    expect(screen.getByText("Carl Cashier")).toBeInTheDocument();
    expect(screen.getByText("Walk-in")).toBeInTheDocument();
    expect(screen.getByText("11 Dec 2026, 09:41")).toBeInTheDocument();

    const line = screen.getByTestId("receipt-line-BEV-0001");
    expect(within(line).getByText("COFFEE")).toBeInTheDocument();
    expect(within(line).getByText("2")).toBeInTheDocument();
    expect(within(line).getByText("$5.00")).toBeInTheDocument();
    expect(within(line).getByText("$10.00")).toBeInTheDocument();

    expect(screen.getByText("Subtotal").parentElement).toHaveTextContent("$8.93");
    expect(screen.getByText("Tax included").parentElement).toHaveTextContent("$1.07");
    expect(screen.getByText("Discounts").parentElement).toHaveTextContent("$0.00");
    expect(screen.getByTestId("receipt-total")).toHaveTextContent("$10.00");

    const tenders = screen.getByTestId("receipt-tenders");
    expect(within(tenders).getByText("Cash")).toBeInTheDocument();
    expect(within(tenders).getByText(/\$20\.00/)).toHaveTextContent("change $10.00");
  });

  it("prints a mixed sale as RECEIPT + INVOICE under the same number", async () => {
    server.use(
      http.get(apiUrl("/sales/000123/receipt"), () =>
        HttpResponse.json(
          receipt({
            title: "INVOICE",
            documents: [
              { title: "RECEIPT", total: "8.00" },
              { title: "INVOICE", total: "2.00" },
            ],
          }),
        ),
      ),
    );

    renderApp({ route: "/receipt/000123" });

    // Money taken and credit charged print as two documents under one sale number (PRD §8.1).
    expect(
      await screen.findByRole("heading", { level: 1, name: "RECEIPT + INVOICE" }),
    ).toBeInTheDocument();
    expect(screen.getByTestId("receipt-number")).toHaveTextContent("000123");
    expect(screen.getByTestId("receipt-document-RECEIPT")).toHaveTextContent("$8.00");
    expect(screen.getByTestId("receipt-document-INVOICE")).toHaveTextContent("$2.00");
  });

  it("shows the screen's empty state for a number no sale carries", async () => {
    server.use(
      http.get(apiUrl("/sales/999999/receipt"), () =>
        apiRefusal(404, "not_found", "Not found."),
      ),
    );

    renderApp({ route: "/receipt/999999" });

    expect(
      await screen.findByRole("heading", { level: 1, name: "Receipt not found" }),
    ).toBeInTheDocument();
    expect(screen.getByText("No sale carries that number.")).toBeInTheDocument();
  });
});
