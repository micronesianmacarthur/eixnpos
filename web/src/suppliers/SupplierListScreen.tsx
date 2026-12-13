/**
 * `/suppliers` — the supplier list and its detail panel (suppliers PRD §4.1, §4.2, §5; spec §6).
 *
 * One read answers the list: `GET /api/suppliers` with the search, the status filter and the page
 * in the URL (`?search=&status=&page=`), so a view is bookmarkable and the back button works. The
 * selected record lives in the same URL (`?supplier=<id>`), which is what lets a duplicate's
 * **Use this supplier** action "open that supplier's detail" without a second route.
 *
 * Writes are manager/admin only and are absent — not disabled — for a cashier, who still reads
 * every supplier (PRD "Users and permissions"). A refused write (a role changed underneath) binds
 * the server's `403` inline through `ErrorPanel` (frontend.md §4).
 *
 * The form's create action is the full New supplier dialog; **Quick add** opens the same name-only
 * `SupplierQuickCreate` dialog the receive header and the product form use (spec §7), so the list
 * is not a second implementation of that modal.
 */

import Button from "@mui/material/Button";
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
import { useSearchParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { pagePosition } from "../api/page";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { useDebouncedValue } from "../sale/useDebouncedValue";
import { formatShopDateTime } from "../time/time";
import {
  archiveSupplier,
  fetchSupplierDetail,
  fetchSupplierPage,
  restoreSupplier,
} from "./api";
import {
  STATUS_OPTIONS,
  activeProductsLabel,
  canWrite,
  lastReceivingLabel,
  readFilters,
  statusBadge,
  toListQuery,
  valueOrDash,
  withFilter,
} from "./supplierRules";
import { SupplierDetailPanel } from "./SupplierDetailPanel";
import { SupplierFormDialog } from "./SupplierFormDialog";
import { SupplierQuickCreate } from "./SupplierQuickCreate";
import { SupplierReasonDialog } from "./SupplierReasonDialog";

const PAGE_SIZE = 25;

export function SupplierListScreen() {
  const [params, setParams] = useSearchParams();
  const queryClient = useQueryClient();
  const session = useSession();
  const staff = canWrite(session.status === "authenticated" ? session.user.role : undefined);

  const filters = readFilters(params);
  const query = toListQuery(filters);
  const page = useResourceQuery("suppliers", () => fetchSupplierPage(query), query);
  const rows = page.data ?? null;

  const selectedId = readId(params.get("supplier"));
  const detail = useResourceQuery(
    "supplier",
    () => fetchSupplierDetail(selectedId ?? 0),
    { id: selectedId },
    { enabled: selectedId !== null },
  );
  const record = detail.data ?? null;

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

  function applyFilter(key: "status" | "page", value: string | null): void {
    setParams(withFilter(params, key, value));
  }

  function select(id: number | null): void {
    const next = new URLSearchParams(params);
    next.delete("new");
    next.delete("edit");
    next.delete("status");
    if (id === null) {
      next.delete("supplier");
    } else {
      next.set("supplier", String(id));
    }
    setParams(next);
  }

  // ------ create / edit, driven by the URL so a row action and the panel share one dialog
  const creating = params.get("new") === "1" && staff;
  const editing = staff && record !== null && params.get("edit") === "1";
  const [quickOpen, setQuickOpen] = useState(false);

  function openCreate(): void {
    const next = new URLSearchParams(params);
    next.set("new", "1");
    setParams(next);
  }

  function closeForm(): void {
    const next = new URLSearchParams(params);
    next.delete("new");
    next.delete("edit");
    setParams(next);
  }

  // ------ archive / restore, also URL-driven so a row and the panel open the same dialog
  const statusAction =
    staff && record !== null && params.get("status") === "archive"
      ? "archive"
      : staff && record !== null && params.get("status") === "restore"
        ? "restore"
        : null;

  const change = useMutation({
    mutationFn: (action: "archive" | "restore") => {
      if (record === null) {
        throw new Error("no supplier is loaded");
      }
      return action === "archive"
        ? archiveSupplier(record.id, changeReason.current ?? "")
        : restoreSupplier(record.id, changeReason.current ?? "");
    },
    onSuccess: () => {
      changeReason.current = null;
      closeStatus();
      void invalidateResources(queryClient, "suppliers", "supplier", "supplierAudit");
    },
  });
  // The dialog hands its reason over on confirm; the mutation reads it from here.
  const changeReason = useRef<string | null>(null);

  function openStatus(action: "archive" | "restore", id: number): void {
    change.reset();
    changeReason.current = null;
    const next = new URLSearchParams(params);
    next.set("supplier", String(id));
    next.set("status", action);
    next.delete("edit");
    next.delete("new");
    setParams(next);
  }

  function closeStatus(): void {
    const next = new URLSearchParams(params);
    next.delete("status");
    setParams(next);
  }

  const changeError = change.error ? presentApiError(change.error) : null;
  const position = pagePosition(filters.page, rows?.page_size ?? PAGE_SIZE, rows?.count ?? 0);
  const totalPages = rows?.pages ?? 0;
  const narrowed = filters.search !== "" || filters.status !== "active";

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
      >
        <Stack spacing={0.5}>
          <Typography variant="h4" component="h1">
            Suppliers
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Every business the shop buys stock from. Archived suppliers keep their history.
          </Typography>
        </Stack>
        {staff ? (
          <Stack direction="row" spacing={1}>
            <Button onClick={() => setQuickOpen(true)} data-testid="supplier-quick-add">
              Quick add
            </Button>
            <Button variant="contained" onClick={openCreate} data-testid="new-supplier">
              New supplier
            </Button>
          </Stack>
        ) : null}
      </Stack>

      <Paper sx={{ p: 2 }} data-testid="supplier-filters">
        <Stack direction={{ xs: "column", md: "row" }} spacing={2}>
          <UppercaseTextField
            name="search"
            size="small"
            label="Search"
            placeholder="Name, contact person or phone"
            value={term}
            onValueChange={setTerm}
            sx={{ minWidth: 280 }}
            data-testid="supplier-search"
          />
          <TextField
            select
            size="small"
            label="Status"
            value={filters.status}
            onChange={(event) => applyFilter("status", event.target.value)}
            sx={{ minWidth: 160 }}
            data-testid="supplier-filter-status"
          >
            {STATUS_OPTIONS.map((option) => (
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
                next.delete("search");
                next.delete("status");
                next.delete("page");
                setParams(next);
              }}
              data-testid="supplier-clear-filters"
            >
              Clear
            </Button>
          ) : null}
        </Stack>
      </Paper>

      {rows === null ? (
        page.isPending ? (
          <Paper sx={{ p: 2 }} data-testid="supplier-loading">
            <Skeleton height={36} />
            <Skeleton height={36} />
            <Skeleton height={36} />
          </Paper>
        ) : (
          <ErrorPanel error={page.error} onRetry={() => void page.refetch()} />
        )
      ) : (
        <Paper data-testid="supplier-list">
          <Table size="small" aria-label="Suppliers">
            <TableHead>
              <TableRow>
                <TableCell>Name</TableCell>
                <TableCell>Contact person</TableCell>
                <TableCell>Phone</TableCell>
                <TableCell align="right">Active products</TableCell>
                <TableCell>Last receiving</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.results.map((row) => {
                const badge = statusBadge(row.is_active);
                return (
                  <TableRow key={row.id} hover data-testid={`supplier-row-${row.id}`}>
                    <TableCell>{row.display_name}</TableCell>
                    <TableCell>{valueOrDash(row.contact_person)}</TableCell>
                    <TableCell>{valueOrDash(row.phone)}</TableCell>
                    <TableCell align="right">{activeProductsLabel(row.active_product_count)}</TableCell>
                    <TableCell>{lastReceivingLabel(row.last_receiving_at, formatShopDateTime)}</TableCell>
                    <TableCell>
                      <span aria-label={`Status: ${badge.label}`}>{badge.label}</span>
                    </TableCell>
                    <TableCell align="right">
                      <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end" }}>
                        <Button
                          size="small"
                          onClick={() => select(row.id)}
                          data-testid={`supplier-view-${row.id}`}
                        >
                          View
                        </Button>
                        {staff ? (
                          <>
                            <Button
                              size="small"
                              onClick={() => {
                                const next = new URLSearchParams(params);
                                next.set("supplier", String(row.id));
                                next.set("edit", "1");
                                next.delete("new");
                                next.delete("status");
                                setParams(next);
                              }}
                              data-testid={`supplier-edit-${row.id}`}
                            >
                              Edit
                            </Button>
                            <Button
                              size="small"
                              color={row.is_active ? "error" : "primary"}
                              onClick={() =>
                                openStatus(row.is_active ? "archive" : "restore", row.id)
                              }
                              data-testid={`supplier-status-${row.id}`}
                            >
                              {row.is_active ? "Archive" : "Restore"}
                            </Button>
                          </>
                        ) : null}
                      </Stack>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>

          {rows.results.length === 0 ? (
            <Typography
              variant="body2"
              color="text.secondary"
              sx={{ p: 3 }}
              data-testid="supplier-list-empty"
            >
              {narrowed
                ? "No suppliers match your search."
                : "No suppliers yet — add the first one."}
            </Typography>
          ) : null}

          <Stack
            direction={{ xs: "column", sm: "row" }}
            spacing={2}
            sx={{ p: 2, justifyContent: "space-between", alignItems: { sm: "center" } }}
            data-testid="supplier-list-footer"
          >
            <Typography variant="body2" color="text.secondary" data-testid="supplier-page-position">
              {position.rows} · {position.pages}
            </Typography>
            <Stack direction="row" spacing={1}>
              <Button
                size="small"
                disabled={filters.page <= 1}
                onClick={() => applyFilter("page", String(filters.page - 1))}
                data-testid="supplier-page-prev"
              >
                Previous
              </Button>
              <Button
                size="small"
                disabled={totalPages === 0 || filters.page >= totalPages}
                onClick={() => applyFilter("page", String(filters.page + 1))}
                data-testid="supplier-page-next"
              >
                Next
              </Button>
            </Stack>
          </Stack>
        </Paper>
      )}

      {selectedId !== null ? (
        record === null ? (
          detail.isPending ? (
            <Paper sx={{ p: 2 }} data-testid="supplier-panel-loading">
              <Skeleton height={48} />
            </Paper>
          ) : (
            <ErrorPanel error={detail.error} onRetry={() => void detail.refetch()} />
          )
        ) : (
          <SupplierDetailPanel
            detail={record}
            staff={staff}
            onEdit={() => {
              const next = new URLSearchParams(params);
              next.set("edit", "1");
              setParams(next);
            }}
            onChangeStatus={() => openStatus(record.is_active ? "archive" : "restore", record.id)}
            onClose={() => select(null)}
          />
        )
      ) : null}

      {staff ? (
        <SupplierFormDialog
          open={creating || editing}
          detail={editing ? record : null}
          onClose={closeForm}
          onSaved={(saved) => {
            const next = new URLSearchParams(params);
            next.delete("new");
            next.delete("edit");
            next.set("supplier", String(saved.id));
            setParams(next);
            void invalidateResources(queryClient, "suppliers", "supplier", "supplierAudit");
          }}
          onUseExisting={(id) => {
            closeForm();
            select(id);
          }}
          onRefresh={() => void detail.refetch()}
        />
      ) : null}

      {staff ? (
        <SupplierQuickCreate
          open={quickOpen}
          onClose={() => setQuickOpen(false)}
          onCreated={(supplier) => {
            setQuickOpen(false);
            select(supplier.id);
            void invalidateResources(queryClient, "suppliers", "supplier");
          }}
        />
      ) : null}

      {statusAction !== null && record !== null ? (
        <SupplierReasonDialog
          open
          action={statusAction}
          detail={record}
          pending={change.isPending}
          error={changeError}
          onConfirm={(reason) => {
            changeReason.current = reason;
            change.mutate(statusAction);
          }}
          onClose={closeStatus}
        />
      ) : null}
    </Stack>
  );
}

/** The `?supplier=` id, or `null` when absent or not a positive whole number. */
function readId(raw: string | null): number | null {
  const value = Number.parseInt((raw ?? "").trim(), 10);
  return Number.isFinite(value) && value > 0 ? value : null;
}
