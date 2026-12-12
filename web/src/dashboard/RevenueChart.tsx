/**
 * The 30-day revenue chart (PRD §4, dashboard spec §4).
 *
 * An ApexCharts area of the points the server sent, newest day on the right, zero-filled days
 * included. Two things this component owns:
 *
 * - **Resizing.** ApexCharts draws to the width it is given, so the container is observed with a
 *   `ResizeObserver` and the chart is re-rendered at the new width instead of overflowing or
 *   clipping on a narrower window.
 * - **The tabular twin.** A chart nobody can check is not a report: the same 30 values are behind
 *   a keyboard-reachable disclosure, so a screen-reader user (and a reviewer) can read exactly what
 *   the line says (PRD §4, acceptance 7).
 *
 * The figures are formatted from the payload's money strings (`dashboard.ts`); this component
 * computes no revenue of its own.
 */

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Collapse from "@mui/material/Collapse";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Typography from "@mui/material/Typography";
import { useTheme } from "@mui/material/styles";
import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import Chart from "react-apexcharts";

import { Money } from "../money/Money";
import { parseMoney } from "../money/money";
import { useShopCurrency } from "../settings/shopSettings";
import type { DashboardChart } from "./api";
import { buildRevenueChart, chartDayLabel, chartDayLong } from "./dashboard";

const TABLE_ID = "revenue-table";

/**
 * The container's width, re-measured whenever it resizes. `undefined` until the first measurement,
 * which makes the chart take the full width of its box.
 */
function useContainerWidth(): [RefObject<HTMLDivElement | null>, number | undefined] {
  const ref = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState<number | undefined>(undefined);

  useEffect(() => {
    const node = ref.current;
    if (!node) {
      return undefined;
    }
    const measure = (value: number) => {
      if (value > 0) {
        setWidth(Math.round(value));
      }
    };
    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver((entries) => {
        const entry = entries[0];
        if (entry) {
          measure(entry.contentRect.width);
        }
      });
      observer.observe(node);
      return () => observer.disconnect();
    }
    // No observer (an old client): the window's own resize is the coarser signal, and the chart
    // still re-renders rather than staying at its first width.
    const onResize = () => measure(node.clientWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  return [ref, width];
}

export function RevenueChart({ chart }: { chart: DashboardChart }) {
  const currency = useShopCurrency();
  const theme = useTheme();
  const [containerRef, width] = useContainerWidth();
  const [tableOpen, setTableOpen] = useState(false);

  const color = theme.palette.primary.main;
  const model = useMemo(
    () => (currency === null ? null : buildRevenueChart(chart, currency, color)),
    [chart, currency, color],
  );

  // "No sales" is a calm statement, not an error: a flat line of zeroes already says it, and the
  // sentence confirms it.
  const empty = chart.points.every(
    (point) => point.sales === 0 && parseMoney(point.revenue).eq(0),
  );
  const hasPartial = chart.points.some((point) => point.partial === true);

  return (
    <Card component="section" aria-labelledby="revenue-chart-title" data-testid="chart-card">
      <CardContent>
        <Stack spacing={2}>
          <Box>
            <Typography id="revenue-chart-title" variant="h6" component="h2">
              Last 30 days
            </Typography>
            <Typography id="revenue-chart-summary" variant="body2" color="text.secondary">
              Revenue per local day, {chartDayLabel(chart.from)} to {chartDayLabel(chart.to)}.
              {hasPartial ? " Today's point is partial." : ""}
            </Typography>
          </Box>

          {empty ? (
            <Typography variant="body2" color="text.secondary">
              No sales in the last 30 days.
            </Typography>
          ) : null}

          <Box
            ref={containerRef}
            data-testid="revenue-chart"
            aria-describedby="revenue-chart-summary"
            sx={{ width: "100%", minHeight: 240 }}
          >
            {model === null ? (
              <Skeleton variant="rounded" height={240} aria-busy="true" />
            ) : (
              <Chart
                options={model.options}
                series={model.series}
                type="area"
                width={width ?? "100%"}
                height={240}
              />
            )}
          </Box>

          <Box>
            <Button
              size="small"
              onClick={() => setTableOpen((open) => !open)}
              aria-expanded={tableOpen}
              aria-controls={TABLE_ID}
            >
              {tableOpen ? "Hide the daily totals" : "Show the daily totals"}
            </Button>
          </Box>

          <Collapse in={tableOpen} unmountOnExit>
            <Table
              id={TABLE_ID}
              size="small"
              aria-label="Revenue per day, last 30 days"
              sx={{ fontVariantNumeric: "tabular-nums" }}
            >
              <TableHead>
                <TableRow>
                  <TableCell>Day</TableCell>
                  <TableCell align="right">Revenue</TableCell>
                  <TableCell align="right">Sales</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {chart.points.map((point) => (
                  <TableRow key={point.day} data-testid={`chart-row-${point.day}`}>
                    <TableCell>
                      {chartDayLong(point.day)}
                      {point.partial ? " (today, so far)" : ""}
                    </TableCell>
                    <TableCell align="right">
                      <Money amount={point.revenue} />
                    </TableCell>
                    <TableCell align="right">{point.sales}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Collapse>
        </Stack>
      </CardContent>
    </Card>
  );
}
