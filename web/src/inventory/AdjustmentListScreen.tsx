/**
 * `/inventory/adjustments` — the stock-count list (inventory-adjustments PRD UI/UX, spec §8).
 *
 * One table: the single `OPEN` sheet pinned first with **Resume**, then posted and cancelled
 * documents newest first. The server does the pinning and the page cut; this screen renders the
 * answer and keeps its filters in the URL (`?state=&from=&to=&started_by=&page=`), so a view is
 * bookmarkable and the back button works.
 *
 * **Start count** is manager/admin only and absent for a cashier, not disabled: the server refuses
 * the same caller, and a control the API answers `403` to is not an affordance. A cashier still
 * reads every document and resumes the open sheet to count it (PRD "Users and permissions").
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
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
import { useState } from "react";
import { Link as RouterLink, useSearchParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { formatShopDateTime } from "../time/time";
import { fetchCategories } from "./api";
import {
  STATE_OPTIONS,
  coverageLabel,
  pagePosition,
  readListFilters,
  referenceLabel,
  scopeLabel,
  stateBadge,
  toListQuery,
  withFilter,
  type ListFilterKey,
} from "./adjustmentRules";
import { fetchAdjustments, fetchPersonOptions } from "./adjustmentsApi";
import { StartAdjustmentDialog } from "./StartAdjustmentDialog";

const PAGE_SIZE = 25;

export function AdjustmentListScreen() {
  const [params, setParams] = useSearchParams();
  const session = useSession();
  const role = session.status === "authenticated" ? session.user.role : "";
  const self =
    session.status === "authenticated"
      ? { id: session.user.id, name: session.user.display_name }
      : null;
  const staff = role === "MANAGER" || role === "ADMIN";

  const filters = readListFilters(params);
  const query = toListQuery(filters);
  const rows = useResourceQuery("adjustments", () => fetchAdjustments(query), query);
  const page = rows.data ?? null;

  // The scope column names the category a sheet was seeded with; categories are readable by every
  // role (inventory spec §7), so no role branch is needed here.
  const categories = useResourceQuery("categories", () => fetchCategories("active"));
  const categoryName = (id: number | null): string | null =>
    categories.data?.results.find((row) => row.id === id)?.name ?? null;

  const people = useResourceQuery(
    "staffOptions",
    () => (self === null ? Promise.resolve([]) : fetchPersonOptions(role, self)),
    undefined,
    { enabled: self !== null },
  );

  const [starting, setStarting] = useState(false);

  function applyFilter(key: ListFilterKey, value: string | null): void {
    setParams(withFilter(params, key, value));
  }

  const position = pagePosition(filters.page, page?.page_size ?? PAGE_SIZE, page?.count ?? 0);
  const totalPages = page?.pages ?? 0;
  const narrowed =
    filters.state !== "" || filters.from !== "" || filters.to !== "" || filters.startedBy !== "";

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
      >
        <Stack spacing={0.5}>
          <Typography variant="h4" component="h1">
            Stock counts
          </Typography>
          <Typography variant="body2" color="text.secondary">
            One sheet may be open at a time. Counting changes no stock; a manager posts it.
          </Typography>
        </Stack>
        <Stack direction="row" spacing={1}>
          <Button component={RouterLink} to="/inventory/adjustments/report" data-testid="open-report">
            Variance report
          </Button>
          {staff ? (
            <Button
              variant="contained"
              onClick={() => setStarting(true)}
              data-testid="start-count"
            >
              Start count
            </Button>
          ) : null}
        </Stack>
      </Stack>

      <Paper sx={{ p: 2 }} data-testid="count-filters">
        <Stack direction={{ xs: "column", md: "row" }} spacing={2}>
          <TextField
            select
            size="small"
            label="State"
            value={filters.state}
            onChange={(event) => applyFilter("state", event.target.value)}
            sx={{ minWidth: 160 }}
            data-testid="filter-state"
          >
            {STATE_OPTIONS.map((option) => (
              <MenuItem key={option.value || "all"} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            size="small"
            type="date"
            label="Started from"
            value={filters.from}
            onChange={(event) => applyFilter("from", event.target.value)}
            slotProps={{ inputLabel: { shrink: true } }}
            data-testid="filter-from"
          />
          <TextField
            size="small"
            type="date"
            label="Started to"
            value={filters.to}
            onChange={(event) => applyFilter("to", event.target.value)}
            slotProps={{ inputLabel: { shrink: true } }}
            data-testid="filter-to"
          />
          <TextField
            select
            size="small"
            label="Started by"
            value={filters.startedBy}
            onChange={(event) => applyFilter("started_by", event.target.value)}
            sx={{ minWidth: 180 }}
            data-testid="filter-started-by"
          >
            <MenuItem value="">Anyone</MenuItem>
            {(people.data ?? []).map((person) => (
              <MenuItem key={person.id} value={String(person.id)}>
                {person.name}
              </MenuItem>
            ))}
          </TextField>
          {narrowed ? (
            <Button
              size="small"
              onClick={() => setParams(new URLSearchParams())}
              data-testid="clear-filters"
            >
              Clear
            </Button>
          ) : null}
        </Stack>
      </Paper>

      {page !== null && rows.isError ? (
        <Alert
          severity="warning"
          data-testid="stale-counts"
          action={
            <Button color="inherit" size="small" onClick={() => void rows.refetch()}>
              Retry
            </Button>
          }
        >
          Could not refresh — showing the counts as they were last read.
        </Alert>
      ) : null}

      {page === null ? (
        rows.isPending ? (
          <Paper sx={{ p: 2 }} data-testid="counts-loading">
            <Skeleton height={36} />
            <Skeleton height={36} />
            <Skeleton height={36} />
          </Paper>
        ) : (
          <ErrorPanel error={rows.error} onRetry={() => void rows.refetch()} />
        )
      ) : (
        <Paper data-testid="count-list">
          <Table size="small" aria-label="Stock counts" sx={{ fontVariantNumeric: "tabular-nums" }}>
            <TableHead>
              <TableRow>
                <TableCell>Number</TableCell>
                <TableCell>State</TableCell>
                <TableCell>Scope</TableCell>
                <TableCell>Started by</TableCell>
                <TableCell>Started</TableCell>
                <TableCell>Posted by</TableCell>
                <TableCell>Posted</TableCell>
                <TableCell>Coverage</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {page.results.map((row) => {
                const badge = stateBadge(row.state);
                return (
                  <TableRow
                    key={row.id}
                    hover
                    data-testid={`count-row-${row.id}`}
                    sx={row.state === "OPEN" ? { bgcolor: "action.hover" } : undefined}
                  >
                    <TableCell sx={{ fontFamily: "monospace" }}>
                      {referenceLabel(row)}
                    </TableCell>
                    <TableCell>
                      <Chip size="small" label={badge.label} color={badge.color} />
                    </TableCell>
                    <TableCell>{scopeLabel(row.scope_kind, categoryName(row.scope_category_id))}</TableCell>
                    <TableCell>{row.started_by_name}</TableCell>
                    <TableCell>{formatShopDateTime(row.started_at)}</TableCell>
                    <TableCell>{row.posted_by_name ?? "—"}</TableCell>
                    <TableCell>{row.posted_at === null ? "—" : formatShopDateTime(row.posted_at)}</TableCell>
                    <TableCell data-testid={`coverage-${row.id}`}>
                      {coverageLabel(row.counted, row.lines)}
                    </TableCell>
                    <TableCell align="right">
                      <Button
                        size="small"
                        component={RouterLink}
                        to={`/inventory/adjustments/${row.id}`}
                        data-testid={`open-count-${row.id}`}
                      >
                        {row.state === "OPEN" ? "Resume" : "Open"}
                      </Button>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>

          {page.results.length === 0 ? (
            <Typography
              variant="body2"
              color="text.secondary"
              sx={{ p: 3 }}
              data-testid="count-list-empty"
            >
              {narrowed ? "No counts match these filters." : "No stock counts yet."}
            </Typography>
          ) : null}

          <Stack
            direction={{ xs: "column", sm: "row" }}
            spacing={2}
            sx={{ p: 2, justifyContent: "space-between", alignItems: { sm: "center" } }}
            data-testid="count-list-footer"
          >
            <Typography variant="body2" color="text.secondary" data-testid="count-page-position">
              {position.rows} · {position.pages}
            </Typography>
            <Stack direction="row" spacing={1}>
              <Button
                size="small"
                disabled={filters.page <= 1}
                onClick={() => applyFilter("page", String(filters.page - 1))}
                data-testid="count-page-prev"
              >
                Previous
              </Button>
              <Button
                size="small"
                disabled={totalPages === 0 || filters.page >= totalPages}
                onClick={() => applyFilter("page", String(filters.page + 1))}
                data-testid="count-page-next"
              >
                Next
              </Button>
            </Stack>
          </Stack>
        </Paper>
      )}

      <Box>
        <StartAdjustmentDialog
          open={starting}
          categories={categories.data?.results ?? []}
          onClose={() => setStarting(false)}
        />
      </Box>
    </Stack>
  );
}
