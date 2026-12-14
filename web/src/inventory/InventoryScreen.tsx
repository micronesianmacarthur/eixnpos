/**
 * `/inventory` — the catalogue (inventory PRD §1, §1.7; spec §7-§8).
 *
 * One server query answers every view of this list: the search, the five filters and the
 * dashboard's `/inventory?low_stock=1` link all become `GET /api/products` parameters, 25 to a
 * page, and each row carries the server's own `stock_status`, which the Status column states. There
 * is no second low-stock list here — the dashboard's card counts the same predicate the server
 * applies.
 *
 * Writes are Manager/Admin only (PRD "Users and permissions"): a cashier reads the list and its
 * rows and sees no create, edit or archive affordance. A refused write is still shown inline —
 * the server is the control, the hidden button is only the affordance (frontend.md §4).
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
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

import { ErrorPanel, ErrorSurface } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { useDebouncedValue } from "../sale/useDebouncedValue";
import {
  archiveProduct,
  createProduct,
  fetchCategories,
  fetchProducts,
  fetchSuppliers,
  restoreProduct,
  type Product,
  type ProductDraft,
  type StockStatus,
  type SupplierRow,
} from "./api";
import {
  canWrite,
  draftToPayload,
  emptyDraft,
  hasFilters,
  KIND_OPTIONS,
  LOW_OR_OUT,
  pagePosition,
  readFilters,
  showsStock,
  STATUS_OPTIONS,
  STOCK_LEVEL_OPTIONS,
  stockSelectValue,
  toRequest,
  validateDraft,
  withFilter,
  withStockLevel,
  type ProductFilterKey,
} from "./catalogue";
import { CategoriesDialog } from "./CategoriesDialog";
import { ProductFields } from "./ProductFields";
import { ReasonDialog } from "./ReasonDialog";

const PAGE_SIZE = 25;

/** The archive/restore request the list's reason dialog is about to make. */
type ChangeTarget = {
  product: Product;
  action: "archive" | "restore";
  key: string;
  reason: string;
};

export function InventoryScreen() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const session = useSession();
  const role = session.status === "authenticated" ? session.user.role : "";
  const staff = canWrite(role);

  const filters = readFilters(params);
  const request = toRequest(filters);

  const products = useResourceQuery("products", () => fetchProducts(request), request);
  const categories = useResourceQuery(
    "categories",
    () => fetchCategories("active"),
    { status: "active" },
  );
  const suppliers = useResourceQuery(
    "suppliers",
    () => fetchSuppliers("active"),
    { status: "active" },
  );

  const page = products.data ?? null;

  // ------ the search field: typed locally, debounced, then put in the URL
  const [term, setTerm] = useState(filters.search);
  const searchRef = useRef<HTMLInputElement | null>(null);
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

  function applyFilter(key: ProductFilterKey, value: string | null): void {
    setParams(withFilter(params, key, value));
  }

  function clearFilters(): void {
    const next = new URLSearchParams(params);
    for (const key of [
      "search",
      "category",
      "supplier",
      "kind",
      "status",
      "stock",
      "low_stock",
    ]) {
      next.delete(key);
    }
    next.delete("page");
    setTerm("");
    setParams(next);
  }

  // ------ create
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState<ProductDraft>(emptyDraft);
  const [draftErrors, setDraftErrors] = useState<Record<string, string>>({});
  const createKey = useRef<string | null>(null);
  const create = useMutation({
    mutationFn: () => createProduct(draftToPayload(draft), createKey.current ?? ""),
    onSuccess: (product) => {
      createKey.current = null;
      setCreating(false);
      setDraft(emptyDraft());
      setDraftErrors({});
      void invalidateResources(queryClient, "products", "product");
      void navigate(`/inventory/products/${product.id}`);
    },
  });

  function openCreate(): void {
    create.reset();
    setDraft(emptyDraft());
    setDraftErrors({});
    createKey.current = crypto.randomUUID();
    setCreating(true);
  }

  function submitCreate(): void {
    const errors = validateDraft(draft);
    setDraftErrors(errors);
    if (Object.keys(errors).length > 0) {
      return;
    }
    create.mutate();
  }

  const createError = create.error ? presentApiError(create.error) : null;
  const createFieldErrors =
    createError?.surface === "fields" ? createError.fields : ({} as Record<string, string>);

  // ------ archive / restore from a row
  const [target, setTarget] = useState<ChangeTarget | null>(null);
  const change = useMutation({
    mutationFn: (chosen: ChangeTarget) =>
      chosen.action === "archive"
        ? archiveProduct(chosen.product.id, chosen.reason, chosen.key)
        : restoreProduct(chosen.product.id, chosen.reason, chosen.key),
    onSuccess: () => {
      setTarget(null);
      void invalidateResources(queryClient, "products", "product");
    },
  });
  const changeError = change.error ? presentApiError(change.error) : null;

  // ------ categories
  const [categoriesOpen, setCategoriesOpen] = useState(false);

  const position = pagePosition(filters.page, page?.page_size ?? PAGE_SIZE, page?.count ?? 0);
  const totalPages = page?.pages ?? 0;
  const stockValue = stockSelectValue(filters);

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", md: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { md: "center" } }}
      >
        <Stack spacing={0.5}>
          <Typography variant="h4" component="h1">
            Inventory
          </Typography>
          <Typography variant="body2" color="text.secondary">
            The catalogue: every product, its stock and the price it sells at.
          </Typography>
        </Stack>
        <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", rowGap: 1 }}>
          <Button onClick={() => void products.refetch()} disabled={products.isFetching}>
            Refresh
          </Button>
          {/* The count sheet is the one stock flow a cashier may use, so its way in is not behind
              the staff gate (inventory-adjustments PRD "Users and permissions"). */}
          <Button component={Link} to="/inventory/adjustments" data-testid="open-adjustments">
            Stock counts
          </Button>
          {/* Executing a repack is every signed-in role's job; only the mapping write is staff's,
              and the screen hides that itself (inventory PRD §4.5, spec §8). */}
          <Button component={Link} to="/repack" data-testid="open-repack">
            Repack
          </Button>
          {staff ? (
            <>
              {/* The stock flows that commit stock live on their own routes (frontend.md §2);
                  Inventory is the area that owns them, so this is the internal navigation
                  base.md allows. */}
              <Button component={Link} to="/inventory/receive" data-testid="open-receive">
                Receive stock
              </Button>
              <Button component={Link} to="/opening-stock" data-testid="open-opening-stock">
                Opening stock
              </Button>
              <Button onClick={() => setCategoriesOpen(true)} data-testid="open-categories">
                Categories
              </Button>
              <Button variant="contained" onClick={openCreate} data-testid="new-product">
                New product
              </Button>
            </>
          ) : null}
        </Stack>
      </Stack>

      <Paper sx={{ p: 2 }} data-testid="filter-bar">
        <Stack direction={{ xs: "column", md: "row" }} spacing={2} sx={{ flexWrap: "wrap", rowGap: 2 }}>
          <UppercaseTextField
            name="search"
            label="Search"
            placeholder="Name or SKU"
            size="small"
            value={term}
            inputRef={searchRef}
            onValueChange={setTerm}
            sx={{ minWidth: 220 }}
            data-testid="search"
          />

          <TextField
            select
            label="Category"
            size="small"
            value={filters.category}
            onChange={(event) => applyFilter("category", event.target.value)}
            sx={{ minWidth: 180 }}
            data-testid="category-filter"
          >
            <MenuItem value="">Any category</MenuItem>
            {(categories.data?.results ?? []).map((category) => (
              <MenuItem key={category.id} value={String(category.id)}>
                {category.name}
              </MenuItem>
            ))}
          </TextField>

          <TextField
            select
            label="Supplier"
            size="small"
            value={filters.supplier}
            onChange={(event) => applyFilter("supplier", event.target.value)}
            sx={{ minWidth: 180 }}
            data-testid="supplier-filter"
          >
            <MenuItem value="">Any supplier</MenuItem>
            {(suppliers.data?.results ?? []).map((supplier) => (
              <MenuItem key={supplier.id} value={String(supplier.id)}>
                {supplier.name}
              </MenuItem>
            ))}
          </TextField>

          <TextField
            select
            label="Kind"
            size="small"
            value={filters.kind}
            onChange={(event) => applyFilter("kind", event.target.value)}
            sx={{ minWidth: 150 }}
            data-testid="kind-filter"
          >
            {KIND_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>

          <TextField
            select
            label="Status"
            size="small"
            value={filters.status}
            onChange={(event) => applyFilter("status", event.target.value)}
            sx={{ minWidth: 140 }}
            data-testid="status-filter"
          >
            {STATUS_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>

          <TextField
            select
            label="Stock level"
            size="small"
            value={stockValue}
            onChange={(event) => setParams(withStockLevel(params, event.target.value))}
            sx={{ minWidth: 180 }}
            data-testid="stock-filter"
          >
            {STOCK_LEVEL_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
            {/* The dashboard's `/inventory?low_stock=1` link keeps its rows and reads as this
                option, which writes the alias back rather than a level the server cannot name. */}
            {filters.lowStock ? (
              <MenuItem value={LOW_OR_OUT}>Low or out</MenuItem>
            ) : null}
          </TextField>

          {hasFilters(filters) ? (
            <Button size="small" onClick={clearFilters} data-testid="clear-filters">
              Clear filters
            </Button>
          ) : null}
        </Stack>
      </Paper>

      {page !== null && products.isError ? (
        <Alert
          severity="warning"
          data-testid="stale-products"
          action={
            <Button color="inherit" size="small" onClick={() => void products.refetch()}>
              Retry
            </Button>
          }
        >
          Could not refresh — showing the catalogue as it was last read.
        </Alert>
      ) : null}

      {page === null ? (
        products.isPending ? (
          <LoadingRows />
        ) : (
          <ErrorPanel error={products.error} onRetry={() => void products.refetch()} />
        )
      ) : (
        <Paper data-testid="catalogue">
          <Table
            size="small"
            aria-label="Products"
            sx={{ fontVariantNumeric: "tabular-nums" }}
          >
            <TableHead>
              <TableRow>
                <TableCell>SKU</TableCell>
                <TableCell>Name</TableCell>
                <TableCell>Category</TableCell>
                <TableCell>Kind</TableCell>
                <TableCell align="right">Stock</TableCell>
                <TableCell align="right">Minimum</TableCell>
                <TableCell align="right">Retail</TableCell>
                <TableCell>Status</TableCell>
                {staff ? <TableCell align="right">Actions</TableCell> : null}
              </TableRow>
            </TableHead>
            <TableBody>
              {page.results.map((product) => (
                <TableRow
                  key={product.id}
                  hover
                  data-testid={`product-${product.sku}`}
                  // An archived row keeps its identity when a filter shows it: the row's text is
                  // muted and the chip beside the name says why, so lifecycle and stock level never
                  // compete for the Status column (PRD §1.7, spec §8).
                  sx={
                    product.status === "ARCHIVED"
                      ? { "& .MuiTableCell-root": { color: "text.disabled" } }
                      : undefined
                  }
                >
                  <TableCell sx={{ fontFamily: "monospace" }}>
                    <Link to={`/inventory/products/${product.id}`}>{product.sku}</Link>
                  </TableCell>
                  <TableCell>
                    <Stack
                      direction="row"
                      spacing={0.75}
                      sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 0.5 }}
                    >
                      <Link to={`/inventory/products/${product.id}`}>{product.name}</Link>
                      {product.status === "ARCHIVED" ? (
                        <Chip
                          size="small"
                          label="Archived"
                          data-testid={`archived-${product.sku}`}
                        />
                      ) : null}
                    </Stack>
                  </TableCell>
                  <TableCell>{product.category?.name ?? "—"}</TableCell>
                  <TableCell>
                    <Stack direction="row" spacing={0.5} sx={{ flexWrap: "wrap", rowGap: 0.5 }}>
                      <Chip
                        size="small"
                        label={product.kind === "STOCKED" ? "Stocked" : "Non-stock"}
                        variant="outlined"
                      />
                      {product.is_pass_through ? (
                        <Chip
                          size="small"
                          label="PASS-THROUGH"
                          color="info"
                          data-testid={`pass-through-${product.sku}`}
                        />
                      ) : null}
                    </Stack>
                  </TableCell>
                  <TableCell align="right">
                    {/* The on-hand figure is a number again: the level is stated once, in the
                        Status column, and never twice (PRD §1.7). */}
                    {showsStock(product) ? (
                      <span data-testid={`on-hand-${product.sku}`}>
                        {formatQuantity(product.on_hand_qty)}
                      </span>
                    ) : (
                      "—"
                    )}
                  </TableCell>
                  <TableCell align="right">
                    {showsStock(product) && product.min_stock_level !== null
                      ? formatQuantity(product.min_stock_level)
                      : "—"}
                  </TableCell>
                  <TableCell align="right">
                    {product.retail_price === null ? "—" : <Money amount={product.retail_price} />}
                  </TableCell>
                  <TableCell>
                    <StockLevelChip sku={product.sku} status={product.stock_status} />
                  </TableCell>
                  {staff ? (
                    <TableCell align="right">
                      <Stack direction="row" spacing={0.5} sx={{ justifyContent: "flex-end" }}>
                        <Button
                          size="small"
                          component={Link}
                          to={`/inventory/products/${product.id}?edit=1`}
                          data-testid={`edit-${product.sku}`}
                        >
                          Edit
                        </Button>
                        <Button
                          size="small"
                          color={product.is_active ? "error" : "primary"}
                          onClick={() => {
                            change.reset();
                            setTarget({
                              product,
                              action: product.is_active ? "archive" : "restore",
                              key: crypto.randomUUID(),
                              reason: "",
                            });
                          }}
                          data-testid={`${product.is_active ? "archive" : "restore"}-${product.sku}`}
                        >
                          {product.is_active ? "Archive" : "Restore"}
                        </Button>
                      </Stack>
                    </TableCell>
                  ) : null}
                </TableRow>
              ))}
            </TableBody>
          </Table>

          {page.results.length === 0 ? (
            <Typography
              variant="body2"
              color="text.secondary"
              sx={{ p: 3 }}
              data-testid="catalogue-empty"
            >
              {filters.lowStock
                ? "No low-stock products."
                : hasFilters(filters)
                  ? "No products match these filters."
                  : "No products yet."}
            </Typography>
          ) : null}

          <Stack
            direction={{ xs: "column", sm: "row" }}
            spacing={2}
            sx={{ p: 2, justifyContent: "space-between", alignItems: { sm: "center" } }}
            data-testid="catalogue-footer"
          >
            <Typography variant="body2" color="text.secondary" data-testid="page-position">
              {position.rows} · {position.pages}
            </Typography>
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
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

      <Dialog
        open={creating}
        onClose={() => {
          if (!create.isPending) {
            setCreating(false);
          }
        }}
        fullWidth
        maxWidth="md"
        aria-labelledby="new-product-title"
        data-testid="new-product-dialog"
      >
        <DialogTitle id="new-product-title">New product</DialogTitle>
        <DialogContent>
          {createError !== null ? <ErrorSurface presented={createError} /> : null}
          <ProductFields
            draft={draft}
            onChange={(patch) => setDraft((current) => ({ ...current, ...patch }))}
            categories={categories.data?.results ?? []}
            suppliers={(suppliers.data?.results ?? []).map(toOption)}
            errors={{ ...createFieldErrors, ...draftErrors }}
            idPrefix="new-product"
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setCreating(false)} disabled={create.isPending}>
            Cancel
          </Button>
          <Button
            variant="contained"
            onClick={submitCreate}
            disabled={create.isPending}
            data-testid="new-product-save"
          >
            Create product
          </Button>
        </DialogActions>
      </Dialog>

      <ReasonDialog
        key={target?.key ?? "no-change"}
        open={target !== null}
        action={target?.action ?? "archive"}
        productName={target?.product.name ?? ""}
        pending={change.isPending}
        error={changeError}
        onConfirm={(reason) => {
          if (target !== null) {
            change.mutate({ ...target, reason });
          }
        }}
        onClose={() => {
          if (!change.isPending) {
            setTarget(null);
          }
        }}
      />

      <CategoriesDialog open={categoriesOpen} onClose={() => setCategoriesOpen(false)} />
    </Stack>
  );
}

function toOption(supplier: SupplierRow): { id: number; name: string } {
  return { id: supplier.id, name: supplier.name };
}

/** The colour each level owns — the status column states it as text, never colour alone (§1.7). */
const STOCK_CHIP = {
  OUT: { label: "OUT", color: "error" },
  LOW: { label: "LOW", color: "warning" },
  OK: { label: "OK", color: "success" },
} as const;

/**
 * One row's stock level, as the server decided it.
 *
 * `NA` is not a state to colour: an archived or non-stock product has no level, so the cell reads
 * "—" exactly like the other columns that do not apply (PRD §1.7).
 */
function StockLevelChip({ sku, status }: { sku: string; status: StockStatus }) {
  const look = status === "NA" ? null : STOCK_CHIP[status];
  if (look === null) {
    return <span data-testid={`stock-status-${sku}`}>—</span>;
  }
  return (
    <Chip
      size="small"
      label={look.label}
      color={look.color}
      data-testid={`stock-status-${sku}`}
    />
  );
}

/** Skeleton rows while the first page loads — a list, not a spinner (frontend.md §7). */
function LoadingRows() {
  return (
    <Paper sx={{ p: 2 }} aria-busy="true" data-testid="catalogue-loading">
      <Stack spacing={1}>
        {[0, 1, 2, 3, 4].map((index) => (
          <Skeleton key={index} variant="rounded" height={32} />
        ))}
      </Stack>
    </Paper>
  );
}
