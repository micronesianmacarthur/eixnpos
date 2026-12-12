import { describe, expect, it } from "vitest";

import { DASHBOARD_LIVE } from "../test/dashboard";
import {
  backupLine,
  buildRevenueChart,
  canExport,
  canStartBackup,
  chartDayLabel,
  chartDayLong,
  emptyPeriodText,
  moneyLabel,
  quantityText,
  sessionAge,
} from "./dashboard";

/**
 * The dashboard's display rules (PRD §2, §3, §4, §6; frontend.md §5).
 *
 * Nothing here computes a business figure: the age is a duration the server sent in seconds, the
 * quantities are strings trimmed for display, and every amount the chart prints comes from a
 * money string (`formatMoney`), never from arithmetic on a JS number.
 */

describe("the session band's age", () => {
  it("prints hours and minutes, and only whole hours when the minutes are zero", () => {
    expect(sessionAge(22625)).toEqual({ label: "6h 17m", aged: false });
    expect(sessionAge(3 * 3600)).toEqual({ label: "3h", aged: false });
    expect(sessionAge(90)).toEqual({ label: "1m", aged: false });
    expect(sessionAge(0)).toEqual({ label: "0m", aged: false });
  });

  it("marks a session past 24 hours as aged, which is what the warning style means", () => {
    expect(sessionAge(24 * 3600)).toEqual({ label: "24h", aged: true });
    expect(sessionAge(26 * 3600)).toEqual({ label: "26h", aged: true });
  });
});

describe("quantities and calendar labels", () => {
  it("trims trailing zeros for display and never for submission", () => {
    expect(quantityText("5.000")).toBe("5");
    expect(quantityText("2.500")).toBe("2.5");
    expect(quantityText("0.000")).toBe("0");
    expect(quantityText("12.000")).toBe("12");
  });

  it("relabels a shop-local day without re-deriving it from a Date", () => {
    expect(chartDayLabel("2026-11-07")).toBe("7 Nov");
    expect(chartDayLong("2026-11-07")).toBe("7 Nov 2026");
    expect(chartDayLabel("not-a-day")).toBe("not-a-day");
  });

  it("names the empty period the tab is showing", () => {
    expect(emptyPeriodText("today")).toBe("Nothing sold today yet.");
    expect(emptyPeriodText("week")).toBe("Nothing sold this week yet.");
    expect(emptyPeriodText("month")).toBe("Nothing sold this month yet.");
  });
});

describe("the backup card's line", () => {
  it("states a finished run, a young running one and a dead one differently", () => {
    expect(backupLine({ id: 1, at: "2026-12-12T02:14:00+11:00", status: "SUCCEEDED" })).toBe(
      "Backup 12 Dec 2026, 02:14 · SUCCEEDED",
    );
    expect(backupLine({ id: 1, at: "2026-12-12T13:00:00+11:00", status: "RUNNING" })).toBe(
      "Backup running — started 12 Dec 2026, 13:00",
    );
    expect(backupLine({ id: 1, at: "2026-12-12T13:00:00+11:00", status: "STALE" })).toBe(
      "Backup 12 Dec 2026, 13:00 · Backup did not finish",
    );
    expect(backupLine({ id: 1, at: "2026-12-12T12:00:00+11:00", status: "FAILED" })).toBe(
      "Backup 12 Dec 2026, 12:00 · FAILED",
    );
  });

  it("lets only a finished run be exported, and refuses a second run while one is going", () => {
    expect(canExport(null)).toBe(false);
    expect(canExport({ id: 1, at: "2026-12-12T02:14:00+11:00", status: "RUNNING" })).toBe(false);
    expect(canExport({ id: 1, at: "2026-12-12T02:14:00+11:00", status: "SUCCEEDED" })).toBe(true);

    expect(canStartBackup(null)).toBe(true);
    expect(canStartBackup({ id: 1, at: "2026-12-12T02:14:00+11:00", status: "RUNNING" })).toBe(
      false,
    );
    expect(canStartBackup({ id: 1, at: "2026-12-12T02:14:00+11:00", status: "STALE" })).toBe(true);
  });
});

describe("the 30-day chart model", () => {
  const chart = DASHBOARD_LIVE.chart;

  it("marks today's running bucket on the axis and keeps every zero-filled day", () => {
    const model = buildRevenueChart(chart, "USD", "#5D87FF");

    expect(model.partialIndex).toBe(chart.points.length - 1);
    expect(model.categories).toHaveLength(30);
    expect(model.categories.at(-1)).toBe("12 Dec (today, so far)");
    expect(model.categories[0]).toBe("13 Nov");
    expect(model.series[0]?.name).toBe("Revenue");
    expect(model.series[0]?.data).toHaveLength(30);
    // A zero-filled day plots as zero rather than a gap (PRD §4).
    expect(model.series[0]?.data).toContain(0);
  });

  it("formats the axis from money strings, and the tooltip from the point's own string", () => {
    const model = buildRevenueChart(chart, "USD", "#5D87FF");

    expect(moneyLabel("4310.25", "USD")).toBe("$4,310.25");
    expect(moneyLabel(4310.25, "USD")).toBe("$4,310.25");

    const custom = model.options.tooltip?.custom as (opts: { dataPointIndex: number }) => string;
    const last = custom({ dataPointIndex: chart.points.length - 1 });
    expect(last).toBe("12 Dec 2026 (today, so far) · $431.25 · 7 sales");

    const fullDay = custom({ dataPointIndex: 0 });
    expect(fullDay).toBe("13 Nov 2026 · $137.50 · 1 sale");
    expect(fullDay).not.toMatch(/today, so far/);
  });

  it("accepts a series with no partial point without inventing one", () => {
    const model = buildRevenueChart(
      {
        from: "2026-11-13",
        to: "2026-12-12",
        points: chart.points.map(({ day, revenue, sales }) => ({ day, revenue, sales })),
      },
      "USD",
      "#5D87FF",
    );

    expect(model.partialIndex).toBeNull();
    expect(model.categories.at(-1)).toBe("12 Dec");
  });
});
