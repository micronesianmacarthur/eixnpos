/**
 * The dashboard's display arithmetic — and nothing that is a business figure.
 *
 * Three kinds of thing live here, all of them presentation:
 *
 * 1. **Session age.** The server sends `age_seconds`, so the client formats a duration rather than
 *    reading the device clock (spec §1, frontend.md §5). Past 24 hours the age is the warning the
 *    PRD asks to be visible (PRD §2, ADR 0005 §Consequences).
 * 2. **Quantity and day labels.** Quantities are 3dp strings whose trailing zeros are trimmed for
 *    display only (frontend.md §5); chart days are `YYYY-MM-DD` labels the server already bucketed
 *    in the shop's zone, so they are rendered as text, never re-derived from a `Date`.
 * 3. **The chart model.** ApexCharts plots numbers, so the series is the parsed decimal of each
 *    point (display only, ADR 0013): every figure a person reads — axis, tooltip, table — is
 *    formatted from the point's own money **string**. The authoritative values never leave the
 *    server (§5).
 */

import type { ApexOptions } from "apexcharts";

import { formatMoney, parseMoney } from "../money/money";
import { formatShopDateTime } from "../time/time";
import type { BackupState, ChartPoint, DashboardChart, TopPeriod } from "./api";

const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
] as const;

/** The 24-hour mark ADR 0005 makes visible. */
const AGED_AFTER_SECONDS = 24 * 60 * 60;

/** `3h 20m`, `26h`, `12m` — a duration, not a wall clock (PRD §2). */
export function sessionAge(ageSeconds: number): { label: string; aged: boolean } {
  const seconds = Math.max(0, Math.trunc(ageSeconds));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const label =
    hours >= 1 ? (minutes > 0 ? `${hours}h ${minutes}m` : `${hours}h`) : `${minutes}m`;
  return { label, aged: seconds >= AGED_AFTER_SECONDS };
}

/** `"5.000"` → `"5"`, `"2.500"` → `"2.5"` — display only, never the submitted value (§5). */
export function quantityText(quantity: string): string {
  const trimmed = quantity.trim();
  const [whole = "0", fraction] = trimmed.split(".");
  if (!fraction) {
    return whole;
  }
  const significant = fraction.replace(/0+$/, "");
  return significant === "" ? whole : `${whole}.${significant}`;
}

/** `"2026-11-07"` → `"7 Nov"`; the day is already the shop's, so it is only relabelled. */
export function chartDayLabel(day: string): string {
  const [, month, date] = day.split("-").map(Number);
  if (!month || !date || month < 1 || month > 12) {
    return day;
  }
  return `${date} ${MONTHS[month - 1]}`;
}

/** `"2026-11-07"` → `"7 Nov 2026"`, the tooltip's date. */
export function chartDayLong(day: string): string {
  const [year] = day.split("-").map(Number);
  return year ? `${chartDayLabel(day)} ${year}` : chartDayLabel(day);
}

/** The period tabs' labels (PRD §3). */
export const PERIOD_LABELS: Readonly<Record<TopPeriod, string>> = {
  today: "Today",
  week: "This week",
  month: "This month",
};

/** `"Nothing sold today yet."`, naming the period the empty tab is showing (PRD §3). */
export function emptyPeriodText(period: TopPeriod): string {
  switch (period) {
    case "today":
      return "Nothing sold today yet.";
    case "week":
      return "Nothing sold this week yet.";
    case "month":
      return "Nothing sold this month yet.";
  }
}

/** The one line the backup card prints for a run (PRD §6, spec §5). */
export function backupLine(backup: BackupState): string {
  const at = formatShopDateTime(backup.at);
  switch (backup.status) {
    case "RUNNING":
      return `Backup running — started ${at}`;
    case "STALE":
      return `Backup ${at} · Backup did not finish`;
    default:
      return `Backup ${at} · ${backup.status}`;
  }
}

/** Can **Export a copy** address this run? Only a finished, successful dump has a file (close §6). */
export function canExport(backup: BackupState | null): boolean {
  return backup !== null && backup.status === "SUCCEEDED";
}

/** Can **Back up now** start a run? One run at a time is the database's rule (close §6, K4). */
export function canStartBackup(backup: BackupState | null): boolean {
  return backup === null || backup.status !== "RUNNING";
}

/** The tooltip's sentence: date, revenue from the point's own string, and the sale count (PRD §4). */
export function chartTooltipText(points: ChartPoint[], index: number, currency: string): string {
  const point = points[index];
  if (!point) {
    return "";
  }
  const when = point.partial ? `${chartDayLong(point.day)} (today, so far)` : chartDayLong(point.day);
  const sales = point.sales === 1 ? "1 sale" : `${point.sales} sales`;
  return `${when} · ${formatMoney(point.revenue, currency)} · ${sales}`;
}

/** An axis tick or a number ApexCharts hands a formatter, rendered as shop money (§4, §9). */
export function moneyLabel(value: string | number, currency: string): string {
  return formatMoney(typeof value === "number" ? value.toFixed(2) : value, currency);
}

export type RevenueChartModel = {
  series: { name: string; data: number[] }[];
  categories: string[];
  options: ApexOptions;
  /** The index of today's running bucket, or `null` when the series carries no partial day. */
  partialIndex: number | null;
};

/**
 * The 30-day area chart, from the points the server sent (§4).
 *
 * `data` is display geometry only: each value is the parsed decimal of the point's money string,
 * printed through `toFixed(2)` before ApexCharts sees a number, and every text the operator reads
 * is formatted from the original string. Today's bucket is marked in its category (the axis label
 * reads `… (today, so far)`) and in the tooltip.
 */
export function buildRevenueChart(
  chart: DashboardChart,
  currency: string,
  color: string,
): RevenueChartModel {
  const { points } = chart;
  const partialIndex = points.findIndex((point) => point.partial === true);
  const categories = points.map((point, index) =>
    index === partialIndex ? `${chartDayLabel(point.day)} (today, so far)` : chartDayLabel(point.day),
  );
  const data = points.map((point) => Number(parseMoney(point.revenue).toFixed(2)));

  const options: ApexOptions = {
    chart: {
      type: "area",
      toolbar: { show: false },
      animations: { enabled: false },
      background: "transparent",
      fontFamily: "inherit",
    },
    colors: [color],
    dataLabels: { enabled: false },
    stroke: { curve: "smooth", width: 2 },
    fill: { type: "gradient", gradient: { opacityFrom: 0.35, opacityTo: 0.02 } },
    grid: { strokeDashArray: 3, borderColor: "rgba(0, 0, 0, 0.12)" },
    xaxis: {
      categories,
      tickAmount: 6,
      labels: { rotate: 0, hideOverlappingLabels: true },
      axisBorder: { show: false },
      axisTicks: { show: false },
    },
    yaxis: {
      labels: { formatter: (value: number) => moneyLabel(value, currency) },
    },
    tooltip: {
      custom: ({ dataPointIndex }: { dataPointIndex: number }) =>
        chartTooltipText(points, dataPointIndex, currency),
    },
  };

  return {
    series: [{ name: "Revenue", data }],
    categories,
    options,
    partialIndex: partialIndex === -1 ? null : partialIndex,
  };
}
