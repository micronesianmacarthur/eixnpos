import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { focusManager } from "@tanstack/react-query";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  BACKUP_EXPORT,
  BACKUP_RUN,
  DASHBOARD_CLOSED,
  DASHBOARD_EMPTY,
  DASHBOARD_FAILED_BACKUP,
  DASHBOARD_LIVE,
  DASHBOARD_STALE_BACKUP,
} from "../test/dashboard";
import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, manager, renderApp, signedIn } from "../test/render";
import { buildTheme } from "../theme";
import type { Dashboard } from "./api";

/**
 * `/dashboard` — every card from the one payload (PRD dashboard §1-§9, spec §1-§6).
 *
 * The card's test list, row for row: the no-session band with the last closed session, the three
 * top-5 periods, the partial chart point (and its table twin), the stale backup wording, Back up
 * now → refresh, the cashier's approval path, and refetch on window focus. The chart is mocked at
 * the component boundary because what matters here is the model it is handed; ApexCharts' own
 * SVG output is not this screen's contract.
 */

const apex = vi.hoisted(() => ({ renders: [] as Record<string, any>[] }));

vi.mock("react-apexcharts", async () => {
  const { createElement } = await import("react");
  return {
    default: (props: Record<string, any>) => {
      apex.renders.push(props);
      return createElement("div", { "data-testid": "apex-chart" });
    },
  };
});

function serveDashboard(payload: Dashboard) {
  server.use(http.get(apiUrl("/dashboard"), () => HttpResponse.json(payload)));
}

beforeEach(() => {
  apex.renders.length = 0;
});

/** The shop's currency arrives from `/api/shop`; until it does every amount renders as `…`. */
async function showsMoney(testId: string, text: string) {
  await waitFor(() => expect(screen.getByTestId(testId)).toHaveTextContent(text));
}

describe("the dashboard's session band", () => {
  it("shows the open session's reference, who opened it, its age and its net figures", async () => {
    serveDashboard(DASHBOARD_LIVE);
    renderApp({ route: "/dashboard" });

    await screen.findByTestId("session-band");

    expect(screen.getByTestId("session-ref")).toHaveTextContent("S-000012");
    expect(screen.getByTestId("session-opened")).toHaveTextContent(
      "Opened 12 Dec 2026, 08:05 by Carl Cashier",
    );
    expect(screen.getByTestId("session-age")).toHaveTextContent("open 6h 17m");

    await showsMoney("session-revenue", "$4,310.25");
    await showsMoney("session-cash", "$2,810.00");
    await showsMoney("session-card", "$900.25");
    expect(screen.getByTestId("session-on-account")).toHaveTextContent("6 sales");
    await showsMoney("session-on-account", "$600.00");

    expect(screen.getByText("Revenue · this session")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Close" })).toHaveAttribute("href", "/close");
    expect(screen.getByTestId("as-of")).toHaveTextContent("Figures as of 12 Dec 2026, 14:32");
  });

  it("says No session open, offers the till, and shows the last closed session — never a spinner", async () => {
    serveDashboard(DASHBOARD_CLOSED);
    renderApp({ route: "/dashboard" });

    expect(await screen.findByTestId("no-session")).toHaveTextContent("No session open");
    expect(screen.queryByTestId("session-revenue")).not.toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Close" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open a session at the till" })).toHaveAttribute(
      "href",
      "/sale",
    );

    const last = screen.getByTestId("last-session");
    expect(last).toHaveTextContent("S-000011");
    expect(last).toHaveTextContent("closed 11 Dec 2026, 18:40 by Mary Manager");
    await waitFor(() => expect(last).toHaveTextContent("$1,950.00"));
  });

  it("marks a session older than 24 hours with the warning style", async () => {
    serveDashboard({
      ...DASHBOARD_LIVE,
      session: DASHBOARD_LIVE.session === null ? null : { ...DASHBOARD_LIVE.session, age_seconds: 26 * 3600 },
    });
    renderApp({ route: "/dashboard" });

    const age = await screen.findByTestId("session-age");
    expect(age).toHaveTextContent("open 26h");
    expect(age.className).toMatch(/Warning/);
  });
});

describe("the top-5 card", () => {
  it("switches between the server's three periods without asking for another list", async () => {
    const user = userEvent.setup();
    serveDashboard(DASHBOARD_LIVE);
    renderApp({ route: "/dashboard" });

    await screen.findByTestId("top5-card");
    const tablist = screen.getByRole("tablist", { name: "Top 5 period" });
    const tabs = within(tablist).getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual(["Today", "This week", "This month"]);
    expect(within(tablist).getByRole("tab", { name: "Today" })).toHaveAttribute(
      "aria-selected",
      "true",
    );

    // Today's ranking.
    expect(screen.getByTestId("top5-row-1")).toHaveTextContent("Coffee beans");
    expect(screen.getByTestId("top5-row-1")).toHaveTextContent("5");

    await user.click(within(tablist).getByRole("tab", { name: "This week" }));
    expect(screen.getByTestId("top5-row-1")).toHaveTextContent("Dish soap");
    expect(screen.getByTestId("top5-row-1")).toHaveTextContent("21");
    expect(screen.getByRole("table", { name: "Top 5 products, This week" })).toBeInTheDocument();

    await user.click(within(tablist).getByRole("tab", { name: "This month" }));
    expect(screen.getByTestId("top5-row-1")).toHaveTextContent("Coffee beans");
    expect(screen.getByTestId("top5-row-1")).toHaveTextContent("84");
    await showsMoney("top5-row-1", "$840.00");
  });

  it("names the period when the list is empty", async () => {
    serveDashboard({ ...DASHBOARD_LIVE, top5: { ...DASHBOARD_LIVE.top5, month: [] } });
    renderApp({ route: "/dashboard" });

    await screen.findByTestId("top5-card");
    await userEvent.click(screen.getByRole("tab", { name: "This month" }));

    expect(screen.getByTestId("top5-empty")).toHaveTextContent("Nothing sold this month yet.");
  });
});

describe("the 30-day chart", () => {
  it("hands ApexCharts the points the server sent and marks today's partial bucket", async () => {
    serveDashboard(DASHBOARD_LIVE);
    renderApp({ route: "/dashboard" });

    await screen.findByTestId("apex-chart");
    const props = apex.renders.at(-1);
    expect(props).toBeDefined();

    const series = props!.series as { name: string; data: number[] }[];
    expect(series[0]?.data).toHaveLength(30);
    expect(series[0]?.data.at(-1)).toBe(431.25);

    const options = props!.options as {
      xaxis: { categories: string[] };
      yaxis: { labels: { formatter: (value: number) => string } };
      tooltip: { custom: (opts: { dataPointIndex: number }) => string };
    };
    expect(options.xaxis.categories.at(-1)).toBe("12 Dec (today, so far)");
    expect(options.yaxis.labels.formatter(4310.25)).toBe("$4,310.25");
    expect(options.tooltip.custom({ dataPointIndex: 29 })).toBe(
      "12 Dec 2026 (today, so far) · $431.25 · 7 sales",
    );
  });

  it("keeps the 30 values in a keyboard-reachable table behind a disclosure", async () => {
    const user = userEvent.setup();
    serveDashboard(DASHBOARD_LIVE);
    renderApp({ route: "/dashboard" });

    await screen.findByTestId("apex-chart");
    const toggle = screen.getByRole("button", { name: "Show the daily totals" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    await user.click(toggle);

    const table = screen.getByRole("table", { name: "Revenue per day, last 30 days" });
    expect(within(table).getAllByRole("row")).toHaveLength(31);
    const lastRow = screen.getByTestId("chart-row-2026-12-12");
    expect(lastRow).toHaveTextContent("12 Dec 2026 (today, so far)");
    await waitFor(() => expect(lastRow).toHaveTextContent("$431.25"));
  });

  it("says there were no sales over a flat line of zeroes", async () => {
    serveDashboard(DASHBOARD_EMPTY);
    renderApp({ route: "/dashboard" });

    await screen.findByTestId("apex-chart");
    expect(screen.getByText("No sales in the last 30 days.")).toBeInTheDocument();
    const series = apex.renders.at(-1)?.series as { data: number[] }[];
    expect(new Set(series[0]?.data)).toEqual(new Set([0]));
  });

  it("re-renders the chart when its container resizes", async () => {
    class ObservingResizeObserver {
      static instances: ObservingResizeObserver[] = [];
      readonly callback: ResizeObserverCallback;
      constructor(callback: ResizeObserverCallback) {
        this.callback = callback;
        ObservingResizeObserver.instances.push(this);
      }
      observe(): void {}
      unobserve(): void {}
      disconnect(): void {}
      trigger(width: number): void {
        this.callback(
          [{ contentRect: { width } } as ResizeObserverEntry],
          this as unknown as ResizeObserver,
        );
      }
    }
    const original = globalThis.ResizeObserver;
    globalThis.ResizeObserver = ObservingResizeObserver as unknown as typeof ResizeObserver;

    try {
      serveDashboard(DASHBOARD_LIVE);
      renderApp({ route: "/dashboard" });
      await screen.findByTestId("apex-chart");

      expect(apex.renders.at(-1)?.width).toBe("100%");

      const observer = ObservingResizeObserver.instances.at(-1);
      expect(observer).toBeDefined();
      act(() => observer!.trigger(640));
      await waitFor(() => expect(apex.renders.at(-1)?.width).toBe(640));

      act(() => observer!.trigger(900));
      await waitFor(() => expect(apex.renders.at(-1)?.width).toBe(900));
    } finally {
      globalThis.ResizeObserver = original;
    }
  });
});

describe("the stock alerts card", () => {
  /** jsdom serialises computed colours as `rgb(...)`; the palette is written in hex. */
  function asRgb(hex: string): string {
    const value = hex.replace("#", "");
    const [r, g, b] = [0, 2, 4].map((offset) => parseInt(value.slice(offset, offset + 2), 16));
    return `rgb(${r}, ${g}, ${b})`;
  }

  const theme = buildTheme("light");

  it("shows out first in the error colour and low in the warning colour, each linking to its filtered catalogue", async () => {
    serveDashboard(DASHBOARD_LIVE);
    renderApp({ route: "/dashboard" });

    const card = await screen.findByTestId("stock-alerts-card");
    expect(screen.getByRole("region", { name: "Stock alerts" })).toBe(card);
    expect(within(card).getByRole("heading", { level: 2, name: "Stock alerts" })).toBeInTheDocument();

    const out = within(card).getByTestId("stock-out");
    const low = within(card).getByTestId("stock-low");

    // The server's two numbers, not anything the client counted.
    expect(out).toHaveTextContent("1");
    expect(low).toHaveTextContent("4");
    expect(getComputedStyle(out).color).toBe(asRgb(theme.palette.error.main));
    expect(getComputedStyle(low).color).toBe(asRgb(theme.palette.warning.main));

    // Out of stock leads: it is the figure that stops a sale (PRD §5).
    expect(out.compareDocumentPosition(low) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    expect(within(card).getByRole("link", { name: "Out of stock, 1" })).toHaveAttribute(
      "href",
      "/inventory?stock=out",
    );
    expect(within(card).getByRole("link", { name: "Low stock, 4" })).toHaveAttribute(
      "href",
      "/inventory?stock=low",
    );
  });

  it("renders both zero as one calm line in the success colour, not two zeroes", async () => {
    serveDashboard(DASHBOARD_CLOSED);
    renderApp({ route: "/dashboard" });

    const calm = await screen.findByTestId("stock-calm");
    expect(calm).toHaveTextContent("Everything is above its minimum");
    expect(getComputedStyle(calm).color).toBe(asRgb(theme.palette.success.main));
    expect(screen.queryByTestId("stock-out")).not.toBeInTheDocument();
    expect(screen.queryByTestId("stock-low")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /stock/i })).not.toBeInTheDocument();
  });

  it("keeps the label of a zero figure as a neutral None, leaving the other as the only number", async () => {
    serveDashboard({ ...DASHBOARD_LIVE, stock: { out: 0, low: 4 } });
    renderApp({ route: "/dashboard" });

    const card = await screen.findByTestId("stock-alerts-card");
    expect(within(card).getByText("Out of stock")).toBeInTheDocument();

    const out = within(card).getByTestId("stock-out");
    expect(out).toHaveTextContent("None");
    expect(getComputedStyle(out).color).toBe(asRgb(theme.palette.text.secondary));
    expect(within(card).queryByRole("link", { name: /Out of stock/ })).not.toBeInTheDocument();

    expect(within(card).getByRole("link", { name: "Low stock, 4" })).toHaveAttribute(
      "href",
      "/inventory?stock=low",
    );
    expect(screen.queryByTestId("stock-calm")).not.toBeInTheDocument();
  });
});

describe("the backup card", () => {
  it("shows a stale running row as 'did not finish', with Retry", async () => {
    serveDashboard(DASHBOARD_STALE_BACKUP);
    renderApp({ route: "/dashboard" });

    const status = await screen.findByTestId("backup-status");
    expect(status).toHaveTextContent("Backup 12 Dec 2026, 13:00 · Backup did not finish");
    expect(status).not.toHaveTextContent("SUCCEEDED");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export a copy" })).toBeDisabled();
  });

  it("shows a failed run with Retry, and Back up now stays available", async () => {
    serveDashboard(DASHBOARD_FAILED_BACKUP);
    renderApp({ route: "/dashboard" });

    expect(await screen.findByTestId("backup-status")).toHaveTextContent(
      "Backup 12 Dec 2026, 12:00 · FAILED",
    );
    expect(screen.getByRole("button", { name: "Back up now" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("says No backup yet without a run, and cannot export one", async () => {
    serveDashboard(DASHBOARD_EMPTY);
    renderApp({ route: "/dashboard" });

    expect(await screen.findByTestId("backup-status")).toHaveTextContent("No backup yet");
    expect(screen.getByText("Backups run from here and from the close prompt.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export a copy" })).toBeDisabled();
  });

  it("runs a backup from the card and re-reads the payload", async () => {
    const user = userEvent.setup();
    let reads = 0;
    let posted: unknown = null;
    server.use(
      http.get(apiUrl("/dashboard"), () => {
        reads += 1;
        return HttpResponse.json(
          reads === 1
            ? DASHBOARD_LIVE
            : {
                ...DASHBOARD_LIVE,
                backup: { id: 13, at: BACKUP_RUN.started_at, status: "RUNNING" },
              },
        );
      }),
      http.post(apiUrl("/backups"), async ({ request }) => {
        posted = await request.json();
        return HttpResponse.json(BACKUP_RUN, { status: 201 });
      }),
    );

    renderApp({ route: "/dashboard" });
    await screen.findByTestId("backup-status");

    await user.click(screen.getByRole("button", { name: "Back up now" }));

    await waitFor(() => expect(reads).toBeGreaterThanOrEqual(2));
    expect(posted).toEqual({ source: "DASHBOARD" });
    await waitFor(() =>
      expect(screen.getByTestId("backup-status")).toHaveTextContent(
        "Backup running — started 12 Dec 2026, 14:33",
      ),
    );
    expect(screen.getByRole("button", { name: "Back up now" })).toBeDisabled();
  });

  it("exports directly for a manager", async () => {
    const user = userEvent.setup();
    let body: unknown = null;
    server.use(
      http.get(apiUrl("/dashboard"), () => HttpResponse.json(DASHBOARD_LIVE)),
      http.post(apiUrl("/backups/9/export"), async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(BACKUP_EXPORT);
      }),
    );

    renderApp({ route: "/dashboard", session: signedIn(manager()) });
    await screen.findByTestId("backup-status");
    await user.click(screen.getByRole("button", { name: "Export a copy" }));

    const notice = await screen.findByTestId("export-notice");
    expect(notice).toHaveTextContent(BACKUP_EXPORT.filename);
    expect(notice).toHaveTextContent(BACKUP_EXPORT.sha256);
    expect(body).toEqual({});
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("turns a cashier's approval_required into the modal, then exports with the approver", async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    server.use(
      http.get(apiUrl("/dashboard"), () => HttpResponse.json(DASHBOARD_LIVE)),
      http.post(apiUrl("/backups/9/export"), async ({ request }) => {
        bodies.push(await request.json());
        if (bodies.length === 1) {
          return apiRefusal(403, "approval_required", "A backup copy needs a manager's approval.", {
            action: "BACKUP_DOWNLOAD",
          });
        }
        return HttpResponse.json(BACKUP_EXPORT);
      }),
    );

    renderApp({ route: "/dashboard", session: signedIn(cashier()) });
    await screen.findByTestId("backup-status");
    await user.click(screen.getByRole("button", { name: "Export a copy" }));

    // The 403 opens the approval modal; it is not an error panel on the card.
    const dialog = await screen.findByRole("dialog", { name: "Manager approval — Export a copy" });
    expect(screen.queryByText("You are not allowed to do that.")).not.toBeInTheDocument();
    expect(bodies[0]).toEqual({});

    await user.type(within(dialog).getByLabelText("Supervisor username"), "mary.manager");
    await user.type(within(dialog).getByLabelText("PIN"), "1234");
    await user.click(within(dialog).getByRole("button", { name: "Approve" }));

    const notice = await screen.findByTestId("export-notice");
    expect(notice).toHaveTextContent(BACKUP_EXPORT.filename);
    expect(bodies[1]).toEqual({ approver_username: "mary.manager", approver_pin: "1234" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("keeps the modal's own refusal inside the modal", async () => {
    const user = userEvent.setup();
    let calls = 0;
    server.use(
      http.get(apiUrl("/dashboard"), () => HttpResponse.json(DASHBOARD_LIVE)),
      http.post(apiUrl("/backups/9/export"), () => {
        calls += 1;
        return calls === 1
          ? apiRefusal(403, "approval_required", "A backup copy needs a manager's approval.")
          : apiRefusal(403, "approver_invalid", "That username and PIN do not match a supervisor.");
      }),
    );

    renderApp({ route: "/dashboard", session: signedIn(cashier()) });
    await screen.findByTestId("backup-status");
    await user.click(screen.getByRole("button", { name: "Export a copy" }));

    const dialog = await screen.findByRole("dialog", { name: "Manager approval — Export a copy" });
    await user.type(within(dialog).getByLabelText("Supervisor username"), "mary.manager");
    await user.type(within(dialog).getByLabelText("PIN"), "9999");
    await user.click(within(dialog).getByRole("button", { name: "Approve" }));

    expect(
      await within(dialog).findByText("That username and PIN do not match a supervisor."),
    ).toBeInTheDocument();
    expect(dialog).toBeInTheDocument();
  });
});

describe("freshness", () => {
  it("refetches the payload when the window regains focus", async () => {
    let reads = 0;
    server.use(
      http.get(apiUrl("/dashboard"), () => {
        reads += 1;
        return HttpResponse.json(DASHBOARD_LIVE);
      }),
    );

    renderApp({ route: "/dashboard" });
    await screen.findByTestId("session-band");
    expect(reads).toBe(1);

    act(() => focusManager.setFocused(false));
    act(() => focusManager.setFocused(true));

    await waitFor(() => expect(reads).toBeGreaterThanOrEqual(2));
  });

  it("keeps the last good figures visible and marks them stale when a refresh fails", async () => {
    const user = userEvent.setup();
    let reads = 0;
    server.use(
      http.get(apiUrl("/dashboard"), () => {
        reads += 1;
        return reads === 1
          ? HttpResponse.json(DASHBOARD_LIVE)
          : apiRefusal(500, "server_error", "The dashboard could not be computed.");
      }),
    );

    renderApp({ route: "/dashboard" });
    await screen.findByTestId("session-band");
    await user.click(screen.getByRole("button", { name: "Refresh" }));

    expect(await screen.findByTestId("stale-figures")).toHaveTextContent(
      "Could not refresh — showing the figures as of 14:32.",
    );
    await showsMoney("session-revenue", "$4,310.25");
  });
});
