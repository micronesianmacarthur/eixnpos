import { describe, expect, it } from "vitest";

import { backupRuns } from "../test/settings";
import {
  backupRunning,
  canWriteTab,
  didNotFinish,
  formatBytes,
  rateCell,
  readOnlyReason,
  tabFromHash,
  tabsFor,
} from "./settingsRules";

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
