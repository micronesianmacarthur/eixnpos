import Big from "big.js";
import { describe, expect, it } from "vitest";

import { customer } from "../test/sales";
import { EMPTY_TENDERS, onAccountIssue, settleTenders, tenderLines } from "./tender";

/**
 * The tender split's arithmetic (sales PRD §6.1, §6.2; frontend.md §5).
 *
 * These are the figures the panel shows while the operator types. They are hints — the server's
 * `422 tender_mismatch` is the control — but a hint that disagrees with the sale is how an operator
 * hands back the wrong change, so every case asserts exact 2dp strings.
 */

const inputs = (overrides: Partial<typeof EMPTY_TENDERS> = {}) => ({
  ...EMPTY_TENDERS,
  ...overrides,
});

describe("settling a tender split", () => {
  it("splits a sale across methods and leaves nothing due", () => {
    const split = settleTenders("10.00", inputs({ CARD: "4.00", CASH: "6.00" }));

    expect(split.amountDue).toBe("0.00");
    expect(split.changeDue).toBe("0.00");
    expect(split.complete).toBe(true);
    expect(tenderLines(inputs({ CARD: "4.00", CASH: "6.00" }), split)).toEqual([
      { method: "CASH", amount: "6.00" },
      { method: "CARD", amount: "4.00" },
    ]);
  });

  it("gives change to cash only, and only for the part cash over-tendered", () => {
    const cashAndCard = inputs({ CARD: "4.00", CASH: "20.00" });
    const split = settleTenders("10.00", cashAndCard);

    // 4.00 card + 20.00 cash − 10.00 sale = 14.00 back in the operator's hand.
    expect(split.amountDue).toBe("0.00");
    expect(split.changeDue).toBe("14.00");
    expect(tenderLines(cashAndCard, split)).toEqual([
      { method: "CASH", amount: "20.00", change_due: "14.00" },
      { method: "CARD", amount: "4.00" },
    ]);
  });

  it("treats a blank cash field as tendering exactly what is left", () => {
    const blank = inputs({});
    const exact = settleTenders("10.00", blank);
    expect(exact.complete).toBe(true);
    expect(tenderLines(blank, exact)).toEqual([{ method: "CASH", amount: "10.00" }]);

    // A full card payment needs no cash line at all.
    const card = inputs({ CARD: "10.00" });
    const cardOnly = settleTenders("10.00", card);
    expect(cardOnly.complete).toBe(true);
    expect(tenderLines(card, cardOnly)).toEqual([{ method: "CARD", amount: "10.00" }]);
  });

  it("shows the amount due after every line", () => {
    expect(settleTenders("10.00", inputs({ CARD: "4.00" })).amountDue).toBe("6.00");
    expect(settleTenders("10.00", inputs({ CARD: "4.00", CASH: "1.00" })).amountDue).toBe("5.00");
    expect(settleTenders("10.00", inputs({ CARD: "4.00", CASH: "6.00" })).amountDue).toBe("0.00");
  });

  it("refuses a non-cash line that pushes past the sale", () => {
    const over = inputs({ CARD: "11.00" });
    const split = settleTenders("10.00", over);

    expect(split.nonCashExceeds).toBe(true);
    expect(split.complete).toBe(false);
  });

  it("flags an amount that is not a money string rather than reading it as zero", () => {
    const split = settleTenders("10.00", inputs({ CARD: "4,00" }));

    expect(split.invalid).toEqual(["CARD"]);
    expect(split.complete).toBe(false);
  });
});

describe("an On Account tender", () => {
  it("needs a customer with a credit account", () => {
    expect(onAccountIssue(inputs({ ON_ACCOUNT: "5.00" }), null)).toBe("no_customer");
    expect(
      onAccountIssue(inputs({ ON_ACCOUNT: "5.00" }), customer({ credit_enabled: false })),
    ).toBe("no_credit");
  });

  it("is capped by the customer's available credit", () => {
    const ana = customer({ credit_balance: "20.00", available_credit: "80.00" });

    expect(onAccountIssue(inputs({ ON_ACCOUNT: "80.00" }), ana)).toBeNull();
    expect(onAccountIssue(inputs({ ON_ACCOUNT: "80.01" }), ana)).toBe("over_credit");
  });

  it("does not constrain a sale that takes no credit", () => {
    expect(onAccountIssue(inputs({ CASH: "10.00" }), null)).toBeNull();
  });

  it("posts the on-account amount as its own line, with no change", () => {
    const credit = inputs({ ON_ACCOUNT: "5.00" });
    const split = settleTenders("5.00", credit);
    const lines = tenderLines(credit, split);

    expect(lines).toEqual([{ method: "ON_ACCOUNT", amount: "5.00" }]);
    // The split settles to the cent: the sum of amounts minus change equals the sale.
    const applied = lines.reduce(
      (sum, line) => sum.plus(line.amount).minus(line.change_due ?? "0.00"),
      new Big(0),
    );
    expect(applied.toFixed(2)).toBe("5.00");
  });
});
