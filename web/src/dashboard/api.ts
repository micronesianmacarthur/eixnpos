/**
 * The dashboard's network contract (dashboard spec §1, §6), written once for the screen and its
 * tests.
 *
 * Every shape here is what `dashboard.serializers` and `close.serializers` emit: money is a 2dp
 * **string**, quantities are 3dp strings, and every timestamp already carries the shop offset
 * (spec/README §3-§4). Nothing in this module computes a figure or parses an amount into a JS
 * `number` — `apiFetch` is the only transport (frontend.md §4), and the server is the only
 * authority for every card (frontend.md §5).
 *
 * The screen is one read plus the two actions the spec gives it: a backup run (`POST /api/backups`)
 * and a verified copy of that run's file (`POST /api/backups/{id}/export`). Closing the register
 * is a link, not a call (spec §6).
 */

import { apiFetch } from "../api/client";

/** The open session's band (§1, §2); every figure is net of voids and returns. */
export type DashboardSession = {
  /** `S-000012`. */
  ref: string;
  opened_at: string;
  opened_by: string;
  /** Server-computed, so the client never derives an age from the device clock (§1). */
  age_seconds: number;
  state: string;
  revenue: string;
  cash: string;
  card: string;
  on_account: { count: number; total: string };
};

/** The most recent posted session, shown when none is open (§1, PRD §2). */
export type LastSession = {
  ref: string;
  closed_at: string;
  closed_by: string;
  revenue: string;
};

/** One ranked row of a period's top five (§3). */
export type TopProduct = {
  sku: string;
  name: string;
  qty: string;
  revenue: string;
};

/** The three anchored periods the payload always carries (§3). */
export const TOP_PERIODS = ["today", "week", "month"] as const;
export type TopPeriod = (typeof TOP_PERIODS)[number];

/** One shop-local day of the 30-day series; `partial` marks today's running bucket (§4). */
export type ChartPoint = {
  day: string;
  revenue: string;
  sales: number;
  partial?: boolean;
};

export type DashboardChart = {
  from: string;
  to: string;
  points: ChartPoint[];
};

/**
 * The newest backup run reduced to what the card shows (§5).
 *
 * `id` is the run the card's **Export a copy** addresses; `at` is when the dump started, so a
 * running run and a finished one are labelled with the same instant.
 */
export type BackupState = {
  id: number;
  at: string;
  status: string;
};

/** The Stock alerts card's two figures, each Inventory's own count (spec §5, PRD §5). */
export type StockCounts = {
  /** Active, stocked products at `on_hand_qty <= 0`, whatever the minimum. */
  out: number;
  /** Active, stocked products with a positive minimum at or below it, excluding what is out. */
  low: number;
};

/** `GET /api/dashboard` — every card in one read (spec §1, decision D1). */
export type Dashboard = {
  as_of: string;
  session: DashboardSession | null;
  last_session: LastSession | null;
  top5: Record<TopPeriod, TopProduct[]>;
  chart: DashboardChart;
  stock: StockCounts;
  backup: BackupState | null;
};

/** A run as `POST /api/backups` answers it (close spec §6); the screen reads `id` and `status`. */
export type BackupRun = {
  id: number;
  started_at: string;
  finished_at: string | null;
  status: string;
  size_bytes: number | null;
  filename: string;
  trigger_source: string;
  triggered_by_id: number | null;
  triggered_by: string | null;
  error: string | null;
};

/** A verified copy: the file that was re-read and the SHA-256 it was proven to carry (close §6). */
export type BackupExport = {
  run_id: number;
  filename: string;
  size_bytes: number;
  sha256: string;
};

/** The approval modal's payload for a cashier's copy (spec §6, users PRD §4). */
export type ApprovalPayload = {
  approver_username: string;
  approver_pin: string;
};

/** `GET /api/dashboard` — the one read the whole screen is built from. */
export function fetchDashboard(): Promise<Dashboard> {
  return apiFetch<Dashboard>("/dashboard");
}

/**
 * `POST /api/backups` — **Back up now** (close spec §6). Every role may run one, and `source`
 * records which surface asked (app-settings spec §6.1 names `DASHBOARD`).
 */
export function startBackup(): Promise<BackupRun> {
  return apiFetch<BackupRun>("/backups", { method: "POST", body: { source: "DASHBOARD" } });
}

/**
 * `POST /api/backups/{id}/export` — **Export a copy** (close spec §6).
 *
 * A manager or admin exports directly; every other role's request carries the approval modal's
 * username and PIN, and the server answers `403 approval_required` until it does. The screen sends
 * the request either way and lets that refusal open the modal (dashboard spec §6).
 */
export function exportBackup(run: number, approval: ApprovalPayload | null): Promise<BackupExport> {
  return apiFetch<BackupExport>(`/backups/${run}/export`, {
    method: "POST",
    body: approval ?? {},
  });
}
