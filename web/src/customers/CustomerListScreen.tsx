/**
 * `/customers` — the customer list (customers PRD §1.3, §5; spec §4).
 *
 * One read answers the list: `GET /api/customers` with the name search, the status/owner/credit
 * filters, the three sorts and the page all in the URL, so a view is bookmarkable and the back
 * button works. The archived view is a filter, not a second list (§5); the owner badge is the
 * server's `is_owner` and the credit columns print "—" when the profile is off.
 *
 * Writes are manager/admin only and absent for a cashier, who still reads every customer and
 * every panel (PRD "Users and permissions"). **New customer** opens the three-card form, whose
 * limit prefills from App Settings' global default (§2.2).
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
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { pagePosition } from "../api/page";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { Money } from "../money/Money";
import { useDebouncedValue } from "../sale/useDebouncedValue";
import {
  archiveCustomer,
  fetchCustomerPage,
  fetchDefaults,
  restoreCustomer,
} from "./api";
import {
  CREDIT_OPTIONS,
  OWNER_OPTIONS,
  SORT_OPTIONS,
  STATUS_OPTIONS,
  canWrite,
  readFilters,
  toListQuery,
  withFilter,
} from "./customerRules";
import { CustomerFormDialog } from "./CustomerFormDialog";
import { CustomerReasonDialog } from "./CustomerReasonDialog";

const PAGE_SIZE = 25;

export function CustomerListScreen() {
  const [params, setParams] = useSearchParams();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const session = useSession();
  const staff = canWrite(session.status === "authenticated" ? session.user.role : undefined);

  const filters = readFilters(params);
  const query = toListQuery(filters);
  const page = useResourceQuery("customers", () => fetchCustomerPage(query), query);
  const rows = page.data ?? null;

  // ------ the search field: typed locally, debounced, then put in the URL
  const [term, setTerm] = useState(filters.search);
  const debouncedTerm = useDebouncedValue(term, 250);

  useEffect(() => {
    if (debouncedTerm.trim() !== filters.search) {
      setParams(withFilter(params, "search", debouncedTerm.trim()), { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedTerm]);

  useEffect(() => {
    setTerm((current) => (current === filters.search ? current : filters.search));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters.search]);

  function applyFilter(
    key: "status" | "owner" | "credit" | "sort" | "page",
    value: string | null,
  ): void {
    setParams(withFilter(params, key, value));
  }

  // ------ create: the global default is what a new profile's limit prefills from (§2.2)
  const [creating, setCreating] = useState(false);
  const defaults = useResourceQuery(
    "settingsDefaults",
    () => fetchDefaults(),
    undefined,
    { enabled: staff && creating },
  );

  // ------ archive / restore from a row; the dialog needs only the name and the action
  const [target, setTarget] = useState<{
    id: number;
    name: string;
    action: "archive" | "restore";
  } | null>(null);
  const reason = useRef<string | null>(null);
  const change = useMutation({
    mutationFn: (chosen: { id: number; action: "archive" | "restore" }) =>
      chosen.action === "archive"
        ? archiveCustomer(chosen.id, reason.current ?? "")
        : restoreCustomer(chosen.id, reason.current ?? ""),
    onSuccess: () => {
      reason.current = null;
      setTarget(null);
      void invalidateResources(queryClient, "customers", "customer", "customerActivity");
    },
  });
  const changeError = change.error ? presentApiError(change.error) : null;

  const position = pagePosition(filters.page, rows?.page_size ?? PAGE_SIZE, rows?.count ?? 0);
  const totalPages = rows?.pages ?? 0;
  const narrowed =
    filters.search !== "" ||
    filters.status !== "active" ||
    filters.owner !== "" ||
    filters.credit !== "" ||
    filters.sort !== "name";

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
      >
        <Stack spacing={0.5}>
          <Typography variant="h4" component="h1">
            Customers
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Records, credit profiles and the single owner account.
          </Typography>
        </Stack>
        {staff ? (
          <Button variant="contained" onClick={() => setCreating(true)} data-testid="new-customer">
            New customer
          </Button>
        ) : null}
      </Stack>

      <Paper sx={{ p: 2 }} data-testid="customer-filters">
        <Stack direction={{ xs: "column", md: "row" }} spacing={2} sx={{ flexWrap: "wrap" }}>
          <UppercaseTextField
            name="search"
            size="small"
            label="Search"
            placeholder="Customer name"
            value={term}
            onValueChange={setTerm}
            sx={{ minWidth: 240 }}
            data-testid="customer-search"
          />
          <TextField
            select
            size="small"
            label="Status"
            value={filters.status}
            onChange={(event) => applyFilter("status", event.target.value)}
            sx={{ minWidth: 140 }}
            data-testid="customer-filter-status"
          >
            {STATUS_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            select
            size="small"
            label="Owner"
            value={filters.owner}
            onChange={(event) => applyFilter("owner", event.target.value)}
            sx={{ minWidth: 170 }}
            data-testid="customer-filter-owner"
          >
            {OWNER_OPTIONS.map((option) => (
              <MenuItem key={option.value || "any"} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            select
            size="small"
            label="Credit"
            value={filters.credit}
            onChange={(event) => applyFilter("credit", event.target.value)}
            sx={{ minWidth: 180 }}
            data-testid="customer-filter-credit"
          >
            {CREDIT_OPTIONS.map((option) => (
              <MenuItem key={option.value || "any"} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            select
            size="small"
            label="Sort"
            value={filters.sort}
            onChange={(event) => applyFilter("sort", event.target.value)}
            sx={{ minWidth: 160 }}
            data-testid="customer-filter-sort"
          >
            {SORT_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          {narrowed ? (
            <Button
              size="small"
              onClick={() => {
                setTerm("");
                const next = new URLSearchParams(params);
                for (const key of ["search", "status", "owner", "credit", "sort", "page"]) {
                  next.delete(key);
                }
                setParams(next);
              }}
              data-testid="customer-clear-filters"
            >
              Clear
            </Button>
          ) : null}
        </Stack>
      </Paper>

      {rows === null ? (
        page.isPending ? (
          <Paper sx={{ p: 2 }} data-testid="customer-loading">
            <Skeleton height={36} />
            <Skeleton height={36} />
            <Skeleton height={36} />
          </Paper>
        ) : (
          <ErrorPanel error={page.error} onRetry={() => void page.refetch()} />
        )
      ) : (
        <Paper data-testid="customer-list">
          <Table size="small" aria-label="Customers" sx={{ fontVariantNumeric: "tabular-nums" }}>
            <TableHead>
              <TableRow>
                <TableCell>Name</TableCell>
                <TableCell>Contact</TableCell>
                <TableCell align="right">Credit limit</TableCell>
                <TableCell align="right">Balance</TableCell>
                <TableCell align="right">Available credit</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.results.map((row) => (
                <TableRow key={row.id} hover data-testid={`customer-row-${row.id}`}>
                  <TableCell>
                    <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                      <Typography variant="body2">{row.name}</Typography>
                      {row.is_owner ? (
                        <Chip
                          size="small"
                          label="OWNER"
                          color="primary"
                          data-testid={`owner-badge-${row.id}`}
                        />
                      ) : null}
                    </Stack>
                  </TableCell>
                  <TableCell>{row.email ?? row.phone ?? "—"}</TableCell>
                  <TableCell align="right">
                    {row.credit_enabled ? <Money amount={row.credit_limit} /> : "—"}
                  </TableCell>
                  <TableCell align="right">
                    {row.credit_enabled ? <Money amount={row.credit_balance} /> : "—"}
                  </TableCell>
                  <TableCell align="right">
                    {row.credit_enabled ? <Money amount={row.available_credit} /> : "—"}
                  </TableCell>
                  <TableCell>{row.is_active ? "Active" : "Archived"}</TableCell>
                  <TableCell align="right">
                    <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end" }}>
                      <Button
                        size="small"
                        component={Link}
                        to={`/customers/${row.id}`}
                        data-testid={`customer-view-${row.id}`}
                      >
                        View
                      </Button>
                      {staff ? (
                        <>
                          <Button
                            size="small"
                            component={Link}
                            to={`/customers/${row.id}?edit=1`}
                            data-testid={`customer-edit-${row.id}`}
                          >
                            Edit
                          </Button>
                          <Button
                            size="small"
                            color={row.is_active ? "error" : "primary"}
                            onClick={() =>
                              setTarget({
                                id: row.id,
                                name: row.name,
                                action: row.is_active ? "archive" : "restore",
                              })
                            }
                            data-testid={`customer-status-${row.id}`}
                          >
                            {row.is_active ? "Archive" : "Restore"}
                          </Button>
                        </>
                      ) : null}
                    </Stack>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>

          {rows.results.length === 0 ? (
            <Typography
              variant="body2"
              color="text.secondary"
              sx={{ p: 3 }}
              data-testid="customer-list-empty"
            >
              {narrowed
                ? "No customers match your search."
                : "No customers yet — create your first customer."}
            </Typography>
          ) : null}

          <Stack
            direction={{ xs: "column", sm: "row" }}
            spacing={2}
            sx={{ p: 2, justifyContent: "space-between", alignItems: { sm: "center" } }}
            data-testid="customer-list-footer"
          >
            <Typography variant="body2" color="text.secondary" data-testid="customer-page-position">
              {position.rows} · {position.pages}
            </Typography>
            <Stack direction="row" spacing={1}>
              <Button
                size="small"
                disabled={filters.page <= 1}
                onClick={() => applyFilter("page", String(filters.page - 1))}
                data-testid="customer-page-prev"
              >
                Previous
              </Button>
              <Button
                size="small"
                disabled={totalPages === 0 || filters.page >= totalPages}
                onClick={() => applyFilter("page", String(filters.page + 1))}
                data-testid="customer-page-next"
              >
                Next
              </Button>
            </Stack>
          </Stack>
        </Paper>
      )}

      {staff ? (
        <CustomerFormDialog
          open={creating}
          detail={null}
          defaultCreditLimit={defaults.data?.default_credit_limit ?? null}
          onClose={() => setCreating(false)}
          onSaved={(saved) => {
            setCreating(false);
            void invalidateResources(queryClient, "customers", "customer");
            void navigate(`/customers/${saved.id}`, {
              state: saved.duplicate_warning
                ? { duplicateWarning: saved.duplicate_warning }
                : undefined,
            });
          }}
          onRefresh={() => void defaults.refetch()}
        />
      ) : null}

      {target !== null ? (
        <CustomerReasonDialog
          open
          action={target.action}
          name={target.name}
          pending={change.isPending}
          error={changeError}
          onConfirm={(text) => {
            reason.current = text;
            change.mutate({ id: target.id, action: target.action });
          }}
          onClose={() => {
            change.reset();
            setTarget(null);
          }}
        />
      ) : null}
    </Stack>
  );
}
