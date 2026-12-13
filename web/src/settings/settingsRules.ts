/**
 * The settings page's rules: which tabs exist for a role, where the hash points and how a run
 * reads (app-settings PRD §4, §6, UI/UX; spec §5, §6).
 *
 * The tab matrix is PRD §4's, row for row. It decides what the screen *offers*; every route
 * behind a tab is gated again server-side (`app_settings.views`), because the matrix is an
 * affordance and the server is the control (frontend.md §3).
 */

import type { Role } from "../auth/session";
import type { BackupRun } from "./api";

export type SettingsTab =
  | "business"
  | "localisation"
  | "tax"
  | "defaults"
  | "interface"
  | "security"
  | "backups"
  | "denominations";

/** The PRD's order, which is also the menu order (app-settings PRD §4). */
export const TAB_ORDER: readonly SettingsTab[] = [
  "business",
  "localisation",
  "tax",
  "defaults",
  "interface",
  "security",
  "backups",
  "denominations",
];

export const TAB_LABEL: Readonly<Record<SettingsTab, string>> = {
  business: "Business",
  localisation: "Localisation",
  tax: "Tax",
  defaults: "Defaults",
  interface: "Interface",
  security: "Security",
  backups: "Backups",
  denominations: "Denominations",
};

/** The tabs a role may open at all: a manager never sees Denominations (PRD §4). */
export function tabsFor(role: Role | undefined): SettingsTab[] {
  if (role === "ADMIN") {
    return [...TAB_ORDER];
  }
  return TAB_ORDER.filter((tab) => tab !== "denominations");
}

/** The tabs a role may write: Localisation and Tax are admin-only, Denominations admin-only. */
export function canWriteTab(role: Role | undefined, tab: SettingsTab): boolean {
  if (role === "ADMIN") {
    return true;
  }
  if (role !== "MANAGER") {
    return false;
  }
  return tab !== "localisation" && tab !== "tax" && tab !== "denominations";
}

/** The tab a `#hash` names, falling back to the first the role may open. */
export function tabFromHash(hash: string, role: Role | undefined): SettingsTab {
  const name = hash.replace(/^#/, "").trim() as SettingsTab;
  const allowed = tabsFor(role);
  return allowed.includes(name) ? name : (allowed[0] ?? "business");
}

/** Why a manager's read-only tab has no inputs (PRD §4 note ³, §UI). */
export function readOnlyReason(role: Role | undefined, tab: SettingsTab): string | null {
  if (role === "ADMIN") {
    return null;
  }
  if (tab === "localisation") {
    return "A manager reads the shop's timezone and currency but only an admin changes them.";
  }
  if (tab === "tax") {
    return "A manager reads the tax bands and their rate history; only an admin changes them.";
  }
  if (tab === "denominations") {
    return "Only an admin manages the denomination set.";
  }
  return null;
}

/** A `RUNNING` row older than ten minutes "did not finish" (PRD §6.1). */
export function didNotFinish(run: Pick<BackupRun, "status" | "started_at">, nowMs: number): boolean {
  if (run.status !== "RUNNING") {
    return false;
  }
  const started = Date.parse(run.started_at);
  return Number.isFinite(started) && nowMs - started > 10 * 60 * 1000;
}

/** The run list's size cell: bytes as KB/MB/GB, or "—" before the dump finishes. */
export function formatBytes(bytes: number | null): string {
  if (bytes === null || !Number.isFinite(bytes)) {
    return "—";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${units[unit]}`;
}

/** The trigger button is disabled while a run is `RUNNING` (PRD §6.2). */
export function backupRunning(runs: readonly BackupRun[]): boolean {
  return runs.some((run) => run.status === "RUNNING");
}

/** A category's rate-in-force cell: the 2dp string, or "No rate" (PRD §3). */
export function rateCell(rate: string | null): string {
  return rate === null ? "No rate" : `${rate}%`;
}
