import { describe, expect, it } from "vitest";

import { ACME_DETAIL, ISLAND_DETAIL } from "../test/suppliers";
import {
  activeProductsLabel,
  archiveWarning,
  draftFrom,
  lastReceivingLabel,
  readFilters,
  statusBadge,
  toListQuery,
  validateDraft,
  withFilter,
} from "./supplierRules";

/**
 * The supplier screens' rules (PRD §1.4, §1.5, §4.1): the URL's filters, the request they make,
 * the archive sentence and the form's client-side checks — all without a browser.
 */
describe("the supplier list's URL state", () => {
  it("defaults to the active view on page 1", () => {
    expect(readFilters(new URLSearchParams())).toEqual({
      search: "",
      status: "active",
      page: 1,
    });
  });

  it("normalises a status the server does not know back to the default", () => {
    expect(readFilters(new URLSearchParams("status=gone")).status).toBe("active");
    expect(readFilters(new URLSearchParams("status=ARCHIVED")).status).toBe("archived");
    expect(readFilters(new URLSearchParams("status=all")).status).toBe("all");
  });

  it("ignores a page that is not a positive whole number", () => {
    expect(readFilters(new URLSearchParams("page=0")).page).toBe(1);
    expect(readFilters(new URLSearchParams("page=abc")).page).toBe(1);
    expect(readFilters(new URLSearchParams("page=3")).page).toBe(3);
  });

  it("makes the server's own request and omits an empty search", () => {
    expect(toListQuery({ search: "", status: "active", page: 1 })).toEqual({
      search: undefined,
      status: "active",
      page: 1,
      page_size: 25,
    });
    expect(toListQuery({ search: "acme", status: "all", page: 2 }).search).toBe("acme");
  });

  it("clears the page whenever a different filter changes", () => {
    const params = new URLSearchParams("search=acme&page=3&supplier=4");
    expect(withFilter(params, "status", "archived").get("page")).toBeNull();
    expect(withFilter(params, "status", "archived").get("search")).toBe("acme");
    expect(withFilter(params, "page", "2").get("page")).toBe("2");
  });
});

describe("the supplier list's cells", () => {
  it("prints a text badge for both states", () => {
    expect(statusBadge(true)).toEqual({ label: "Active", color: "success" });
    expect(statusBadge(false)).toEqual({ label: "Archived", color: "default" });
  });

  it("renders a zero active-product count as an em dash", () => {
    expect(activeProductsLabel(0)).toBe("—");
    expect(activeProductsLabel(12)).toBe("12");
  });

  it("renders 'Never' when no receiving record exists", () => {
    expect(lastReceivingLabel(null, () => "unused")).toBe("Never");
    expect(lastReceivingLabel("2026-12-10T09:00:00+11:00", () => "10 Dec 2026")).toBe(
      "10 Dec 2026",
    );
  });
});

describe("the archive confirmation", () => {
  it("states the server's active-product count in the PRD's sentence", () => {
    expect(archiveWarning(ACME_DETAIL)).toBe(
      "Archive ACME SUPPLY? 12 active products list this supplier as their default. " +
        "They keep the reference, marked archived. ACME SUPPLY will no longer be selectable on " +
        "receiving records.",
    );
  });

  it("says 'product lists' for a single product", () => {
    expect(archiveWarning({ ...ACME_DETAIL, active_product_count: 1 })).toContain(
      "1 active product lists this supplier as their default",
    );
  });
});

describe("the supplier form's draft", () => {
  it("turns a null optional into an empty field", () => {
    expect(draftFrom(ISLAND_DETAIL)).toEqual({
      name: "ISLAND IMPORTS",
      contact_person: "",
      phone: "",
      email: "",
      address: "",
      notes: "",
    });
  });

  it("requires a name of 2 to 150 characters, the server's own rule", () => {
    const base = draftFrom(ACME_DETAIL);
    expect(validateDraft({ ...base, name: "  " }).name).toBe("Name is required.");
    expect(validateDraft({ ...base, name: "A" }).name).toBe("Name must be at least 2 characters.");
    expect(validateDraft({ ...base, name: "A".repeat(151) }).name).toBe(
      "Name must be 150 characters or fewer.",
    );
    expect(validateDraft(base)).toEqual({});
  });

  it("validates the optional email only when one is typed", () => {
    const base = draftFrom(ACME_DETAIL);
    expect(validateDraft({ ...base, email: "" }).email).toBeUndefined();
    expect(validateDraft({ ...base, email: "not-an-address" }).email).toBe(
      "Enter a valid email address.",
    );
  });
});
