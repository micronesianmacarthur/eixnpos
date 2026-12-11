import { describe, expect, it } from "vitest";

import {
  InvalidQuantityError,
  formatQuantity,
  isQuantityString,
  parseQuantity,
  toQuantitySubmission,
} from "./quantity";

/**
 * frontend.md §5: quantities are 3dp; trailing zeros are trimmed for display, never for
 * submission. The two functions must never collapse into one.
 */
describe("quantities are 3dp, trimmed only on screen (frontend.md §5)", () => {
  it("submits the column's precision: \"2.1\" goes to the API as \"2.100\"", () => {
    expect(toQuantitySubmission("2.1")).toBe("2.100");
    expect(toQuantitySubmission("2.100")).toBe("2.100");
    expect(toQuantitySubmission("0")).toBe("0.000");
    expect(toQuantitySubmission("-1.5")).toBe("-1.500");
  });

  it("trims trailing zeros for the operator's eye only", () => {
    expect(formatQuantity("2.100")).toBe("2.1");
    expect(formatQuantity("3.000")).toBe("3");
    expect(formatQuantity("0.000")).toBe("0");
    expect(formatQuantity("0.010")).toBe("0.01");
    expect(formatQuantity("2.001")).toBe("2.001");
  });

  it("what the operator sees still submits at full precision", () => {
    const typed = "2.100";
    const shown = formatQuantity(typed);
    expect(shown).toBe("2.1");
    expect(toQuantitySubmission(shown)).toBe("2.100");
    expect(parseQuantity(shown).toFixed(3)).toBe("2.100");
  });

  it("refuses more precision than DECIMAL(10,3) holds", () => {
    for (const junk of ["", "abc", "1.2345", "1,000.000", "12345678.000"]) {
      expect(() => parseQuantity(junk), junk).toThrow(InvalidQuantityError);
    }
  });

  it("validates inputs as strings", () => {
    expect(isQuantityString("1.234")).toBe(true);
    expect(isQuantityString("1.2345")).toBe(false);
    expect(isQuantityString("one")).toBe(false);
  });
});
