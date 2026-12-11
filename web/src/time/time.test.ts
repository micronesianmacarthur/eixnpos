import { describe, expect, it } from "vitest";

import {
  InvalidTimestampError,
  formatShopDate,
  formatShopDateTime,
  formatShopTime,
  shopDay,
  shopOffset,
} from "./time";

/**
 * frontend.md §5 and base.md "Time conventions": the server sends ISO-8601 with the shop offset
 * already applied, and the client renders that wall clock. Nothing here reads the device clock or
 * the browser's zone — a laptop set to another timezone must not move a sale to another day.
 */
describe("shop timestamps render as they arrive (frontend.md §5)", () => {
  it("keeps the wall clock the server sent, not the browser's", () => {
    // +05:30 is deliberately not this machine's offset: a `new Date(...).toLocaleString()` path
    // would shift 14:32, and the test would see it.
    const iso = "2026-12-06T14:32:05+05:30";
    expect(formatShopDateTime(iso)).toBe("6 Dec 2026, 14:32");
    expect(formatShopDate(iso)).toBe("6 Dec 2026");
    expect(formatShopTime(iso)).toBe("14:32");
  });

  it("keeps a UTC wall clock at 23:40 on the day the server bucketed it", () => {
    const iso = "2026-12-06T23:40:05+00:00";
    expect(formatShopDateTime(iso)).toBe("6 Dec 2026, 23:40");
    expect(shopDay(iso)).toBe("2026-12-06");
  });

  it("renders seconds only when asked", () => {
    const iso = "2026-12-06T14:32:05+11:00";
    expect(formatShopDateTime(iso, { seconds: true })).toBe("6 Dec 2026, 14:32:05");
    expect(formatShopTime(iso, { seconds: true })).toBe("14:32:05");
  });

  it("names the offset the server applied, for a tooltip", () => {
    expect(shopOffset("2026-12-06T14:32:05+11:00")).toBe("+11:00");
    expect(shopOffset("2026-12-06T14:32:05Z")).toBe("Z");
  });

  it("pads a shop day to YYYY-MM-DD without converting it", () => {
    expect(shopDay("2026-11-07T00:00:00+11:00")).toBe("2026-11-07");
    expect(formatShopDate("2026-11-07T23:59:59+11:00")).toBe("7 Nov 2026");
  });

  it("refuses a timestamp without an offset, because that is a server defect", () => {
    for (const junk of ["2026-12-06T14:32:05", "2026-12-06", "6 Dec 2026", "", "2026-13-06T14:32:05+11:00"]) {
      expect(() => formatShopDateTime(junk), junk).toThrow(InvalidTimestampError);
    }
  });
});
