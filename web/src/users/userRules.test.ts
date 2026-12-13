import { describe, expect, it } from "vitest";

import { staffDetail, CASHIER_ROW, ADMIN_ROW } from "../test/users";
import {
  canArchive,
  canChangeRole,
  canEdit,
  canManage,
  canReadAudit,
  canResetCredential,
  canRestore,
  contactFor,
  credentialLabel,
  lastSignInLabel,
  lockoutLabel,
  readFilters,
  roleOptionsFor,
  rolesToOffer,
  toListQuery,
} from "./userRules";

/**
 * The users authority matrix as predicates (users PRD §2.3, §2.4, §5; spec §7 "Authority").
 *
 * These are the affordances the screens omit; the services are the control. The cases here are
 * the ones the PRD names: a manager's ceiling, an admin account being untouchable by a manager,
 * and nobody acting on their own role or archive.
 */
describe("the staff authority rules", () => {
  it("caps a manager's form at cashier and manager, and an admin's at all three", () => {
    expect(roleOptionsFor("MANAGER")).toEqual(["CASHIER", "MANAGER"]);
    expect(roleOptionsFor("ADMIN")).toEqual(["CASHIER", "MANAGER", "ADMIN"]);
    expect(roleOptionsFor("CASHIER")).toEqual([]);
  });

  it("lets a manager manage cashiers and managers, never an admin account", () => {
    expect(canManage("MANAGER", "CASHIER")).toBe(true);
    expect(canManage("MANAGER", "MANAGER")).toBe(true);
    expect(canManage("MANAGER", "ADMIN")).toBe(false);
    expect(canManage("ADMIN", "ADMIN")).toBe(true);
  });

  it("never offers the role already held, and never offers admin to a manager", () => {
    expect(rolesToOffer("MANAGER", "CASHIER")).toEqual(["MANAGER"]);
    expect(rolesToOffer("ADMIN", "MANAGER")).toEqual(["CASHIER", "ADMIN"]);
    expect(rolesToOffer("MANAGER", "ADMIN")).toEqual([]);
  });

  it("refuses every self action on the actor's own active row", () => {
    const me = { ...CASHIER_ROW, id: 2, role: "MANAGER" as const };
    expect(canEdit("MANAGER", me)).toBe(true);
    expect(canChangeRole("MANAGER", 2, me)).toBe(false);
    expect(canArchive("MANAGER", 2, me)).toBe(false);
    expect(canResetCredential("MANAGER", 2, me)).toBe(false);
  });

  it("keeps an archived account read-only apart from restore", () => {
    const archived = { ...CASHIER_ROW, status: "ARCHIVED" as const };
    expect(canEdit("MANAGER", archived)).toBe(false);
    expect(canChangeRole("MANAGER", 9, archived)).toBe(false);
    expect(canRestore("MANAGER", archived)).toBe(true);
    expect(canResetCredential("MANAGER", 9, archived)).toBe(false);
  });

  it("shows a manager an admin's row but no writes, and no trail", () => {
    const adminRow = ADMIN_ROW;
    expect(canEdit("MANAGER", adminRow)).toBe(false);
    expect(canArchive("MANAGER", 9, adminRow)).toBe(false);
    expect(canRestore("MANAGER", { ...adminRow, status: "ARCHIVED" })).toBe(false);
    expect(canReadAudit("MANAGER", "ADMIN")).toBe(false);
    expect(canReadAudit("ADMIN", "ADMIN")).toBe(true);
    expect(canReadAudit("MANAGER", "CASHIER")).toBe(true);
  });
});

describe("the staff list's reading rules", () => {
  it("normalises the URL's filters to the vocabularies the API accepts", () => {
    const filters = readFilters(
      new URLSearchParams("search=mary&role=manager&status=archived&page=3"),
    );
    expect(filters).toEqual({ search: "mary", role: "MANAGER", status: "archived", page: 3 });

    expect(readFilters(new URLSearchParams("role=wizard&status=gone&page=-1"))).toEqual({
      search: "",
      role: "all",
      status: "active",
      page: 1,
    });
  });

  it("sends the PRD's default view and omits an empty search", () => {
    expect(toListQuery({ search: "", role: "all", status: "active", page: 1 })).toEqual({
      search: undefined,
      role: "all",
      status: "active",
      page: 1,
      page_size: 25,
    });
  });

  it("prints the contact fallback, 'Never', and the credential state without a value", () => {
    expect(contactFor({ email: "", phone: "555-0103" })).toBe("555-0103");
    expect(contactFor({ email: "a@b.c", phone: "555-0103" })).toBe("a@b.c");
    expect(contactFor({ email: "", phone: "" })).toBe("—");
    expect(lastSignInLabel(null)).toBe("Never");
    expect(lastSignInLabel("2026-12-12T09:15:00+11:00")).toBe("12 Dec 2026, 09:15");

    const detail = staffDetail();
    expect(credentialLabel(detail.credentials.password)).toBe(
      "Set 1 Dec 2026, 11:30 by MARY MANAGER",
    );
    expect(credentialLabel(detail.credentials.pin)).toBe("Set");
    expect(lockoutLabel(detail.credentials.lockout)).toBe("Not locked");
    expect(
      lockoutLabel({ locked: true, locked_until: null, minutes_remaining: 1 }),
    ).toBe("Locked — 1 minute remaining");
  });
});
