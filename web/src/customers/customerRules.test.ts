import { describe, expect, it } from "vitest";

import { DEBTOR_DETAIL, OWNER_DETAIL } from "../test/customers";
import {
  activityKindLabel,
  activitySign,
  auditActionLabel,
  auditFieldLabel,
  canTakePayment,
  creditChanged,
  draftFrom,
  hasRemainder,
  onAccountEligible,
  paymentMethods,
  purchaseStateBadge,
  readFilters,
  toListQuery,
  validateDraft,
  withFilter,
} from "./customerRules";

/**
 * The customers screens' rules (PRD §2, §4, §5, §6, §9): the URL's filters and their tri-state
 * request, the credit change predicate, the form's checks and the vocabulary the panels print.
 */
describe("the customer list's URL state", () => {
  it("defaults to active customers, name A–Z, page 1, no flag filters", () => {
    expect(readFilters(new URLSearchParams())).toEqual({
      search: "",
      status: "active",
      owner: "",
      credit: "",
      sort: "name",
      page: 1,
    });
  });

  it("reads the owner and credit filters as tri-state flags", () => {
    const filters = readFilters(new URLSearchParams("owner=true&credit=false&sort=balance"));
    expect(filters.owner).toBe("true");
    expect(filters.credit).toBe("false");
    expect(filters.sort).toBe("balance");
  });

  it("normalises an unknown flag and sort back to their defaults", () => {
    const filters = readFilters(new URLSearchParams("owner=maybe&credit=x&sort=cost"));
    expect(filters.owner).toBe("");
    expect(filters.credit).toBe("");
    expect(filters.sort).toBe("name");
  });

  it("omits an absent flag rather than sending 'either' as a value", () => {
    expect(toListQuery(readFilters(new URLSearchParams()))).toEqual({
      search: undefined,
      status: "active",
      owner: undefined,
      credit: undefined,
      sort: "name",
      page: 1,
      page_size: 25,
    });
    expect(toListQuery(readFilters(new URLSearchParams("owner=true&credit=false")))).toMatchObject({
      owner: true,
      credit: false,
    });
  });

  it("clears the page whenever a different filter changes", () => {
    const params = new URLSearchParams("search=ada&page=2");
    expect(withFilter(params, "credit", "true").get("page")).toBeNull();
    expect(withFilter(params, "page", "3").get("page")).toBe("3");
  });
});

describe("the credit profile rules", () => {
  it("is On Account eligible only when enabled with credit left", () => {
    expect(onAccountEligible(OWNER_DETAIL)).toBe(true);
    expect(onAccountEligible({ ...OWNER_DETAIL, available_credit: "0.00" })).toBe(false);
    expect(onAccountEligible({ ...OWNER_DETAIL, credit_enabled: false })).toBe(false);
  });

  it("sees a credit change when the flag moves or the limit's value moves", () => {
    const draft = draftFrom(DEBTOR_DETAIL);
    expect(creditChanged(draft, DEBTOR_DETAIL)).toBe(false);
    // "200" and "200.00" are the same money value: Big compares them, not the strings.
    expect(creditChanged({ ...draft, credit_limit: "200" }, DEBTOR_DETAIL)).toBe(false);
    expect(creditChanged({ ...draft, credit_limit: "250.00" }, DEBTOR_DETAIL)).toBe(true);
    expect(creditChanged({ ...draft, credit_enabled: false }, DEBTOR_DETAIL)).toBe(true);
  });

  it("offers cheque to manager/admin only", () => {
    expect(paymentMethods(false).map((option) => option.value)).toEqual(["CASH", "CARD"]);
    expect(paymentMethods(true).map((option) => option.value)).toEqual([
      "CASH",
      "CARD",
      "CHEQUE",
    ]);
  });

  it("takes a payment only on an active credit customer with a balance", () => {
    expect(canTakePayment(DEBTOR_DETAIL)).toBe(true);
    expect(canTakePayment({ ...DEBTOR_DETAIL, credit_balance: "0.00" })).toBe(false);
    expect(canTakePayment({ ...DEBTOR_DETAIL, is_active: false })).toBe(false);
  });
});

describe("the customer form's draft", () => {
  it("never carries the initial balance or a disabled profile's limit", () => {
    const draft = draftFrom({ ...DEBTOR_DETAIL, credit_enabled: false });
    expect(draft.credit_limit).toBe("");
    expect(draft.initial_balance).toBe("");
  });

  it("requires a name", () => {
    const draft = draftFrom(DEBTOR_DETAIL);
    expect(validateDraft({ ...draft, name: " " }, "edit").name).toBe("Name is required.");
  });

  it("requires a positive limit while enabled", () => {
    const draft = draftFrom(DEBTOR_DETAIL);
    expect(validateDraft({ ...draft, credit_limit: "" }, "edit").credit_limit).toBe(
      "Enter a credit limit greater than zero.",
    );
    expect(validateDraft({ ...draft, credit_limit: "0.00" }, "edit").credit_limit).toBe(
      "Enter a credit limit greater than zero.",
    );
  });

  it("accepts an initial balance only at creation, inside the limit", () => {
    const draft = draftFrom(DEBTOR_DETAIL);
    expect(
      validateDraft({ ...draft, initial_balance: "500.00" }, "create").initial_balance,
    ).toBe("The initial balance cannot exceed the credit limit.");
    expect(validateDraft({ ...draft, initial_balance: "30.00" }, "create")).toEqual({});
    // The edit form never sends one: the same value is not checked there.
    expect(validateDraft({ ...draft, initial_balance: "30.00" }, "edit")).toEqual({});
  });
});

describe("the panels' vocabulary", () => {
  it("signs a ledger row by its direction", () => {
    expect(activitySign("CREDIT")).toBe("−");
    expect(activitySign("DEBIT")).toBe("+");
    expect(activityKindLabel("CHARGE")).toBe("On account charge");
    expect(activityKindLabel("SETTLEMENT")).toBe("Owner settlement");
  });

  it("labels a purchase's state with text", () => {
    expect(purchaseStateBadge("COMPLETED").label).toBe("Completed");
    expect(purchaseStateBadge("PARTIALLY RETURNED").label).toBe("Partially returned");
  });

  it("humanises the audit rows", () => {
    expect(auditActionLabel("owner_set")).toBe("Owner flag set");
    expect(auditFieldLabel("credit_limit")).toBe("Credit limit");
    expect(auditFieldLabel(null)).toBe("—");
  });

  it("treats only a positive remainder as applicable", () => {
    expect(hasRemainder("120.00")).toBe(true);
    expect(hasRemainder("0.00")).toBe(false);
  });
});
