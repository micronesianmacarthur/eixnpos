/**
 * The settings page's rules: which tabs exist for a role, where the hash points, what a form does
 * with the seed's not-set phone, and how a run reads (app-settings PRD §4, §6, UI/UX; spec §5, §6).
 *
 * The tab matrix is PRD §4's, row for row. It decides what the screen *offers*; every route
 * behind a tab is gated again server-side (`app_settings.views`), because the matrix is an
 * affordance and the server is the control (frontend.md §3).
 */

import type { Role } from "../auth/session";
import type { BackupRun, RestoreStatus } from "./api";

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

// ------------------------------------------------------------------------------ the business form

/**
 * The seed's mark for a business field nobody has set yet (`app_settings.models.SEED_PHONE`).
 *
 * It is a *display* mark, not a value: a fresh install stores `phone = "—"` and the API returns it
 * as the number. Loading that into a field would let a Save persist it as the shop's phone, so
 * every form that edits the business starts empty and the required rule asks for the real number
 * (spec §1, §5). Email and website are nullable by design and carry no mark, so only the phone
 * needs this.
 */
export const SEED_NOT_SET = "—";

/**
 * The phone as a form holds it: the seed's "—" becomes empty; anything else is the operator's.
 *
 * One rule, both forms that edit the phone — the Business tab and the first-run card — so neither
 * can reintroduce the mark by reading `record.phone` straight into a field.
 */
export function phoneForForm(value: string): string {
  return value === SEED_NOT_SET ? "" : value;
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

// ------------------------------------------------------------------------------ the restore

/** The word the confirmation requires, typed exactly (app-settings PRD §6.6, close spec §6). */
export const RESTORE_CONFIRMATION = "RESTORE";

/**
 * How long a `RUNNING` record is believed to be a load in progress.
 *
 * Matches the server's own window (`close.services.restore.STALE_AFTER`, ten minutes — the same
 * freshness rule the run list applies to a dump): past it, the process that started the load is
 * gone — a reaped worker (ADR 0034 §5), a container restart — and the record is history. The shop
 * stays closed either way; what changes is that the panel stops pretending to be waiting and lets
 * the admin try another dump.
 */
export const RESTORE_STALE_AFTER_MS = 10 * 60 * 1000;

/** Whether the last `RUNNING` record is old enough to be a load that did not finish. */
export function restoreStalled(
  status: Pick<RestoreStatus, "state" | "started_at"> | null,
  nowMs: number,
): boolean {
  if (status?.state !== "RUNNING") {
    return false;
  }
  const started = status.started_at === null ? Number.NaN : Date.parse(status.started_at);
  return !Number.isFinite(started) || nowMs - started > RESTORE_STALE_AFTER_MS;
}

/** Whether a load is running: this screen's POST is in flight, or a fresh record says `RUNNING`. */
export function restoreRunning(
  status: Pick<RestoreStatus, "state" | "started_at"> | null,
  pending: boolean,
  nowMs: number = Date.now(),
): boolean {
  return pending || (status?.state === "RUNNING" && !restoreStalled(status, nowMs));
}

/**
 * What the panel says about the last attempt: the verified figures, or the failure and its way back.
 *
 * The figures are the moment the shop returns to — the sale count and the last sale number read
 * from the loaded database — so a successful restore states what it proved rather than "done"
 * (close spec §6, ADR 0033 clause 6). A failure states the load did not complete and names the
 * safety dump; the sticky maintenance banner beside it says the shop is still closed (§5).
 */
export function restoreOutcome(
  status: Pick<
    RestoreStatus,
    "state" | "filename" | "sale_count" | "last_sale_number" | "error" | "safety_dump"
  > | null,
): { tone: "success" | "error"; text: string } | null {
  if (status === null || status.state === "IDLE" || status.state === "RUNNING") {
    return null;
  }
  const file = status.filename ?? "the backup";
  if (status.state === "SUCCEEDED") {
    const count = status.sale_count ?? 0;
    const last = status.last_sale_number ?? 0;
    return {
      tone: "success",
      text: `Restored ${file}. The shop returns to ${count} sales, last sale number ${last}.`,
    };
  }
  const reason = status.error === null ? "the load did not complete." : status.error;
  const safety = status.safety_dump === null ? "" : ` The safety dump is ${status.safety_dump}.`;
  return { tone: "error", text: `${reason}${safety}` };
}

/** A category's rate-in-force cell: the 2dp string, or "No rate" (PRD §3). */
export function rateCell(rate: string | null): string {
  return rate === null ? "No rate" : `${rate}%`;
}
