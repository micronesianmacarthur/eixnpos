/**
 * Return mode's arithmetic and payload (PRD §10.2-§10.4; sales spec §5, decisions S9-S10).
 *
 * These are the figures the screen shows and the body it posts — hints, because the server
 * re-reads every quantity under its locks and re-splits the refunds. The tests hold them to the
 * spec's rounding rules: a split sums to what it splits, each share rounds half-up, and the
 * residual cent goes to the largest share (the first tender wins a tie).
 */

import { describe, expect, it } from "vitest";

import type { ReturnLinePreview, ReturnPreview } from "./api";
import {
  defaultQuantities,
  defaultRestock,
  hasSelection,
  lineValue,
  quantityIssue,
  refundInputsOf,
  refundTotal,
  refundsToPost,
  returnPayload,
  returnedValue,
  splitRefund,
} from "./return";

function line(overrides: Partial<ReturnLinePreview> = {}): ReturnLinePreview {
  return {
    line_id: 1,
    product_id: 1,
    sku: "BEV-0001",
    name: "COFFEE",
    qty_sold: "2.000",
    qty_returned: "0.000",
    qty_remaining: "2.000",
    unit_price: "5.00",
    unit_cost: "2.50",
    remaining_value: "10.00",
    ...overrides,
  };
}

const PREVIEW: ReturnPreview = {
  sale_id: 1,
  sale_reference: "000123",
  session_id: 8,
  session_reference: "S-000013",
  lines: [line(), line({ line_id: 2, sku: "BEV-0002", name: "TEA", qty_remaining: "0.000" })],
  returnable_value: "10.00",
  suggested_refunds: [
    { method: "CASH", amount: "6.00" },
    { method: "ON_ACCOUNT", amount: "4.00" },
  ],
};

describe("return quantities", () => {
  it("starts every line at zero and restocking", () => {
    expect(defaultQuantities(PREVIEW.lines)).toEqual({ 1: "0", 2: "0" });
    expect(defaultRestock(PREVIEW.lines)).toEqual({ 1: true, 2: true });
    expect(hasSelection(PREVIEW.lines, defaultQuantities(PREVIEW.lines))).toBe(false);
  });

  it("accepts zero and refuses more than the line has left", () => {
    expect(quantityIssue(line(), "0")).toBeNull();
    expect(quantityIssue(line(), "2")).toBeNull();
    expect(quantityIssue(line(), "3")).toBe("Only 2.000 remains on this line.");
    expect(quantityIssue(line(), "-1")).toBe("Enter a quantity of zero or more.");
    expect(quantityIssue(line(), "two")).toBe("Enter a quantity like 2 or 2.5.");
  });
});

describe("returned value", () => {
  it("pro-rates a partial quantity and takes the whole line at its remaining value", () => {
    expect(lineValue(line(), "1")).toBe("5.00");
    expect(lineValue(line(), "2")).toBe("10.00");
    expect(lineValue(line(), "0")).toBe("0.00");
    expect(lineValue(line({ qty_remaining: "0.000", remaining_value: "0.00" }), "1")).toBe("0.00");
  });

  it("adds the lines into the running figure", () => {
    expect(returnedValue(PREVIEW.lines, { 1: "1", 2: "0" })).toBe("5.00");
    expect(returnedValue(PREVIEW.lines, { 1: "2", 2: "0" })).toBe("10.00");
  });
});

describe("refund split", () => {
  it("mirrors the suggested shares to the value being returned", () => {
    const split = splitRefund(
      [
        { method: "CASH", amount: "6.00" },
        { method: "ON_ACCOUNT", amount: "4.00" },
      ],
      "5.00",
    );
    expect(split).toEqual([
      { method: "CASH", amount: "3.00" },
      { method: "ON_ACCOUNT", amount: "2.00" },
    ]);
  });

  it("rounds each share half-up and gives the residual to the largest (first on a tie)", () => {
    const split = splitRefund(
      [
        { method: "CASH", amount: "1.00" },
        { method: "CARD", amount: "1.00" },
        { method: "ON_ACCOUNT", amount: "1.00" },
      ],
      "10.00",
    );
    expect(split).toEqual([
      { method: "CASH", amount: "3.34" },
      { method: "CARD", amount: "3.33" },
      { method: "ON_ACCOUNT", amount: "3.33" },
    ]);
  });

  it("writes no refund line for a share that rounds to nothing", () => {
    expect(
      splitRefund(
        [
          { method: "CASH", amount: "10.00" },
          { method: "CARD", amount: "0.00" },
        ],
        "5.00",
      ),
    ).toEqual([{ method: "CASH", amount: "5.00" }]);
    expect(splitRefund([], "5.00")).toEqual([]);
    expect(splitRefund([{ method: "CASH", amount: "6.00" }], "0.00")).toEqual([]);
  });
});

describe("refund panel", () => {
  it("adds the typed amounts and ignores a blank or junk row", () => {
    expect(refundTotal({ CASH: "1.50", ON_ACCOUNT: "2.50" })).toBe("4.00");
    expect(refundTotal({ CASH: "1.50", ON_ACCOUNT: "" })).toBe("1.50");
    expect(refundTotal({ CASH: "nope" })).toBe("0.00");
  });

  it("turns the suggestion into inputs and only posts once re-allocated", () => {
    expect(refundInputsOf([{ method: "CASH", amount: "6.00" }])).toEqual({ CASH: "6.00" });
    // Untouched, the body omits `refunds` and the server applies its own split (spec §5 step 4).
    expect(refundsToPost({ CASH: "6.00" }, false)).toBeNull();
    expect(
      refundsToPost({ CASH: "2.00", ON_ACCOUNT: "3.00", CHEQUE: "" }, true),
    ).toEqual([
      { method: "CASH", amount: "2.00" },
      { method: "ON_ACCOUNT", amount: "3.00" },
    ]);
  });
});

describe("return payload", () => {
  it("carries every line with its 3dp quantity and its restock toggle", () => {
    const body = returnPayload(PREVIEW, { 1: "1" }, { 1: false }, null, "DAMAGED");
    expect(body).toEqual({
      lines: [
        { line_id: 1, qty: "1.000", restock: false },
        { line_id: 2, qty: "0.000", restock: true },
      ],
      reason: "DAMAGED",
    });
    expect(body).not.toHaveProperty("refunds");
  });

  it("sends the operator's refunds when they re-allocated", () => {
    const body = returnPayload(
      PREVIEW,
      { 1: "2" },
      {},
      [{ method: "CASH", amount: "5.00" }],
      "DAMAGED",
    );
    expect(body.refunds).toEqual([{ method: "CASH", amount: "5.00" }]);
    expect(body.lines[0]).toEqual({ line_id: 1, qty: "2.000", restock: true });
  });
});
