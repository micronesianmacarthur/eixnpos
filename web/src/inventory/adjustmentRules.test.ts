import { describe, expect, it } from "vitest";

import { postedDocument } from "../test/adjustments";
import {
  causeLabel,
  coverageLabel,
  linesForShow,
  pagePosition,
  readListFilters,
  readMode,
  readReportFilters,
  readShow,
  referenceLabel,
  scopeLabel,
  shopMonthRange,
  stateBadge,
  toListQuery,
  toReportQuery,
  withFilter,
} from "./adjustmentRules";
import { summary } from "../test/adjustments";

/**
 * The stock-count rules (inventory-adjustments spec §2, §6): the URL vocabulary, the report's
 * default range in the shop's timezone, and the posted document's three views.
 */

describe("shopMonthRange", () => {
  it("reads the month in the shop's timezone, not the device's", () => {
    // 20:00 UTC on 30 November is 07:00 on 1 December in Pohnpei (+11).
    const instant = new Date("2026-11-30T20:00:00Z");
    expect(shopMonthRange("Pacific/Pohnpei", instant)).toEqual({
      from: "2026-12-01",
      to: "2026-12-31",
    });
    expect(shopMonthRange("UTC", instant)).toEqual({ from: "2026-11-01", to: "2026-11-30" });
  });

  it("gives the last day of February, leap year included", () => {
    expect(shopMonthRange("UTC", new Date("2028-02-10T12:00:00Z"))).toEqual({
      from: "2028-02-01",
      to: "2028-02-29",
    });
    expect(shopMonthRange("UTC", new Date("2027-02-10T12:00:00Z"))).toEqual({
      from: "2027-02-01",
      to: "2027-02-28",
    });
  });
});

describe("the list's URL filters", () => {
  it("normalises a hand-edited bookmark instead of forwarding it", () => {
    const filters = readListFilters(
      new URLSearchParams("state=posted&from=2026-12-01&to=nope&started_by=2&page=0"),
    );
    expect(filters).toEqual({
      state: "POSTED",
      from: "2026-12-01",
      to: "",
      startedBy: "2",
      page: 1,
    });
    expect(readListFilters(new URLSearchParams("state=WHATEVER")).state).toBe("");
  });

  it("sends the server's own names, omitting what is absent", () => {
    expect(
      toListQuery({ state: "OPEN", from: "2026-12-01", to: "", startedBy: "2", page: 3 }),
    ).toEqual({ state: "OPEN", from: "2026-12-01", to: undefined, started_by: 2, page: 3, page_size: 25 });
  });
});

describe("the report's URL filters", () => {
  it("accepts the server's spellings and rejects anything else", () => {
    expect(
      readReportFilters(
        new URLSearchParams(
          "cause=count_error&direction=loss&from=2026-12-01&product=42&page=2",
        ),
      ),
    ).toEqual({
      from: "2026-12-01",
      to: "",
      cause: "COUNT ERROR",
      product: "42",
      direction: "LOSS",
      page: 2,
    });
    expect(readReportFilters(new URLSearchParams("cause=MYSTERY&direction=SIDEWAYS"))).toMatchObject(
      { cause: "", direction: "" },
    );
  });

  it("falls back to the default month only for the end the operator did not set", () => {
    const fallback = { from: "2026-12-01", to: "2026-12-31" };
    expect(
      toReportQuery(
        { from: "2026-11-05", to: "", cause: "", product: "", direction: "", page: 1 },
        fallback,
      ),
    ).toEqual({
      from: "2026-11-05",
      to: "2026-12-31",
      cause: undefined,
      product: undefined,
      direction: undefined,
      page: 1,
      page_size: 25,
    });
  });
});

describe("the posted document's views", () => {
  it("opens on differences only, and the wider views add the rest", () => {
    const detail = postedDocument();
    expect(linesForShow(detail.lines, "differences").map((line) => line.id)).toEqual([81, 83]);
    expect(linesForShow(detail.lines, "not_counted").map((line) => line.id)).toEqual([84]);
    expect(linesForShow(detail.lines, "all")).toHaveLength(4);
  });

  it("defaults the URL's `show` to differences and ignores an unknown value", () => {
    expect(readShow(new URLSearchParams())).toBe("differences");
    expect(readShow(new URLSearchParams("show=not_counted"))).toBe("not_counted");
    expect(readShow(new URLSearchParams("show=sideways"))).toBe("differences");
  });
});

describe("the sheet's deep-link modes", () => {
  it("is preview, post, or nothing", () => {
    expect(readMode(new URLSearchParams())).toBeNull();
    expect(readMode(new URLSearchParams("mode=preview"))).toBe("preview");
    expect(readMode(new URLSearchParams("mode=POST"))).toBe("post");
    expect(readMode(new URLSearchParams("mode=edit"))).toBeNull();
  });
});

describe("the small labels", () => {
  it("resets the pager when a filter changes", () => {
    const next = withFilter(new URLSearchParams("page=4&cause=BROKEN"), "cause", "OTHER");
    expect(next.get("cause")).toBe("OTHER");
    expect(next.get("page")).toBeNull();
  });

  it("describes a page without arithmetic on money or stock", () => {
    expect(pagePosition(1, 25, 148)).toEqual({ rows: "Rows 1–25 of 148", pages: "Page 1 of 6" });
    expect(pagePosition(2, 25, 30)).toEqual({ rows: "Rows 26–30 of 30", pages: "Page 2 of 2" });
    expect(pagePosition(1, 25, 0)).toEqual({ rows: "No rows", pages: "Page 0 of 0" });
  });

  it("names causes, scopes and states in the operator's words", () => {
    expect(causeLabel("COUNT ERROR")).toBe("Count error");
    expect(causeLabel(null)).toBe("—");
    expect(scopeLabel("ALL", null)).toBe("All stocked products");
    expect(scopeLabel("CATEGORY", "BEVERAGES")).toBe("Category: BEVERAGES");
    expect(stateBadge("POSTED").label).toBe("Posted");
    expect(coverageLabel(2, 4)).toBe("2 of 4 counted · 2 not counted");
  });

  it("calls an open sheet OPEN rather than inventing a number", () => {
    expect(referenceLabel(summary())).toBe("OPEN");
    expect(referenceLabel(summary({ state: "POSTED", reference: "ADJ-000004" }))).toBe(
      "ADJ-000004",
    );
  });
});
