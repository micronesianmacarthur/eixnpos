import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { REPORT, REPORT_EMPTY } from "../test/adjustments";
import { page } from "../test/inventory";
import { apiUrl, server } from "../test/msw";
import { cashier, renderApp } from "../test/render";
import { BOTTLE } from "../test/stock";
import type { VarianceReport } from "./adjustmentsApi";

/**
 * `/inventory/adjustments/report` — the variance report's summary, filters and page
 * (inventory-adjustments PRD "Reporting requirements", §13; spec §6, §8).
 */

let requests: URLSearchParams[] = [];
let answer: VarianceReport = REPORT;

beforeEach(() => {
  requests = [];
  answer = REPORT;
  server.use(
    http.get(apiUrl("/adjustments/report"), ({ request }) => {
      const url = new URL(request.url);
      requests.push(url.searchParams);
      return HttpResponse.json(answer);
    }),
    http.get(apiUrl("/products"), () => HttpResponse.json(page([BOTTLE], { page_size: 10 }))),
    http.get(apiUrl("/products/42"), () => HttpResponse.json(BOTTLE)),
  );
});

describe("the variance report", () => {
  it("shows the server's summary strip, one row per cause and the lines", async () => {
    renderApp({ route: "/inventory/adjustments/report" });

    const summary = await screen.findByTestId("report-summary");
    expect(summary).toHaveTextContent("Lost");
    expect(summary).toHaveTextContent("3");
    expect(summary).toHaveTextContent("Found");
    expect(summary).toHaveTextContent("4");
    expect(summary).toHaveTextContent("Net");
    expect(within(summary).getByTestId("summary-lost")).toHaveTextContent("3.60");
    expect(within(summary).getByTestId("summary-found")).toHaveTextContent("4.40");
    expect(within(summary).getByTestId("summary-net")).toHaveTextContent("0.80");

    // A row per cause code, zero included, so the strip does not move between periods.
    expect(within(summary).getByTestId("cause-row-BROKEN")).toHaveTextContent("-3");
    expect(within(summary).getByTestId("cause-row-MISSING")).toHaveTextContent("0");
    expect(within(summary).getByTestId("cause-row-OTHER")).toHaveTextContent("4.40");

    const lines = screen.getByTestId("report-lines");
    expect(lines).toHaveTextContent("ADJ-000004");
    expect(within(lines).getByTestId("report-line-81")).toHaveTextContent("BOTTLED WATER");
    expect(within(lines).getByTestId("report-line-81")).toHaveTextContent("Broken");
    expect(within(lines).getByTestId("report-line-83")).toHaveTextContent("CANNED BEANS");
  });

  it("defaults its range to the current month rather than all time", async () => {
    renderApp({ route: "/inventory/adjustments/report" });
    await screen.findByTestId("report-summary");

    const sent = requests.at(-1)!;
    expect(sent.get("from")).toMatch(/^\d{4}-\d{2}-01$/);
    expect(sent.get("to")).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it("sends the URL's filters and drops the page when one changes", async () => {
    renderApp({
      route:
        "/inventory/adjustments/report?from=2026-11-01&to=2026-11-30&cause=BROKEN&direction=LOSS&product=42&page=2",
    });
    await screen.findByTestId("report-summary");

    const sent = requests.at(-1)!;
    expect(sent.get("from")).toBe("2026-11-01");
    expect(sent.get("to")).toBe("2026-11-30");
    expect(sent.get("cause")).toBe("BROKEN");
    expect(sent.get("direction")).toBe("LOSS");
    expect(sent.get("product")).toBe("42");
    expect(sent.get("page")).toBe("2");

    // The product filter names the product it narrowed to, from the product read.
    expect(await screen.findByTestId("report-product")).toHaveTextContent("BOTTLED WATER");
  });

  it("changes the cause filter from the bar", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/adjustments/report?page=3" });
    await screen.findByTestId("report-summary");

    await user.click(screen.getByRole("combobox", { name: "Cause" }));
    await user.click(await screen.findByRole("option", { name: "Missing" }));

    await waitFor(() => {
      const sent = requests.at(-1)!;
      expect(sent.get("cause")).toBe("MISSING");
      expect(sent.get("page")).toBeNull();
    });
  });

  it("pages to the next page with the filters kept", async () => {
    const user = userEvent.setup();
    server.use(
      http.get(apiUrl("/adjustments/report"), ({ request }) => {
        const url = new URL(request.url);
        requests.push(url.searchParams);
        return HttpResponse.json({ ...REPORT, count: 60, pages: 3 });
      }),
    );
    renderApp({ route: "/inventory/adjustments/report?cause=OTHER" });
    await screen.findByTestId("report-summary");

    await user.click(screen.getByTestId("report-page-next"));

    await waitFor(() => {
      const sent = requests.at(-1)!;
      expect(sent.get("page")).toBe("2");
      expect(sent.get("cause")).toBe("OTHER");
    });
  });

  it("says so when the range holds no variance", async () => {
    answer = REPORT_EMPTY;
    renderApp({ route: "/inventory/adjustments/report" });

    expect(await screen.findByTestId("report-empty")).toHaveTextContent("No variance in this range.");
  });

  it("is readable by a cashier", async () => {
    renderApp({
      route: "/inventory/adjustments/report",
      session: { status: "authenticated", user: cashier() },
    });

    expect(await screen.findByTestId("report-summary")).toBeInTheDocument();
    expect(screen.getByTestId("report-lines")).toHaveTextContent("ADJ-000004");
  });
});
