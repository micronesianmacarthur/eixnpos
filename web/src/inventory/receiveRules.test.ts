import { describe, expect, it } from "vitest";

import { STOCKED, product } from "../test/inventory";
import {
  buildReceiving,
  emptyHeader,
  headerIssues,
  isBlankLine,
  lineIssues,
  linePayload,
  newLine,
  totalCostHint,
  type ReceiveHeader,
  type ReceiveLine,
} from "./receiveRules";

/**
 * The receive form's rules (PRD §2.3-§2.8). The payload shape is the server's `_clean_line`
 * vocabulary: an existing-product line or a new one, never both; the owner's amount goes out as
 * typed so the server can cap it; and a `lines[i].<field>` refusal maps back to the client id that
 * row was submitted from.
 */

function line(overrides: Partial<ReceiveLine> = {}): ReceiveLine {
  return { ...newLine(), ...overrides };
}

const HEADER: ReceiveHeader = { ...emptyHeader(), supplier: 4 };

describe("the receiving payload", () => {
  it("drops fully blank rows and remembers the client ids in submission order", () => {
    const first = line({ product: STOCKED, qty: "2", unit_cost: "1.20", retail_price: "2.00" });
    const blank = line();
    const last = line({ mode: "new", name: "frozen peas", qty: "1", unit_cost: "3.00", retail_price: "4.00" });

    const submission = buildReceiving(HEADER, [first, blank, last]);

    expect(submission?.submitted).toEqual([first.key, last.key]);
    expect(submission?.payload.lines).toHaveLength(2);
    expect(isBlankLine(blank)).toBe(true);
  });

  it("sends an existing-product line with its product and no category", () => {
    const row = line({ product: STOCKED, qty: "2.1", unit_cost: "1.2", retail_price: "2" });

    expect(linePayload(row)).toEqual({
      product: 42,
      qty: "2.100",
      unit_cost: "1.20",
      retail_price: "2.00",
      update_master: true,
    });
  });

  it("normalises a line's amounts to 2dp, an omitted leading zero included", () => {
    // base.md "Money conventions": `.10` is `0.10` and the wire carries the canonical form.
    const row = line({ product: STOCKED, qty: "1", unit_cost: ".10", retail_price: ".1" });

    expect(linePayload(row)).toMatchObject({ unit_cost: "0.10", retail_price: "0.10" });
  });

  it("sends a new-product line with its name and category, and establishes the master", () => {
    const row = line({
      mode: "new",
      name: " frozen peas ",
      category: "3",
      qty: "1",
      unit_cost: "3.00",
      retail_price: "4.50",
      min_stock_level: "6",
    });

    expect(linePayload(row)).toEqual({
      name: "frozen peas",
      category: 3,
      qty: "1.000",
      unit_cost: "3.00",
      retail_price: "4.50",
      update_master: true,
      min_stock_level: "6",
    });
  });

  it("omits a blank minimum so an untouched one is not cleared", () => {
    const row = line({ product: STOCKED, qty: "1", unit_cost: "1.00", retail_price: "2.00" });
    expect(linePayload(row)).not.toHaveProperty("min_stock_level");
  });

  it("carries the Update master tick as the operator left it", () => {
    const ticked = line({ product: STOCKED, qty: "1", unit_cost: "1.00", retail_price: "2.00" });
    const unticked = { ...ticked, update_master: false };

    expect(linePayload(ticked).update_master).toBe(true);
    expect(linePayload(unticked).update_master).toBe(false);
  });

  it("sends the owner's amount exactly as typed — the cap is the server's rule", () => {
    const row = line({ product: STOCKED, qty: "1", unit_cost: "1.00", retail_price: "2.00" });
    const header: ReceiveHeader = {
      ...HEADER,
      owner_funded: true,
      owner_amount: "999.00",
    };

    expect(buildReceiving(header, [row])?.payload.owner_contribution_amount).toBe("999.00");
    expect(
      buildReceiving({ ...header, owner_funded: false }, [row])?.payload,
    ).not.toHaveProperty("owner_contribution_amount");
  });

  it("answers null when every row is blank — there is nothing to post", () => {
    expect(buildReceiving(HEADER, [line(), line()])).toBeNull();
  });

  it("renders the display-only total at 2dp and skips a row that is not yet numbers", () => {
    const rows = [
      line({ product: STOCKED, qty: "2", unit_cost: "1.20" }),
      line({ product: STOCKED, qty: "3", unit_cost: "0.10" }),
      line({ product: STOCKED, qty: "abc", unit_cost: "1.00" }),
    ];

    expect(totalCostHint(rows)).toBe("2.70");
    expect(totalCostHint([])).toBe("0.00");
  });
});

describe("the refusals", () => {
  it("maps lines[i].<field> back to the client id that was submitted at that position", () => {
    const first = line({ product: STOCKED });
    const second = line({ mode: "new", name: "peas" });

    const issues = lineIssues(
      {
        "lines[1].qty": "Enter a quantity greater than zero.",
        "lines[0]": "Choose a product or enter a new one.",
        "lines[9].qty": "a position nobody sent",
      },
      [first.key, second.key],
    );

    expect(issues).toEqual([
      { key: second.key, field: "qty", message: "Enter a quantity greater than zero." },
      { key: first.key, field: "", message: "Choose a product or enter a new one." },
    ]);
  });

  it("binds the header's fields and lifts a `lines` refusal to the form", () => {
    const answered = headerIssues({
      supplier: "Select an active supplier.",
      supplier_ref: "Reference must be 100 characters or fewer.",
      owner_contribution_amount: "The contribution cannot exceed the receiving total of 38.40.",
      lines: "Add at least one line.",
      "lines[0].qty": "ignored here",
    });

    expect(answered.header).toEqual({
      supplier: "Select an active supplier.",
      supplier_ref: "Reference must be 100 characters or fewer.",
      owner_contribution_amount: "The contribution cannot exceed the receiving total of 38.40.",
    });
    expect(answered.form).toBe("Add at least one line.");
  });

  it("leaves a field the server did not name clean", () => {
    expect(headerIssues({}).header).toEqual({});
    expect(headerIssues({}).form).toBeNull();
  });
});

describe("a row's modes", () => {
  it("starts as an existing-product line with a fresh client id, quantity blank", () => {
    const first = newLine(product({ id: 90, sku: "fro-0090", name: "FROZEN PEAS" }));

    expect(first.product?.id).toBe(90);
    expect(first.qty).toBe("");
    expect(first.update_master).toBe(true);
    expect(newLine().key).not.toBe(first.key);
  });
});
