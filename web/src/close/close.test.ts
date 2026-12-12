import { describe, expect, it } from "vitest";

import {
  CLOSE_ATTEMPT_COUNTED,
  CLOSE_ATTEMPT_RECOUNTED_NEW_COUNT,
  CLOSE_ATTEMPT_REMOVED,
  CLOSE_DENOMINATIONS,
} from "../test/close";
import {
  absoluteMoney,
  coinsFirst,
  countedTotal,
  differenceText,
  keepFloatIssue,
  keptTotal,
  parseCount,
  proposeRemoval,
  proposalPrefill,
  quantitiesFrom,
  quantityText,
  removalPrefill,
  removalTarget,
  removedTotal,
  rowAmount,
  submitQuantities,
  quantitiesValid,
} from "./close";

/**
 * The count sheet's arithmetic (PRD §2-§3). Every figure here is a display hint — the server
 * recomputes it — so the tests pin the arithmetic and the ordering, not any authority.
 */
describe("the count sheet", () => {
  const rows = coinsFirst(CLOSE_DENOMINATIONS);

  it("lists coins before bills, each in display order (PRD §2)", () => {
    expect(rows.map((row) => row.label)).toEqual([
      "1¢",
      "5¢",
      "10¢",
      "25¢",
      "$1",
      "$5",
      "$10",
      "$20",
      "$50",
      "$100",
    ]);
    // The sort is by kind first even when the payload interleaves them.
    const shuffled = coinsFirst([...CLOSE_DENOMINATIONS].reverse());
    expect(shuffled[0]?.kind).toBe("COIN");
    expect(shuffled.at(-1)?.label).toBe("$100");
  });

  it("reads whole numbered quantities and treats an empty field as zero (PRD §2)", () => {
    expect(parseCount("")).toBe(0);
    expect(parseCount("0")).toBe(0);
    expect(parseCount(" 12 ")).toBe(12);
    expect(parseCount("-1")).toBeNull();
    expect(parseCount("1.5")).toBeNull();
    expect(parseCount("5¢")).toBeNull();
  });

  it("totals the counted sheet from the denomination values, never from the opening float", () => {
    const counted = quantitiesFrom(CLOSE_ATTEMPT_COUNTED.counted);
    expect(rowAmount(rows[9]!, "15")).toBe("1500.00");
    expect(countedTotal(rows, counted)).toBe("1842.10");
    expect(countedTotal(rows, {})).toBe("0.00");
    // An empty drawer is a valid, checkable fact (PRD §2).
    expect(quantitiesValid(rows, {})).toBe(true);
    expect(quantitiesValid(rows, { 10: "1.5" })).toBe(false);
  });

  it("sends the non-zero lines only, as whole numbers", () => {
    expect(submitQuantities(rows, { 10: "15", 8: "12", 6: "0", 3: "" })).toEqual({
      10: 15,
      8: 12,
    });
  });

  it("computes the removal target, the removal total and the kept float (PRD §3)", () => {
    expect(removalTarget("1842.10", "200.00")).toBe("1642.10");
    expect(removedTotal(rows, { 10: "15", 8: "7", 5: "2", 3: "1" })).toBe("1642.10");
    expect(keptTotal("1842.10", "1642.10")).toBe("200.00");
    expect(removalTarget("1842.10", "300.00")).toBe("1542.10");
  });

  it("proposes the removal largest denomination first (PRD §3)", () => {
    const counted = quantitiesFrom(CLOSE_ATTEMPT_COUNTED.counted);
    expect(proposeRemoval(rows, counted, "1642.10")).toEqual({
      10: "15",
      8: "7",
      5: "2",
      3: "1",
    });
    // Raising the kept float by 100.00 drops two twenties from the proposal, not five ones.
    expect(proposeRemoval(rows, counted, "1542.10")).toEqual({
      10: "15",
      8: "2",
      5: "2",
      3: "1",
    });
    // Nothing to remove proposes nothing.
    expect(proposeRemoval(rows, counted, "0.00")).toEqual({});
  });

  it("resumes the operator's saved removal before proposing a fresh one (PRD §8)", () => {
    expect(removalPrefill(CLOSE_ATTEMPT_REMOVED, rows)).toEqual(quantitiesFrom({ "10": 15, "8": 7, "5": 2, "3": 1 }));
    // A saved count with no removal yet takes the server's proposal.
    expect(removalPrefill(CLOSE_ATTEMPT_COUNTED, rows)).toEqual(
      quantitiesFrom({ "10": 15, "8": 7, "5": 2, "3": 1 }),
    );
    // A proposal line the sheet does not know about cannot be rendered.
    const orphan = {
      ...CLOSE_ATTEMPT_COUNTED,
      proposal: [
        { denomination_id: 999, label: "$2", kind: "BILL", value: "2.00", qty: 3, amount: "6.00" },
      ],
    };
    expect(removalPrefill(orphan, rows)).toEqual({});
  });

  it("proposes afresh after a recount rather than reusing the stale removal (PRD §4.3)", () => {
    // The payload still carries the removal measured against fifteen hundreds; the proposal is the
    // one for the new count, which is what step 2 must start from.
    expect(proposalPrefill(CLOSE_ATTEMPT_RECOUNTED_NEW_COUNT, rows)).toEqual({
      10: "10",
      8: "7",
      5: "2",
      3: "1",
    });
    expect(removalPrefill(CLOSE_ATTEMPT_RECOUNTED_NEW_COUNT, rows)).toEqual(
      quantitiesFrom(CLOSE_ATTEMPT_REMOVED.removed),
    );
  });

  it("shows a denomination with no entry as zero", () => {
    expect(quantityText({}, 10)).toBe("0");
    expect(quantityText({ 10: "15" }, 10)).toBe("15");
  });
});

describe("the kept float's shape", () => {
  it("asks for an amount when the field is empty or not money", () => {
    expect(keepFloatIssue("")).toBe("Enter the amount of cash to keep.");
    expect(keepFloatIssue("12.345")).toBe("Enter an amount like 200.00.");
    expect(keepFloatIssue("abc")).toBe("Enter an amount like 200.00.");
    expect(keepFloatIssue("200")).toBeNull();
    expect(keepFloatIssue(" 200.00 ")).toBeNull();
  });
});

describe("the difference's wording", () => {
  it("states the direction and the amount without the signed minus", () => {
    expect(absoluteMoney("-3.45")).toBe("3.45");
    expect(absoluteMoney("0.00")).toBe("0.00");
    expect(differenceText("SHORT", "-3.45", "USD")).toBe("SHORT $3.45");
    expect(differenceText("OVER", "12.10", "USD")).toBe("OVER $12.10");
    expect(differenceText("BALANCED", "0.00", "USD")).toBe("BALANCED");
  });
});
