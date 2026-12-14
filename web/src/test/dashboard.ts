/**
 * The dashboard's fixtures, shaped exactly as `dashboard.serializers` answers
 * (dashboard spec §1-§5) and as `close.serializers` answers the two backup actions (§6).
 *
 * The chart is 30 points ending 2026-12-12, zero-filled on every seventh day, and only the last
 * point carries `partial: true` — the way the server marks today's running bucket. Money is a
 * 2dp string everywhere, and the three top-5 periods hold different rows so a tab switch is
 * observable rather than inferred.
 */

import type {
  BackupExport,
  BackupRun,
  ChartPoint,
  Dashboard,
  TopProduct,
} from "../dashboard/api";

/** 30 local days ending 2026-12-12, with a quiet day every seventh slot. */
function series(): ChartPoint[] {
  const end = Date.UTC(2026, 11, 12);
  return Array.from({ length: 30 }, (_, index) => {
    const day = new Date(end - (29 - index) * 86_400_000).toISOString().slice(0, 10);
    if (index === 29) {
      return { day, revenue: "431.25", sales: 7, partial: true };
    }
    if (index % 7 === 3) {
      return { day, revenue: "0.00", sales: 0 };
    }
    const revenue = ((index + 1) * 137.5).toFixed(2);
    return { day, revenue, sales: index + 1 };
  });
}

const TODAY: TopProduct[] = [
  { sku: "BEV-0001", name: "Coffee beans", qty: "5.000", revenue: "50.00" },
  { sku: "BEV-0002", name: "Oat milk", qty: "3.500", revenue: "26.25" },
  { sku: "SNK-0001", name: "Salted crisps", qty: "2.000", revenue: "8.00" },
  { sku: "HOM-0001", name: "Dish soap", qty: "1.000", revenue: "4.50" },
  { sku: "BEV-0003", name: "Green tea", qty: "1.000", revenue: "4.00" },
];

const WEEK: TopProduct[] = [
  { sku: "HOM-0001", name: "Dish soap", qty: "21.000", revenue: "94.50" },
  { sku: "BEV-0001", name: "Coffee beans", qty: "18.000", revenue: "180.00" },
  { sku: "SNK-0001", name: "Salted crisps", qty: "12.000", revenue: "48.00" },
  { sku: "BEV-0002", name: "Oat milk", qty: "9.500", revenue: "71.25" },
  { sku: "TOB-0001", name: "Rolling papers", qty: "6.000", revenue: "12.00" },
];

const MONTH: TopProduct[] = [
  { sku: "BEV-0001", name: "Coffee beans", qty: "84.000", revenue: "840.00" },
  { sku: "HOM-0001", name: "Dish soap", qty: "63.000", revenue: "283.50" },
  { sku: "BEV-0002", name: "Oat milk", qty: "41.500", revenue: "311.25" },
  { sku: "SNK-0001", name: "Salted crisps", qty: "37.000", revenue: "148.00" },
  { sku: "TOB-0001", name: "Rolling papers", qty: "22.000", revenue: "44.00" },
];

export const DASHBOARD_LIVE: Dashboard = {
  as_of: "2026-12-12T14:32:05+11:00",
  session: {
    ref: "S-000012",
    opened_at: "2026-12-12T08:05:00+11:00",
    opened_by: "Carl Cashier",
    age_seconds: 22625,
    state: "OPEN",
    revenue: "4310.25",
    cash: "2810.00",
    card: "900.25",
    on_account: { count: 6, total: "600.00" },
  },
  last_session: {
    ref: "S-000011",
    closed_at: "2026-12-11T18:40:00+11:00",
    closed_by: "Mary Manager",
    revenue: "1950.00",
  },
  top5: { today: TODAY, week: WEEK, month: MONTH },
  chart: { from: "2026-11-13", to: "2026-12-12", points: series() },
  stock: { out: 1, low: 4 },
  backup: { id: 9, at: "2026-12-12T02:14:00+11:00", status: "SUCCEEDED" },
};

/** The shop after a close: nothing open, the posted session read-only (PRD §2, acceptance 4). */
export const DASHBOARD_CLOSED: Dashboard = {
  ...DASHBOARD_LIVE,
  session: null,
  stock: { out: 0, low: 0 },
};

/** A dead `RUNNING` run: the server already read it as `STALE` (spec §5, D4). */
export const DASHBOARD_STALE_BACKUP: Dashboard = {
  ...DASHBOARD_LIVE,
  backup: { id: 11, at: "2026-12-12T13:00:00+11:00", status: "STALE" },
};

/** A failed run, which the card shows with Retry (PRD §6). */
export const DASHBOARD_FAILED_BACKUP: Dashboard = {
  ...DASHBOARD_LIVE,
  backup: { id: 12, at: "2026-12-12T12:00:00+11:00", status: "FAILED" },
};

/**
 * The whole-payload "nothing has happened yet" state. `setup.ts` serves it under every test that
 * renders `/dashboard` for another reason, so those tests never depend on a card's figures.
 */
export const DASHBOARD_EMPTY: Dashboard = {
  as_of: "2026-12-12T14:32:05+11:00",
  session: null,
  last_session: null,
  top5: { today: [], week: [], month: [] },
  chart: {
    from: "2026-11-13",
    to: "2026-12-12",
    points: series().map((point) => ({ ...point, revenue: "0.00", sales: 0, partial: point.partial })),
  },
  stock: { out: 0, low: 0 },
  backup: null,
};

/** `POST /api/backups` answers the `RUNNING` row it wrote (close spec §6). */
export const BACKUP_RUN: BackupRun = {
  id: 13,
  started_at: "2026-12-12T14:33:10+11:00",
  finished_at: null,
  status: "RUNNING",
  size_bytes: null,
  filename: "eixnpos-2026.12.12-033310.sql",
  trigger_source: "DASHBOARD",
  triggered_by_id: 2,
  triggered_by: "Mary Manager",
  error: null,
};

/** `POST /api/backups/{id}/export` answers a copy it re-read and hashed (decision K5). */
export const BACKUP_EXPORT: BackupExport = {
  run_id: 9,
  filename: "eixnpos-2026.12.12-021400.sql",
  size_bytes: 2048,
  sha256: "9f2c4a7d0b1e83c65a4d7f9012b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5",
};
