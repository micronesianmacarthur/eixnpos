import Big from "big.js";
import { describe, expect, it } from "vitest";

import { InvalidMoneyError, formatMoney, isMoneyString, parseMoney } from "./money";

/**
 * frontend.md §5 and ADR 0013: money crosses the API as a 2dp string and never touches a JS
 * `number`. These tests assert the exact string in and the exact string out.
 */
describe("money as a string (frontend.md §5, ADR 0013)", () => {
  it('survives parse and format exactly: "1234.50"', () => {
    expect(parseMoney("1234.50").toFixed(2)).toBe("1234.50");
    expect(formatMoney("1234.50", "USD")).toBe("$1,234.50");
  });

  it("keeps trailing zeroes that are part of the amount", () => {
    expect(formatMoney("0.10", "USD")).toBe("$0.10");
    expect(formatMoney("1000.00", "USD")).toBe("$1,000.00");
  });

  it("groups the integer digits without rounding the fraction", () => {
    expect(formatMoney("1234567.89", "USD")).toBe("$1,234,567.89");
    // The largest money string DECIMAL(12,2) can hold keeps every digit.
    expect(formatMoney("9999999999.99", "USD")).toBe("$9,999,999,999.99");
  });

  it("renders a negative amount as a minus before the symbol", () => {
    expect(formatMoney("-1234.50", "USD")).toBe("-$1,234.50");
  });

  it("reads the currency code from its argument, not a constant", () => {
    expect(formatMoney("1234.50", "EUR")).toBe("€1,234.50");
    expect(formatMoney("1234.50", "JPY")).toBe("¥1,234.50");
  });

  it("accepts an omitted leading zero, in every spelling of the same amount", () => {
    // base.md "Money conventions", frontend.md §5: .1, .10, 0.1 and 0.10 are one amount.
    for (const typed of [".1", ".10", "0.1", "0.10"]) {
      expect(isMoneyString(typed), typed).toBe(true);
      expect(parseMoney(typed).eq(new Big("0.10")), typed).toBe(true);
      expect(formatMoney(typed, "USD"), typed).toBe("$0.10");
    }
    expect(parseMoney(".10").toFixed(2)).toBe("0.10");
    expect(parseMoney(".1").toFixed(2)).toBe("0.10");
    // A leading dot does not make a negative sign ambiguous.
    expect(parseMoney("-.10").toFixed(2)).toBe("-0.10");
    // The bounds did not move: two decimals at most, and a whole part may still be absent.
    expect(parseMoney(".99").toFixed(2)).toBe("0.99");
    expect(parseMoney(".05").toFixed(2)).toBe("0.05");
  });

  it("refuses anything a MoneyField would not emit", () => {
    for (const junk of [
      "",
      "abc",
      "1,234.50",
      "12.345",
      "12.",
      ".",
      "-",
      "-.123",
      "12345678901.00",
      "1e3",
      "1 0.50",
    ]) {
      expect(() => parseMoney(junk), junk).toThrow(InvalidMoneyError);
      expect(isMoneyString(junk), junk).toBe(false);
    }
  });

  it("refuses a currency code that is not ISO 4217", () => {
    expect(() => formatMoney("1.00", "usd")).toThrow(/ISO 4217/);
    expect(() => formatMoney("1.00", "US")).toThrow(/ISO 4217/);
  });

  it("validates input strings without parsing them into a number", () => {
    expect(isMoneyString("1234.50")).toBe(true);
    expect(isMoneyString(" 1234.5 ")).toBe(true);
    expect(isMoneyString(".10")).toBe(true);
    expect(isMoneyString("1234.505")).toBe(false);
    expect(isMoneyString("10.")).toBe(false);
    expect(isMoneyString("1,234.50")).toBe(false);
  });
});
