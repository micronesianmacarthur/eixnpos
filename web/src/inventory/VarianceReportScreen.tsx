/**
 * `/inventory/adjustments/report` — the variance report (inventory-adjustments PRD "Reporting
 * requirements", §13; spec §6, §8).
 *
 * The summary strip is the server's own over the **whole filtered period**, not the page: value
 * lost, value found, the net, and one row per cause code. The table below is 25 lines to a page,
 * posted documents only, and every figure — the difference, the unit cost and the ledger value —
 * arrives from the API (frontend.md §5).
 *
 * Filters live in the URL (`?from=&to=&cause=&product=&direction=&page=`). With neither end of the
 * range set the report shows the current month in the **shop's** timezone (PRD §13); clearing a
 * field returns to that default rather than widening the report to all time.
 */

import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import MenuItem from "@mui/material/MenuItem";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useSearchParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { useShopSettings } from "../settings/shopSettings";
import { formatShopDateTime } from "../time/time";
import { fetchProduct } from "./api";
import {
  CAUSE_OPTIONS,
  DIRECTION_OPTIONS,
  causeLabel,
  pagePosition,
  readReportFilters,
  shopMonthRange,
  toReportQuery,
  withFilter,
  type ReportFilterKey,
} from "./adjustmentRules";
import { fetchVarianceReport } from "./adjustmentsApi";
import { StockedProductSearch } from "./StockedProductSearch";

const PAGE_SIZE = 25;

export function VarianceReportScreen() {
  const [params, setParams] = useSearchParams();
  const filters = readReportFilters(params);

  const shop = useShopSettings();
  const timezone = shop.data?.timezone ?? null;
  const fallback = timezone === null ? null : shopMonthRange(timezone);
  const query = toReportQuery(filters, fallback);
  const reportQuery = useResourceQuery(
    "adjustmentReport",
    () => fetchVarianceReport(query),
    query,
    { enabled: fallback !== null },
  );
  const report = reportQuery.data ?? null;

  // The URL holds the product's id; its name is the product read every role may make.
  const productId = filters.product === "" ? null : Number.parseInt(filters.product, 10);
  const product = useResourceQuery(
    "product",
    () => fetchProduct(productId ?? 0),
    { id: productId },
    { enabled: productId !== null && Number.isFinite(productId) },
  );

  function apply(key: ReportFilterKey, value: string | null): void {
    setParams(withFilter(params, key, value));
  }

  const position = pagePosition(filters.page, report?.page_size ?? PAGE_SIZE, report?.count ?? 0);
  const totalPages = report?.pages ?? 0;
  const narrowed =
    filters.cause !== "" || filters.product !== "" || filters.direction !== "";

  return (
    <Stack spacing={2}>
      <Stack spacing={0.5}>
        <Typography variant="h4" component="h1">
          Variance report
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Posted adjustments only, in the shop's timezone. The summary covers the whole range; the
          rows below it are one page.
        </Typography>
      </Stack>

      <Paper sx={{ p: 2 }} data-testid="report-filters">
        <Stack spacing={2}>
          <Stack direction={{ xs: "column", md: "row" }} spacing={2}>
            <TextField
              size="small"
              type="date"
              label="From"
              value={filters.from === "" ? (fallback?.from ?? "") : filters.from}
              onChange={(event) => apply("from", event.target.value)}
              slotProps={{ inputLabel: { shrink: true } }}
              data-testid="report-from"
            />
            <TextField
              size="small"
              type="date"
              label="To"
              value={filters.to === "" ? (fallback?.to ?? "") : filters.to}
              onChange={(event) => apply("to", event.target.value)}
              slotProps={{ inputLabel: { shrink: true } }}
              data-testid="report-to"
            />
            <TextField
              select
              size="small"
              label="Cause"
              value={filters.cause}
              onChange={(event) => apply("cause", event.target.value)}
              sx={{ minWidth: 170 }}
              data-testid="report-cause"
            >
              <MenuItem value="">All causes</MenuItem>
              {CAUSE_OPTIONS.map((option) => (
                <MenuItem key={option.value} value={option.value}>
                  {option.label}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              select
              size="small"
              label="Direction"
              value={filters.direction}
              onChange={(event) => apply("direction", event.target.value)}
              sx={{ minWidth: 170 }}
              data-testid="report-direction"
            >
              {DIRECTION_OPTIONS.map((option) => (
                <MenuItem key={option.value || "both"} value={option.value}>
                  {option.label}
                </MenuItem>
              ))}
            </TextField>
            {narrowed ? (
              <Button
                size="small"
                onClick={() => {
                  const next = new URLSearchParams(params);
                  next.delete("cause");
                  next.delete("direction");
                  next.delete("page");
                  setParams(next);
                }}
                data-testid="report-clear"
              >
                Clear cause and direction
              </Button>
            ) : null}
          </Stack>

          {filters.product === "" ? (
            <Stack spacing={1} sx={{ maxWidth: 480 }}>
              <StockedProductSearch
                label="Product"
                onPick={(picked) => apply("product", String(picked.id))}
              />
            </Stack>
          ) : (
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Chip
                label={
                  product.data === undefined
                    ? `Product #${filters.product}`
                    : `${product.data.sku} ${product.data.name}`
                }
                onDelete={() => apply("product", null)}
                data-testid="report-product"
              />
            </Stack>
          )}
        </Stack>
      </Paper>

      {report === null ? (
        reportQuery.isPending ? (
          <Paper sx={{ p: 2 }} data-testid="report-loading">
            <Skeleton height={40} />
            <Skeleton height={40} />
            <Skeleton height={40} />
          </Paper>
        ) : (
          <ErrorPanel
            error={reportQuery.error}
            onRetry={() => void reportQuery.refetch()}
            emptyState={
              <Typography variant="body2" color="text.secondary" data-testid="report-missing">
                No variance report could be read.
              </Typography>
            }
          />
        )
      ) : (
        <>
          <Paper sx={{ p: 2 }} data-testid="report-summary">
            <Stack direction={{ xs: "column", md: "row" }} spacing={3}>
              <Stack spacing={0.5} data-testid="summary-lost">
                <Typography variant="subtitle2">Lost</Typography>
                <Typography variant="h6">{formatQuantity(report.summary.lost.qty)}</Typography>
                <Typography variant="body2" color="text.secondary">
                  <Money amount={report.summary.lost.value} />
                </Typography>
              </Stack>
              <Stack spacing={0.5} data-testid="summary-found">
                <Typography variant="subtitle2">Found</Typography>
                <Typography variant="h6">{formatQuantity(report.summary.found.qty)}</Typography>
                <Typography variant="body2" color="text.secondary">
                  <Money amount={report.summary.found.value} />
                </Typography>
              </Stack>
              <Stack spacing={0.5} data-testid="summary-net">
                <Typography variant="subtitle2">Net</Typography>
                <Typography variant="h6">{formatQuantity(report.summary.net.qty)}</Typography>
                <Typography variant="body2" color="text.secondary">
                  <Money amount={report.summary.net.value} />
                </Typography>
              </Stack>
            </Stack>

            <Table size="small" aria-label="Variance by cause" sx={{ mt: 2 }}>
              <TableHead>
                <TableRow>
                  <TableCell>Cause</TableCell>
                  <TableCell align="right">Quantity</TableCell>
                  <TableCell align="right">Value</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {report.summary.causes.map((row) => (
                  <TableRow key={row.cause_code} data-testid={`cause-row-${row.cause_code}`}>
                    <TableCell>{causeLabel(row.cause_code)}</TableCell>
                    <TableCell align="right">{formatQuantity(row.qty)}</TableCell>
                    <TableCell align="right">
                      <Money amount={row.value} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Paper>

          <Paper data-testid="report-lines">
            <Table size="small" aria-label="Variance lines" sx={{ fontVariantNumeric: "tabular-nums" }}>
              <TableHead>
                <TableRow>
                  <TableCell>Document</TableCell>
                  <TableCell>Posted</TableCell>
                  <TableCell>Product</TableCell>
                  <TableCell>Cause</TableCell>
                  <TableCell align="right">Expected</TableCell>
                  <TableCell align="right">Counted</TableCell>
                  <TableCell align="right">Difference</TableCell>
                  <TableCell align="right">Unit cost</TableCell>
                  <TableCell align="right">Value</TableCell>
                  <TableCell>Operator</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {report.results.map((row) => (
                  <TableRow key={row.line_id} data-testid={`report-line-${row.line_id}`}>
                    <TableCell sx={{ fontFamily: "monospace" }}>{row.reference}</TableCell>
                    <TableCell>{formatShopDateTime(row.posted_at)}</TableCell>
                    <TableCell>
                      {row.name} · {row.sku}
                    </TableCell>
                    <TableCell>{causeLabel(row.cause_code)}</TableCell>
                    <TableCell align="right">{formatQuantity(row.expected_qty)}</TableCell>
                    <TableCell align="right">{formatQuantity(row.counted_qty)}</TableCell>
                    <TableCell align="right">{formatQuantity(row.difference_qty)}</TableCell>
                    <TableCell align="right">
                      {row.unit_cost === null ? "—" : <Money amount={row.unit_cost} />}
                    </TableCell>
                    <TableCell align="right">
                      <Money amount={row.value} />
                    </TableCell>
                    <TableCell>{row.operator_name}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>

            {report.results.length === 0 ? (
              <Typography
                variant="body2"
                color="text.secondary"
                sx={{ p: 3 }}
                data-testid="report-empty"
              >
                No variance in this range.
              </Typography>
            ) : null}

            <Stack
              direction={{ xs: "column", sm: "row" }}
              spacing={2}
              sx={{ p: 2, justifyContent: "space-between", alignItems: { sm: "center" } }}
            >
              <Typography variant="body2" color="text.secondary" data-testid="report-page-position">
                {position.rows} · {position.pages}
              </Typography>
              <Stack direction="row" spacing={1}>
                <Button
                  size="small"
                  disabled={filters.page <= 1}
                  onClick={() => apply("page", String(filters.page - 1))}
                  data-testid="report-page-prev"
                >
                  Previous
                </Button>
                <Button
                  size="small"
                  disabled={totalPages === 0 || filters.page >= totalPages}
                  onClick={() => apply("page", String(filters.page + 1))}
                  data-testid="report-page-next"
                >
                  Next
                </Button>
              </Stack>
            </Stack>
          </Paper>
        </>
      )}
    </Stack>
  );
}
