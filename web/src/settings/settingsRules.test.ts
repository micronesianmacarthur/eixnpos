import { describe, expect, it } from "vitest";

import { backupRuns, RESTORE_IDLE } from "../test/settings";
import {
  backupRunning,
  canWriteTab,
  didNotFinish,
  formatBytes,
  phoneForForm,
  rateCell,
  readOnlyReason,
  restoreOutcome,
  restoreRunning,
  restoreStalled,
  SEED_NOT_SET,
  tabFromHash,
  tabsFor,
} from "./settingsRules";

/** A fixed instant for the restore's freshness rule, so "30 minutes" is testable. */
const NOW = "2026-12-14T22:00:00+11:00";

/**
 * The settings page's tab matrix and run-reading rules (app-settings PRD §4, §6; spec §5).
 *
 * The matrix is the PRD's, row for row: a manager never sees Denominations, reads Localisation
 * and Tax without writing them, and writes the other four; an admin writes everything.
 */
describe("the settings tab matrix", () => {
  it("hides Denominations from a manager and shows all eight tabs to an admin", () => {
    expect(tabsFor("MANAGER")).toEqual([
      "business",
      "localisation",
      "tax",
      "defaults",
      "interface",
      "security",
      "backups",
    ]);
    expect(tabsFor("ADMIN")).toHaveLength(8);
    expect(tabsFor("ADMIN")).toContain("denominations");
    expect(tabsFor("CASHIER")).toHaveLength(7);
  });

  it("keeps Localisation, Tax and Denominations admin-write", () => {
    expect(canWriteTab("MANAGER", "localisation")).toBe(false);
    expect(canWriteTab("MANAGER", "tax")).toBe(false);
    expect(canWriteTab("MANAGER", "denominations")).toBe(false);
    expect(canWriteTab("MANAGER", "business")).toBe(true);
    expect(canWriteTab("MANAGER", "defaults")).toBe(true);
    expect(canWriteTab("MANAGER", "interface")).toBe(true);
    expect(canWriteTab("MANAGER", "security")).toBe(true);
    expect(canWriteTab("ADMIN", "tax")).toBe(true);
    expect(canWriteTab("CASHIER", "business")).toBe(false);
  });

  it("deep-links the hash it knows, and falls back for one the role cannot open", () => {
    expect(tabFromHash("#tax", "MANAGER")).toBe("tax");
    expect(tabFromHash("#denominations", "MANAGER")).toBe("business");
    expect(tabFromHash("#denominations", "ADMIN")).toBe("denominations");
    expect(tabFromHash("", "ADMIN")).toBe("business");
  });

  it("explains a manager's read-only tab in one sentence", () => {
    expect(readOnlyReason("MANAGER", "tax")).toContain("only an admin");
    expect(readOnlyReason("ADMIN", "tax")).toBeNull();
    expect(readOnlyReason("MANAGER", "business")).toBeNull();
  });
});

describe("the backup run list's reading rules", () => {
  it("marks a RUNNING row older than ten minutes as not finished", () => {
    const [abandoned, fresh, succeeded] = backupRuns();
    const now = Date.now();
    expect(didNotFinish(abandoned!, now)).toBe(true);
    expect(didNotFinish(fresh!, now)).toBe(false);
    expect(didNotFinish(succeeded!, now)).toBe(false);
    expect(backupRunning([abandoned!, fresh!])).toBe(true);
    expect(backupRunning([succeeded!])).toBe(false);
  });

  it("renders sizes and a missing rate without inventing numbers", () => {
    expect(formatBytes(null)).toBe("—");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2 * 1024 * 1024)).toBe("2.0 MB");
    expect(rateCell("0.00")).toBe("0.00%");
    expect(rateCell(null)).toBe("No rate");
  });
});

/**
 * The restore's two sentences (app-settings PRD §6.6, ADR 0033 §5, §6): a success states the
 * figures it verified, and a failure names the safety dump instead of claiming to have worked.
 */
describe("the restore panel's reading rules", () => {
  it("says nothing before a restore and nothing while one is running", () => {
    expect(restoreOutcome(null)).toBeNull();
    expect(restoreOutcome({ ...RESTORE_IDLE })).toBeNull();
    expect(restoreOutcome({ ...RESTORE_IDLE, state: "RUNNING" })).toBeNull();
    expect(restoreRunning(null, false)).toBe(false);
    expect(
      restoreRunning(
        { ...RESTORE_IDLE, state: "RUNNING", started_at: NOW },
        false,
        Date.parse(NOW),
      ),
    ).toBe(true);
    expect(restoreRunning({ ...RESTORE_IDLE, state: "SUCCEEDED" }, true)).toBe(true);
  });

  it("stops waiting on a RUNNING record older than the server's window", () => {
    const old = {
      ...RESTORE_IDLE,
      state: "RUNNING",
      started_at: "2026-12-14T20:00:00+11:00",
    };
    const now = Date.parse("2026-12-14T22:00:00+11:00");
    expect(restoreStalled(old, now)).toBe(true);
    expect(restoreRunning(old, false, now)).toBe(false);
    const fresh = { ...old, started_at: "2026-12-14T21:50:00+11:00" };
    expect(restoreStalled(fresh, now)).toBe(false);
    expect(restoreRunning(fresh, false, now)).toBe(true);
    expect(restoreStalled({ ...RESTORE_IDLE, state: "FAILED" }, now)).toBe(false);
  });

  it("states the verified sale count and last sale number on success", () => {
    expect(
      restoreOutcome({
        ...RESTORE_IDLE,
        state: "SUCCEEDED",
        filename: "eixnpos-20261214-220000.sql",
        sale_count: 1284,
        last_sale_number: 1290,
      }),
    ).toEqual({
      tone: "success",
      text: "Restored eixnpos-20261214-220000.sql. The shop returns to 1284 sales, last sale number 1290.",
    });
  });

  it("names the safety dump on failure, and never reports a success", () => {
    expect(
      restoreOutcome({
        ...RESTORE_IDLE,
        state: "FAILED",
        filename: "eixnpos-20261214-220000.sql",
        safety_dump: "eixnpos-20261214-220100.sql",
        error: "The restore did not complete: the load exited with status 1",
      }),
    ).toEqual({
      tone: "error",
      text: "The restore did not complete: the load exited with status 1 The safety dump is eixnpos-20261214-220100.sql.",
    });
  });
});

describe("phoneForForm", () => {
  it("empties the seed's mark and leaves every real number as it is", () => {
    expect(phoneForForm(SEED_NOT_SET)).toBe("");
    expect(phoneForForm("")).toBe("");
    expect(phoneForForm("555-0100")).toBe("555-0100");
    expect(phoneForForm("+691 320 1234")).toBe("+691 320 1234");
  });
});
