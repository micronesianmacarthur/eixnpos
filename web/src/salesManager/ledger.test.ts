import { describe, expect, it } from "vitest";

import {
  HANDOFF_ALREADY_VOIDED,
  HANDOFF_CASHIER,
  HANDOFF_NO_SESSION,
  HANDOFF_RETURN,
  HANDOFF_VOID,
  SESSION_OPTIONS,
} from "../test/salesManager";
import {
  dayLabel,
  filterChips,
  handoffAction,
  hasFilters,
  isNegativeMoney,
  pagePosition,
  readFilters,
  searchDigits,
  sessionOptionLabel,
  stateBadge,
  toQuery,
  withFilter,
  WALK_IN,
} from "./ledger";

/**
 * The Sales manager's rules, without a browser (sales-manager spec §4, §5.1, §7; PRD §4-§7).
 *
 * These are the assertions a screen test would otherwise make through three renders: the digits
 * normalisation, the mutual exclusion of the single date and the range, the page returning to 1,
 * the labels and badges, and the one rule that decides between Void, Return and nothing.
 */

describe("the search term", () => {
  it("keeps only the digits, so RET-45 and 000045 find the same return", () => {
    expect(searchDigits("RET-45")).toBe("45");
    expect(searchDigits("000045")).toBe("000045");
    expect(searchDigits("ret 0045")).toBe("0045");
    expect(searchDigits("coffee")).toBe("");
  });

  it("goes out as digits when it has any, and as typed when it has none", () => {
    const base = readFilters(new URLSearchParams("q=RET-45"));
    expect(toQuery(base).q).toBe("45");

    // A term with no digits cannot match a number: it is sent as typed and the server answers
    // the honest empty result rather than a scan (decision S6).
    const letters = readFilters(new URLSearchParams("q=coffee"));
    expect(toQuery(letters).q).toBe("coffee");

    expect(toQuery(readFilters(new URLSearchParams())).q).toBeNull();
  });
});

describe("the filters", () => {
  it("reads the URL's spellings, falling back to the documented defaults", () => {
    const filters = readFilters(
      new URLSearchParams(
        "q=12&session=7&payment=on_account&state=partially_returned&type=sales&sort=total&page=3",
      ),
    );

    expect(filters.session).toBe("7");
    expect(filters.payment).toBe("ON_ACCOUNT");
    expect(filters.state).toBe("PARTIALLY_RETURNED");
    expect(filters.type).toBe("SALES");
    expect(filters.sort).toBe("total");
    expect(filters.page).toBe(3);

    const empty = readFilters(new URLSearchParams("sort=sideways&page=0"));
    expect(empty.sort).toBe("occurred_at");
    expect(empty.page).toBe(1);
  });

  it("never sends both a single date and a range, even when a bookmark carries both", () => {
    const handEdited = readFilters(new URLSearchParams("date=2026-12-06&date_from=2026-12-01"));
    const query = toQuery(handEdited);

    expect(query.date).toBe("2026-12-06");
    expect(query.dateFrom).toBeNull();
    expect(query.dateTo).toBeNull();
  });

  it("sends an absent filter as absent, because a blank string is a different request", () => {
    const query = toQuery(readFilters(new URLSearchParams("state=ALL&type=ALL&customer=walk_in")));

    expect(query.state).toBeNull();
    expect(query.type).toBeNull();
    expect(query.customer).toBe(WALK_IN);
    expect(query.session).toBeNull();
    expect(query.payment).toBeNull();
  });

  it("returns to page 1 whenever a filter changes, and keeps the page when the page changes", () => {
    const onPageFour = new URLSearchParams("page=4&payment=CASH");

    expect(withFilter(onPageFour, "state", "VOIDED").get("page")).toBeNull();
    expect(withFilter(onPageFour, "state", "VOIDED").get("state")).toBe("VOIDED");
    expect(withFilter(onPageFour, "page", "5").get("page")).toBe("5");
  });

  it("clears the range when a single date is set, and the single date when either end is set", () => {
    const range = new URLSearchParams("date_from=2026-12-01&date_to=2026-12-06");
    const day = withFilter(range, "date", "2026-12-04");
    expect(day.get("date")).toBe("2026-12-04");
    expect(day.get("date_from")).toBeNull();
    expect(day.get("date_to")).toBeNull();

    const back = withFilter(new URLSearchParams("date=2026-12-04"), "date_from", "2026-12-01");
    expect(back.get("date")).toBeNull();
    expect(back.get("date_from")).toBe("2026-12-01");
  });
});

describe("the labels", () => {
  it("labels a session with its open and close times and its state (PRD §6)", () => {
    expect(sessionOptionLabel(SESSION_OPTIONS[0]!)).toBe("S-000012 · 08:05– · OPEN");
    expect(sessionOptionLabel(SESSION_OPTIONS[1]!)).toBe("S-000011 · 06:12–18:40 · POSTED");
  });

  it("gives every state badge text, never colour alone (PRD §14)", () => {
    expect(stateBadge("COMPLETED").label).toBe("Completed");
    expect(stateBadge("VOIDED").label).toBe("Voided");
    expect(stateBadge("PARTIALLY RETURNED").label).toBe("Partially returned");
    expect(stateBadge("RETURNED").label).toBe("Returned");
    expect(stateBadge("RETURN").label).toBe("Return");
    // A state the server adds later still carries its own text.
    expect(stateBadge("SOMETHING NEW").label).toBe("SOMETHING NEW");
  });

  it("renders a shop-local day without touching the device clock", () => {
    expect(dayLabel("2026-12-06")).toBe("6 Dec 2026");
    expect(dayLabel("not a date")).toBe("not a date");
  });

  it("marks a return's negative total as negative money", () => {
    expect(isNegativeMoney("-12.00")).toBe(true);
    expect(isNegativeMoney("12.00")).toBe(false);
  });
});

describe("the chips", () => {
  it("names what is narrowing the list, by name rather than by id (PRD §6)", () => {
    const filters = readFilters(
      new URLSearchParams(
        "q=000123&session=8&payment=ON_ACCOUNT&state=VOIDED&customer=4&cashier=2&type=RETURNS&date=2026-12-06",
      ),
    );
    const chips = filterChips(filters, {
      sessions: SESSION_OPTIONS,
      customers: new Map([[4, "ACME LTD"]]),
      staff: [{ id: 2, name: "Mary Manager" }],
    });

    expect(chips.map((chip) => chip.label)).toEqual([
      "Search: 000123",
      "Session: S-000011",
      "Date: 6 Dec 2026",
      "Payment: On account",
      "State: Voided",
      "Customer: ACME LTD",
      "Cashier: Mary Manager",
      "Type: Returns",
    ]);
    expect(chips.every((chip) => chip.value === null)).toBe(true);
  });

  it("names the walk-in filter in words, and shows nothing when nothing is filtered", () => {
    const walkIn = filterChips(readFilters(new URLSearchParams("customer=WALK_IN")));
    expect(walkIn.map((chip) => chip.label)).toEqual(["Customer: Walk-in"]);

    expect(hasFilters(readFilters(new URLSearchParams()))).toBe(false);
    expect(hasFilters(readFilters(new URLSearchParams("state=ALL")))).toBe(false);
  });
});

describe("the pager", () => {
  it("states the rows on the page and the page count over the whole set", () => {
    expect(pagePosition(1, 25, 148)).toEqual({ rows: "Rows 1–25 of 148", pages: "Page 1 of 6" });
    expect(pagePosition(6, 25, 148)).toEqual({ rows: "Rows 126–148 of 148", pages: "Page 6 of 6" });
    expect(pagePosition(1, 25, 0)).toEqual({ rows: "No rows", pages: "Page 0 of 0" });
  });
});

describe("the hand-off", () => {
  it("offers Void to every role for a sale in the open session (PRD §7)", () => {
    expect(handoffAction(HANDOFF_VOID, "CASHIER", "OPEN")).toEqual({
      kind: "VOID",
      url: "/sale?mode=void&sale=000123",
    });
    expect(handoffAction(HANDOFF_VOID, "MANAGER", "OPEN")).toEqual({
      kind: "VOID",
      url: "/sale?mode=void&sale=000123",
    });
  });

  it("offers Return to a manager for a posted sale, and never to a cashier (spec §6)", () => {
    expect(handoffAction(HANDOFF_RETURN, "MANAGER", "POSTED")).toEqual({
      kind: "RETURN",
      url: "/sale?mode=return&sale=000118",
      disabled: false,
      reason: null,
    });

    // A cashier's own payload carries no Return; even a manager-shaped answer leaves nothing on
    // their screen, because the server's rule and the screen's rule are the same rule.
    expect(handoffAction(HANDOFF_CASHIER, "CASHIER", "POSTED").kind).toBe("NONE");
    expect(handoffAction(HANDOFF_RETURN, "CASHIER", "POSTED").kind).toBe("NONE");
  });

  it("disables Return with the server's reason when no session is open (PRD §7)", () => {
    expect(handoffAction(HANDOFF_NO_SESSION, "MANAGER", "POSTED")).toEqual({
      kind: "RETURN",
      url: null,
      disabled: true,
      reason: "Open a trading session to record a return.",
    });
  });

  it("shows neither action on a voided sale, and says why", () => {
    expect(handoffAction(HANDOFF_ALREADY_VOIDED, "MANAGER", "OPEN")).toEqual({
      kind: "NONE",
      reason: "Sale 000120 is already voided.",
    });
  });
});
