import { describe, expect, it } from "vitest";

import {
  canWrite,
  draftFrom,
  draftToPayload,
  emptyDraft,
  hasFilters,
  isTruthyFlag,
  LOW_OR_OUT,
  pagePosition,
  readFilters,
  stockSelectValue,
  toRequest,
  validateDraft,
  withFilter,
  withStockLevel,
} from "./catalogue";
import { LOW, STOCKED } from "../test/inventory";

/** The URL and form rules, away from the DOM (inventory PRD §1.7, frontend.md §7). */
describe("the catalogue's filters", () => {
  it("reads the dashboard's low-stock deep link as the same filter, in every spelling", () => {
    for (const raw of ["1", "true", "YES", " true "]) {
      expect(readFilters(new URLSearchParams(`low_stock=${raw}`)).lowStock).toBe(true);
    }
    expect(readFilters(new URLSearchParams("low_stock=0")).lowStock).toBe(false);
    expect(readFilters(new URLSearchParams("low_stock=maybe")).lowStock).toBe(false);
    expect(isTruthyFlag(null)).toBe(false);
  });

  it("reads only the three stock levels the server filters by, and writes them back", () => {
    for (const level of ["out", "low", "ok"]) {
      expect(readFilters(new URLSearchParams(`stock=${level}`)).stock).toBe(level);
      expect(stockSelectValue(readFilters(new URLSearchParams(`stock=${level}`)))).toBe(level);
    }
    // A bookmarked spelling the server does not take is absent, not a 400 for an invisible filter.
    expect(readFilters(new URLSearchParams("stock=NA")).stock).toBe("");
    expect(readFilters(new URLSearchParams("stock=whatever")).stock).toBe("");
    expect(stockSelectValue(readFilters(new URLSearchParams()))).toBe("");

    // The select writes the level and drops the alias it replaced — one filter, one key.
    const next = withStockLevel(new URLSearchParams("low_stock=1&page=4&category=1"), "out");
    expect(next.get("stock")).toBe("out");
    expect(next.get("low_stock")).toBeNull();
    expect(next.get("category")).toBe("1");
    expect(next.get("page")).toBeNull();
    // ... and picking "All" clears both spellings.
    const cleared = withStockLevel(new URLSearchParams("stock=low"), "");
    expect(cleared.get("stock")).toBeNull();
    expect(cleared.get("low_stock")).toBeNull();
  });

  it("keeps a low_stock=true link visible in the select as 'Low or out'", () => {
    const filters = readFilters(new URLSearchParams("low_stock=1"));
    expect(filters.lowStock).toBe(true);
    expect(stockSelectValue(filters)).toBe(LOW_OR_OUT);
    // Re-picking that option keeps the alias; it never invents a `stock=` value.
    const again = withStockLevel(new URLSearchParams("low_stock=1"), LOW_OR_OUT);
    expect(again.get("low_stock")).toBe("true");
    expect(again.get("stock")).toBeNull();
    // The alias reaches the server as the alias, so the server decides low plus out.
    expect(toRequest(filters)).toEqual({ low_stock: true, page: 1 });
  });

  it("maps the URL to the server's parameters, omitting its defaults", () => {
    const filters = readFilters(
      new URLSearchParams(
        "search=water&category=1&supplier=4&kind=stocked&status=archived&low_stock=1&page=3",
      ),
    );
    expect(filters.kind).toBe("STOCKED");
    expect(toRequest(filters)).toEqual({
      search: "water",
      category: 1,
      supplier: 4,
      kind: "STOCKED",
      status: "archived",
      low_stock: true,
      page: 3,
    });

    const bare = readFilters(new URLSearchParams());
    expect(bare.status).toBe("");
    expect(bare.kind).toBe("");
    expect(toRequest(bare)).toEqual({ page: 1 });
  });

  it("treats a hand-edited value the server would refuse as absent", () => {
    const filters = readFilters(new URLSearchParams("kind=MELTED&status=lost&page=zero"));
    expect(filters.kind).toBe("");
    expect(filters.status).toBe("");
    expect(filters.page).toBe(1);
  });

  it("returns to page 1 on any filter change, and keeps the other filters", () => {
    const params = new URLSearchParams("category=1&page=4&low_stock=1");
    const next = withFilter(params, "kind", "STOCKED");
    expect(next.get("page")).toBeNull();
    expect(next.get("category")).toBe("1");
    expect(next.get("low_stock")).toBe("1");
    expect(next.get("kind")).toBe("STOCKED");

    // The pager is the one change that keeps the page it sets.
    expect(withFilter(params, "page", "5").get("page")).toBe("5");
    // Clearing writes no empty parameter.
    expect(withFilter(params, "category", "").get("category")).toBeNull();
  });

  it("knows when anything is narrowing the list", () => {
    expect(hasFilters(readFilters(new URLSearchParams()))).toBe(false);
    expect(hasFilters(readFilters(new URLSearchParams("page=2")))).toBe(false);
    expect(hasFilters(readFilters(new URLSearchParams("low_stock=1")))).toBe(true);
    expect(hasFilters(readFilters(new URLSearchParams("stock=out")))).toBe(true);
    expect(hasFilters(readFilters(new URLSearchParams("status=archived")))).toBe(true);
  });

  it("prints its position from the server's count, never from the rows on screen", () => {
    expect(pagePosition(1, 25, 26)).toEqual({ rows: "Rows 1–25 of 26", pages: "Page 1 of 2" });
    expect(pagePosition(2, 25, 26)).toEqual({ rows: "Row 26 of 26", pages: "Page 2 of 2" });
    expect(pagePosition(1, 25, 0)).toEqual({ rows: "No rows", pages: "Page 0 of 0" });
  });
});

describe("the product form's rules", () => {
  it("gates writes to Manager and Admin only", () => {
    expect(canWrite("MANAGER")).toBe(true);
    expect(canWrite("ADMIN")).toBe(true);
    expect(canWrite("CASHIER")).toBe(false);
    expect(canWrite(undefined)).toBe(false);
  });

  it("validates money and quantity as strings, before the server sees them", () => {
    const errors = validateDraft({
      ...emptyDraft(),
      name: "WATER",
      cost_price: "1.234",
      retail_price: "abc",
      min_stock_level: "2.1234",
    });
    expect(errors.cost_price).toMatch(/12.50/);
    expect(errors.retail_price).toMatch(/12.50/);
    expect(errors.min_stock_level).toMatch(/three decimals/);

    expect(validateDraft({ ...emptyDraft(), name: "" }).name).toBe("Name is required.");
    expect(
      validateDraft({
        ...emptyDraft(),
        name: "WATER",
        cost_price: "1.20",
        min_stock_level: "2.5",
      }),
    ).toEqual({});
    // A leading dot is an amount, not an error (base.md "Money conventions").
    expect(
      validateDraft({ ...emptyDraft(), name: "WATER", cost_price: ".10", retail_price: ".1" }),
    ).toEqual({});
  });

  it("normalises money to 2dp and quantity to 3dp on the way out", () => {
    const payload = draftToPayload({
      ...emptyDraft(),
      name: "  WATER ",
      category: 1,
      supplier: 4,
      cost_price: "1.2",
      retail_price: "2",
      min_stock_level: "2.5",
    });
    expect(payload).toEqual({
      name: "WATER",
      kind: "STOCKED",
      is_pass_through: false,
      category: 1,
      supplier: 4,
      cost_price: "1.20",
      retail_price: "2.00",
      min_stock_level: "2.500",
    });
    // The form has no tax control, so the payload has no tax key (PRD §1.2).
    expect("tax_category" in payload).toBe(false);
  });

  it("holds a pass-through token's retail at its cost and drops the stock minimum", () => {
    const payload = draftToPayload({
      ...emptyDraft(),
      name: "TOPUP",
      kind: "NON_STOCK",
      is_pass_through: true,
      cost_price: "10",
      retail_price: "12",
      min_stock_level: "3",
    });
    expect(payload.retail_price).toBe("10.00");
    expect(payload.is_pass_through).toBe(true);
    expect(payload.min_stock_level).toBe("");
  });

  it("reads an existing row into the form and a low row keeps its figures", () => {
    expect(draftFrom(STOCKED)).toMatchObject({
      name: "BOTTLED WATER",
      kind: "STOCKED",
      category: 1,
      supplier: 4,
      cost_price: "1.20",
      min_stock_level: "6.000",
    });
    expect(draftFrom(LOW).min_stock_level).toBe("5.000");
  });
});
