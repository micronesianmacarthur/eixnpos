/**
 * `/sales-manager` — the read-only ledger of sales and returns (PRD §1-§7, spec §7).
 *
 * One table, one footer and one drawer. The table is `GET /api/sales-manager/rows`: sales and
 * `RET-` documents merged server-side, ordered by the server's tie-break, 25 to a page, with the
 * four footer figures computed over the whole filtered set rather than the visible page. Nothing on
 * this screen writes: it reads, it filters, and it hands a selected sale to the till (PRD §2).
 *
 * Filter state lives in the URL (`?q=&session=&date=&date_from=&date_to=&payment=&state=&customer=&cashier=&type=&sort=&page=`),
 * so a view is bookmarkable and the back button works; a filter change returns to page 1, and the
 * single date and the range clear each other (spec §7, PRD §4, §6). The card is two-tiered: search,
 * date, payment, state and type stay on the row, while session, the range, customer and cashier
 * wait behind an **Advanced** disclosure that opens by itself when the URL carries one of them. The
 * search box is debounced 250 ms and its term is normalised to digits before the request, because a
 * sale number is the only thing the server matches (`RET-45` → `45`).
 *
 * The drawer is the detail (PRD §2): a sale with its lines, tenders, reversals and receipt, or a
 * return with its restock flags, refunds, reason, operator and approver. Both are read-only; the
 * only actions are the two hand-offs, and they navigate into the till's own modes.
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Collapse from "@mui/material/Collapse";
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
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { useMoney, Money } from "../money/Money";
import { searchCustomers } from "../sale/api";
import { useDebouncedValue } from "../sale/useDebouncedValue";
import { formatShopDateTime } from "../time/time";
import {
  fetchRows,
  fetchSessionOptions,
  fetchStaffOptions,
  type LedgerRow,
  type SessionOption,
  type StaffOption,
} from "./api";
import { DetailDrawer, type DrawerTarget } from "./DetailDrawer";
import {
  PAYMENT_OPTIONS,
  STATE_OPTIONS,
  TYPE_OPTIONS,
  WALK_IN,
  advancedFilterCount,
  filterChips,
  hasFilters,
  isNegativeMoney,
  isOpenSession,
  pagePosition,
  readFilters,
  sessionOptionLabel,
  stateBadge,
  toQuery,
  withFilter,
  type LedgerFilterKey,
} from "./ledger";

const PAGE_SIZE = 25;

export function SalesManagerScreen() {
  const [params, setParams] = useSearchParams();
  const queryClient = useQueryClient();
  const session = useSession();
  const role = session.status === "authenticated" ? session.user.role : "";
  const self: StaffOption | null =
    session.status === "authenticated"
      ? { id: session.user.id, name: session.user.display_name }
      : null;

  const filters = readFilters(params);
  const { format } = useMoney();

  // ------ the reads
  const rows = useResourceQuery("ledger", () => fetchRows(toQuery(filters)), toQuery(filters));
  const page = rows.data ?? null;

  const sessionOptions = useResourceQuery("sessionOptions", fetchSessionOptions);
  const staffOptions = useResourceQuery(
    "staffOptions",
    () => (self === null ? Promise.resolve([]) : fetchStaffOptions(role, self)),
    undefined,
    { enabled: self !== null },
  );

  // ------ the search field: typed locally, debounced, then put in the URL (spec §7)
  const [term, setTerm] = useState(filters.q);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const debouncedTerm = useDebouncedValue(term, 250);

  useEffect(() => {
    if (debouncedTerm !== filters.q) {
      setParams(withFilter(params, "q", debouncedTerm.trim()), { replace: true });
    }
    // `params` and `setParams` belong to the router and are stable for one location; the term is
    // the only input that decides this effect.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedTerm]);

  // A back button that changes `q` must move the field with it.
  useEffect(() => {
    setTerm((current) => (current === filters.q ? current : filters.q));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters.q]);

  // ------ the customer filter: a partial name, resolved against the customers search
  const [customerTerm, setCustomerTerm] = useState("");
  const debouncedCustomer = useDebouncedValue(customerTerm.trim(), 250);
  const customerHits = useResourceQuery(
    "customers",
    () => searchCustomers(debouncedCustomer),
    { q: debouncedCustomer },
    { enabled: debouncedCustomer.length >= 2 },
  );
  const customerNames = useMemo(() => {
    const names = new Map<number, string>();
    for (const hit of customerHits.data ?? []) {
      names.set(hit.id, hit.name);
    }
    return names;
  }, [customerHits.data]);

  // ------ filters
  function applyFilter(key: LedgerFilterKey, value: string | null): void {
    setParams(withFilter(params, key, value));
  }

  function clearAll(): void {
    const next = new URLSearchParams(params);
    for (const key of [
      "q",
      "session",
      "date",
      "date_from",
      "date_to",
      "payment",
      "state",
      "customer",
      "cashier",
      "type",
    ] as const) {
      next.delete(key);
    }
    next.delete("page");
    setTerm("");
    setCustomerTerm("");
    setParams(next);
  }

  // ------ the drawer's target, from the URL (the till returns to `/sales-manager?sale=…`)
  const saleParam = (params.get("sale") ?? "").trim();
  const returnParam = (params.get("return") ?? "").trim();
  const target: DrawerTarget | null =
    saleParam !== ""
      ? { kind: "SALE", number: saleParam }
      : returnParam !== ""
        ? { kind: "RETURN", number: returnParam }
        : null;

  function openRow(row: LedgerRow): void {
    const next = new URLSearchParams(params);
    next.delete("sale");
    next.delete("return");
    if (row.kind === "RETURN") {
      next.set("return", row.number);
    } else {
      next.set("sale", row.number);
    }
    setParams(next);
  }

  function closeDrawer(): void {
    const next = new URLSearchParams(params);
    next.delete("sale");
    next.delete("return");
    setParams(next);
  }

  // ------ the keyboard: `/` focuses search, arrows move, Enter opens, Esc closes (PRD §UI)
  const bodyRefs = useRef<(HTMLTableRowElement | null)[]>([]);
  const [activeRow, setActiveRow] = useState(-1);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      const typing =
        target !== null &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);

      if (event.key === "/" && !typing) {
        event.preventDefault();
        searchRef.current?.focus();
        return;
      }
      if (event.key === "Escape") {
        if (saleParam !== "" || returnParam !== "") {
          closeDrawer();
        }
        return;
      }
      if (typing || page === null || page.results.length === 0) {
        return;
      }
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        // Arrows walk the table only while no detail is open: a drawer has its own focus.
        if (saleParam !== "" || returnParam !== "") {
          return;
        }
        event.preventDefault();
        const delta = event.key === "ArrowDown" ? 1 : -1;
        const next = Math.min(Math.max(activeRow + delta, 0), page.results.length - 1);
        setActiveRow(next);
        bodyRefs.current[next]?.focus();
        return;
      }
      if (event.key === "Enter" && activeRow >= 0) {
        const row = page.results[activeRow];
        if (row) {
          event.preventDefault();
          openRow(row);
        }
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRow, page, saleParam, returnParam, params]);

  // ------ the pager
  const position = pagePosition(filters.page, page?.page_size ?? PAGE_SIZE, page?.count ?? 0);
  const totalPages = page?.pages ?? 0;

  const chips = filterChips(filters, {
    sessions: sessionOptions.data ?? [],
    customers: customerNames,
    staff: staffOptions.data ?? [],
  });

  const totals = page?.totals ?? null;
  const totalsLine =
    totals === null
      ? ""
      : [
          `${totals.sales} sales`,
          format === null ? "…" : format(totals.gross),
          `${totals.returns} returns`,
          format === null ? "…" : format(totals.return_total),
        ].join(" · ");

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
      >
        <Box>
          <Typography variant="h4" component="h1">
            Sales Manager
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Every sale and return, newest first. Read-only — a void or a return is recorded at the
            till.
          </Typography>
        </Box>
        <Button onClick={() => void rows.refetch()} disabled={rows.isFetching}>
          Refresh
        </Button>
      </Stack>

      <FilterBar
        searchRef={searchRef}
        term={term}
        onTermChange={setTerm}
        filters={filters}
        sessionOptions={sessionOptions.data ?? []}
        staffOptions={staffOptions.data ?? []}
        customerTerm={customerTerm}
        onCustomerTermChange={setCustomerTerm}
        customerHits={customerHits.data ?? []}
        onApply={applyFilter}
      />

      {chips.length === 0 ? null : (
        <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", rowGap: 1 }} data-testid="filter-chips">
          {chips.map((chip) => (
            <Chip
              key={`${chip.key}-${chip.label}`}
              label={chip.label}
              size="small"
              onDelete={() => applyFilter(chip.key, null)}
              data-testid={`chip-${chip.key}`}
            />
          ))}
          <Button size="small" onClick={clearAll} data-testid="clear-all">
            Clear all
          </Button>
        </Stack>
      )}

      {page !== null && rows.isError ? (
        <Alert
          severity="warning"
          data-testid="stale-rows"
          action={
            <Button color="inherit" size="small" onClick={() => void rows.refetch()}>
              Retry
            </Button>
          }
        >
          Could not refresh — showing the rows as they were last read.
        </Alert>
      ) : null}

      {page === null ? (
        rows.isPending ? (
          <LoadingRows />
        ) : (
          <ErrorPanel error={rows.error} onRetry={() => void rows.refetch()} />
        )
      ) : (
        <Paper data-testid="ledger">
          <Table size="small" aria-label="Sales and returns" sx={{ fontVariantNumeric: "tabular-nums" }}>
            <TableHead>
              <TableRow>
                <SortCell filters={filters} onSort={applyFilter} column="Number" sortKey="number">
                  Number
                </SortCell>
                <TableCell>Type</TableCell>
                <SortCell filters={filters} onSort={applyFilter} column="Date / time" sortKey="occurred_at">
                  Date / time
                </SortCell>
                <TableCell>Session</TableCell>
                <SortCell filters={filters} onSort={applyFilter} column="Customer" sortKey="customer">
                  Customer
                </SortCell>
                <TableCell>Cashier</TableCell>
                <TableCell>Payment</TableCell>
                <SortCell filters={filters} onSort={applyFilter} column="Total" sortKey="total" align="right">
                  Total
                </SortCell>
                <TableCell>State</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {page.results.map((row, index) => (
                <TableRow
                  key={`${row.kind}-${row.number}`}
                  hover
                  tabIndex={index === activeRow ? 0 : -1}
                  ref={(element) => {
                    bodyRefs.current[index] = element;
                  }}
                  onClick={() => openRow(row)}
                  onFocus={() => setActiveRow(index)}
                  data-testid={`row-${row.kind}-${row.number}`}
                  sx={{ cursor: "pointer" }}
                >
                  <TableCell sx={{ fontFamily: "monospace" }}>{row.number}</TableCell>
                  <TableCell>
                    <Chip size="small" label={row.kind} data-testid={`row-type-${row.number}`} />
                  </TableCell>
                  <TableCell>{formatShopDateTime(row.occurred_at)}</TableCell>
                  <TableCell>
                    <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
                      <span>{row.session.ref}</span>
                      {isOpenSession(row.session.state) ? (
                        <Chip size="small" label="OPEN" color="primary" />
                      ) : null}
                    </Stack>
                  </TableCell>
                  <TableCell>{row.customer ?? "Walk-in"}</TableCell>
                  <TableCell>{row.cashier}</TableCell>
                  <TableCell>
                    <PaymentChips payments={row.payments} />
                  </TableCell>
                  <TableCell
                    align="right"
                    data-testid={`row-total-${row.number}`}
                    sx={isNegativeMoney(row.total) ? { color: "error.main" } : undefined}
                  >
                    <Money amount={row.total} />
                  </TableCell>
                  <TableCell>
                    <StateBadge state={row.state} number={row.number} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>

          {page.results.length === 0 ? (
            <Typography variant="body2" color="text.secondary" sx={{ p: 3 }} data-testid="ledger-empty">
              {filters.session !== ""
                ? "No sales yet in this session."
                : hasFilters(filters)
                  ? "No sales match these filters."
                  : "No sales yet."}
            </Typography>
          ) : null}

          <Stack
            direction={{ xs: "column", sm: "row" }}
            spacing={2}
            sx={{ p: 2, justifyContent: "space-between", alignItems: { sm: "center" } }}
            data-testid="ledger-footer"
          >
            <Typography variant="body2" data-testid="totals">
              {totalsLine}
            </Typography>
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Typography variant="body2" color="text.secondary" data-testid="page-position">
                {position.rows} · {position.pages}
              </Typography>
              <Button
                size="small"
                disabled={filters.page <= 1}
                onClick={() => applyFilter("page", String(filters.page - 1))}
                data-testid="page-prev"
              >
                Previous
              </Button>
              <Button
                size="small"
                disabled={totalPages === 0 || filters.page >= totalPages}
                onClick={() => applyFilter("page", String(filters.page + 1))}
                data-testid="page-next"
              >
                Next
              </Button>
            </Stack>
          </Stack>
        </Paper>
      )}

      <DetailDrawer
        target={target}
        onClose={closeDrawer}
        onRowChanged={() => {
          void invalidateResources(queryClient, "ledger", "ledgerSale");
        }}
        onOpenSale={(number) => {
          const next = new URLSearchParams(params);
          next.delete("return");
          next.set("sale", number);
          setParams(next);
        }}
      />
    </Stack>
  );
}

/** The id the **Advanced** button points at, so `aria-controls` names a real region (spec §7). */
const ADVANCED_FILTERS_ID = "sales-manager-advanced-filters";

/**
 * The filter card: every filter of PRD §6, each writing one URL parameter (spec §7).
 *
 * Two tiers, because the daily filters must not be buried under the rare ones. The primary row
 * holds search, the single date, payment, state and type. Session, the date range, customer name
 * and cashier sit behind a labelled **Advanced** button that opens a plain block — no dialog, so
 * the tab order walks straight into it. The button says how many advanced filters are narrowing
 * the list, and the region starts open when the URL already carries one, so a bookmarked view
 * cannot hide the filter that defines it. Collapsing hides the inputs and clears nothing: each
 * one reads its value from the URL, so reopening shows the same filter again.
 */
function FilterBar({
  searchRef,
  term,
  onTermChange,
  filters,
  sessionOptions,
  staffOptions,
  customerTerm,
  onCustomerTermChange,
  customerHits,
  onApply,
}: {
  searchRef: React.RefObject<HTMLInputElement | null>;
  term: string;
  onTermChange: (value: string) => void;
  filters: ReturnType<typeof readFilters>;
  sessionOptions: SessionOption[];
  staffOptions: StaffOption[];
  customerTerm: string;
  onCustomerTermChange: (value: string) => void;
  customerHits: { id: number; name: string }[];
  onApply: (key: LedgerFilterKey, value: string | null) => void;
}) {
  // The first render only: after that the toggle belongs to the operator (spec §7).
  const [advancedOpen, setAdvancedOpen] = useState(() => advancedFilterCount(filters) > 0);
  const advancedCount = advancedFilterCount(filters);

  return (
    <Paper sx={{ p: 2 }} data-testid="filter-bar">
      <Stack spacing={2}>
        <Stack direction={{ xs: "column", md: "row" }} spacing={2} sx={{ flexWrap: "wrap", rowGap: 2 }}>
          <UppercaseTextField
            name="search"
            label="Search a number"
            placeholder="000123, RET-45 or 45"
            size="small"
            value={term}
            inputRef={searchRef}
            onValueChange={onTermChange}
            sx={{ minWidth: 220 }}
            data-testid="search"
          />

          <TextField
            label="Date"
            type="date"
            size="small"
            value={filters.date}
            onChange={(event) => onApply("date", event.target.value)}
            slotProps={{ inputLabel: { shrink: true } }}
            data-testid="date-filter"
          />

          <TextField
            select
            label="Payment"
            size="small"
            value={filters.payment}
            onChange={(event) => onApply("payment", event.target.value)}
            sx={{ minWidth: 150 }}
            data-testid="payment-filter"
          >
            <MenuItem value="">Any payment</MenuItem>
            {PAYMENT_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>

          <TextField
            select
            label="State"
            size="small"
            value={filters.state === "" ? "ALL" : filters.state}
            onChange={(event) => onApply("state", event.target.value)}
            sx={{ minWidth: 170 }}
            data-testid="state-filter"
          >
            {STATE_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>

          <TextField
            select
            label="Type"
            size="small"
            value={filters.type === "" ? "ALL" : filters.type}
            onChange={(event) => onApply("type", event.target.value)}
            sx={{ minWidth: 130 }}
            data-testid="type-filter"
          >
            {TYPE_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
        </Stack>

        <Box>
          <Button
            size="small"
            onClick={() => setAdvancedOpen((open) => !open)}
            aria-expanded={advancedOpen}
            aria-controls={ADVANCED_FILTERS_ID}
            data-testid="advanced-toggle"
          >
            {advancedCount === 0 ? "Advanced" : `Advanced (${advancedCount})`}
          </Button>
        </Box>

        <Collapse in={advancedOpen} unmountOnExit>
          <Stack id={ADVANCED_FILTERS_ID} spacing={2} data-testid="advanced-filters">
            <Stack direction={{ xs: "column", md: "row" }} spacing={2} sx={{ flexWrap: "wrap", rowGap: 2 }}>
              <TextField
                select
                label="Session"
                size="small"
                value={filters.session}
                onChange={(event) => onApply("session", event.target.value)}
                sx={{ minWidth: 280 }}
                data-testid="session-filter"
              >
                <MenuItem value="">All sessions</MenuItem>
                {sessionOptions.map((option) => (
                  <MenuItem key={option.id} value={String(option.id)}>
                    {sessionOptionLabel(option)}
                  </MenuItem>
                ))}
              </TextField>

              <TextField
                label="From"
                type="date"
                size="small"
                value={filters.dateFrom}
                onChange={(event) => onApply("date_from", event.target.value)}
                slotProps={{ inputLabel: { shrink: true } }}
                data-testid="date-from-filter"
              />

              <TextField
                label="To"
                type="date"
                size="small"
                value={filters.dateTo}
                onChange={(event) => onApply("date_to", event.target.value)}
                slotProps={{ inputLabel: { shrink: true } }}
                data-testid="date-to-filter"
              />

              <TextField
                select
                label="Cashier"
                size="small"
                value={filters.cashier}
                onChange={(event) => onApply("cashier", event.target.value)}
                sx={{ minWidth: 180 }}
                data-testid="cashier-filter"
              >
                <MenuItem value="">Any cashier</MenuItem>
                {staffOptions.map((option) => (
                  <MenuItem key={option.id} value={String(option.id)}>
                    {option.name}
                  </MenuItem>
                ))}
              </TextField>
            </Stack>

            <Stack direction={{ xs: "column", md: "row" }} spacing={2} sx={{ alignItems: { md: "center" } }}>
              <UppercaseTextField
                name="customer"
                label="Customer name"
                size="small"
                value={customerTerm}
                onValueChange={onCustomerTermChange}
                sx={{ minWidth: 220 }}
                data-testid="customer-filter"
              />
              <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", rowGap: 1 }}>
                {customerHits.map((hit) => (
                  <Chip
                    key={hit.id}
                    label={hit.name}
                    size="small"
                    variant="outlined"
                    onClick={() => onApply("customer", String(hit.id))}
                    data-testid={`customer-hit-${hit.id}`}
                  />
                ))}
                <Chip
                  label="Walk-in"
                  size="small"
                  variant="outlined"
                  onClick={() => onApply("customer", WALK_IN)}
                  data-testid="customer-walk-in"
                />
              </Stack>
            </Stack>
          </Stack>
        </Collapse>
      </Stack>
    </Paper>
  );
}

function SortCell({
  filters,
  onSort,
  column,
  sortKey,
  align,
  children,
}: {
  filters: ReturnType<typeof readFilters>;
  onSort: (key: LedgerFilterKey, value: string | null) => void;
  column: string;
  sortKey: "occurred_at" | "number" | "total" | "customer";
  align?: "right";
  children: React.ReactNode;
}) {
  const active = filters.sort === sortKey;
  return (
    <TableCell
      align={align}
      sortDirection={active ? "desc" : false}
      aria-sort={active ? "descending" : "none"}
      data-testid={`sort-${sortKey}`}
    >
      <Button
        size="small"
        onClick={() => onSort("sort", sortKey)}
        sx={{ textTransform: "none", minWidth: 0, p: 0 }}
        aria-label={`Sort by ${column}`}
      >
        {children}
      </Button>
    </TableCell>
  );
}

function PaymentChips({ payments }: { payments: string[] }) {
  if (payments.length === 0) {
    return <Typography variant="body2">—</Typography>;
  }
  return (
    <Stack direction="row" spacing={0.5} sx={{ flexWrap: "wrap", rowGap: 0.5 }}>
      {payments.map((payment) => (
        <Chip key={payment} size="small" label={payment} variant="outlined" />
      ))}
    </Stack>
  );
}

/** The state badge: text first, colour second (PRD §14). */
function StateBadge({ state, number }: { state: string; number: string }) {
  const badge = stateBadge(state);
  return (
    <Chip
      size="small"
      label={badge.label}
      color={badge.color}
      data-testid={`row-state-${number}`}
    />
  );
}

/** Skeleton rows while the first page loads — a list, not a spinner (frontend.md §7). */
function LoadingRows() {
  return (
    <Paper sx={{ p: 2 }} aria-busy="true" data-testid="ledger-loading">
      <Stack spacing={1}>
        {[0, 1, 2, 3, 4].map((index) => (
          <Skeleton key={index} variant="rounded" height={32} />
        ))}
      </Stack>
    </Paper>
  );
}
