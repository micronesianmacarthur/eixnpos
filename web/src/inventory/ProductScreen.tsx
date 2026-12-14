/**
 * `/inventory/products/:id` — one product: its master data, its FIFO value and its movement
 * ledger (inventory PRD §1.3-§1.5, §3.4; spec §7-§8).
 *
 * The read is `GET /api/products/{id}`; the ledger is the paginated
 * `GET /api/products/{id}/movements`; the FIFO card is the valuation report narrowed with
 * `?product=` so the screen never sums layers itself (frontend.md §5). The ledger is written per
 * FIFO layer and read per document (PRD §3.4): the table shows one line per source document at its
 * summed change, with the layers behind an expand control, and a page counts documents. Editing
 * toggles in place (`?edit=1`) and PATCHes with the `version` the form loaded: a stale form is the
 * API's `409` and the panel offers Refresh, which re-reads the row and re-seeds the form — never a
 * silent overwrite (PRD §1.3, frontend.md §4).
 *
 * A cashier reads this screen with no write affordance. If a write is still refused (a role
 * changed underneath, a direct request), the §4 table binds the server's `403` inline.
 *
 * There is no tax-category input: v1 shows the backend reference read-only and offers no tax
 * controls in the product form (PRD §1.2).
 */

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import Divider from "@mui/material/Divider";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { ErrorPanel, ErrorSurface } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { formatShopDateTime } from "../time/time";
import {
  archiveProduct,
  fetchCategories,
  fetchMovements,
  fetchProduct,
  fetchSupplier,
  fetchSuppliers,
  fetchValuation,
  restoreProduct,
  updateProduct,
  type Category,
  type Movement,
  type Product,
  type ProductDraft,
} from "./api";
import {
  canWrite,
  draftFrom,
  draftToPayload,
  pagePosition,
  showsStock,
  validateDraft,
} from "./catalogue";
import { ProductFields } from "./ProductFields";
import { ReasonDialog } from "./ReasonDialog";

const MOVEMENT_PAGE_SIZE = 10;

export function ProductScreen() {
  const { id } = useParams();
  const productId = Number.parseInt(id ?? "", 10);
  const validId = Number.isFinite(productId) && productId > 0;
  const [params, setParams] = useSearchParams();
  const queryClient = useQueryClient();
  const session = useSession();
  const staff = canWrite(session.status === "authenticated" ? session.user.role : undefined);

  const product = useResourceQuery(
    "product",
    () => fetchProduct(productId),
    { id: productId },
    { enabled: validId },
  );
  const row = product.data ?? null;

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
  const supplierId = row?.supplier ?? null;
  const supplier = useResourceQuery(
    "supplier",
    () => fetchSupplier(supplierId ?? 0),
    { id: supplierId },
    { enabled: supplierId !== null },
  );

  const stocked = row !== null && showsStock(row);
  const [movementPage, setMovementPage] = useState(1);
  const movements = useResourceQuery(
    "productMovements",
    () => fetchMovements(productId, movementPage),
    { id: productId, page: movementPage },
    { enabled: validId && stocked },
  );
  const valuation = useResourceQuery(
    "valuation",
    () => fetchValuation(productId),
    { id: productId },
    { enabled: validId && stocked },
  );

  // ------ edit mode, driven by `?edit=1` so the list's Edit action can open it directly
  const [editing, setEditing] = useState(
    () => staff && (params.get("edit") ?? "") === "1",
  );
  const [draft, setDraft] = useState<ProductDraft | null>(null);
  const [draftErrors, setDraftErrors] = useState<Record<string, string>>({});

  // The route reuses this component when one product replaces another: a new row starts at its
  // own page 1 and its own (closed) edit state, never the previous product's.
  useEffect(() => {
    setMovementPage(1);
    setEditing(staff && (params.get("edit") ?? "") === "1");
    setDraft(null);
    setDraftErrors({});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [productId]);

  // A cashier's direct URL cannot open a write affordance: the role gate is the client's half of
  // the server's control (frontend.md §3, §4).
  useEffect(() => {
    if (!staff) {
      setEditing(false);
      setDraft(null);
    }
  }, [staff]);

  useEffect(() => {
    if (editing && draft === null && row !== null) {
      setDraft(draftFrom(row));
    }
  }, [editing, draft, row]);

  function startEditing(): void {
    if (row === null) {
      return;
    }
    save.reset();
    setDraftErrors({});
    setDraft(draftFrom(row));
    setEditing(true);
    const next = new URLSearchParams(params);
    next.set("edit", "1");
    setParams(next, { replace: true });
  }

  function stopEditing(): void {
    save.reset();
    setDraftErrors({});
    setDraft(null);
    setEditing(false);
    const next = new URLSearchParams(params);
    next.delete("edit");
    setParams(next, { replace: true });
  }

  const save = useMutation({
    mutationFn: () => {
      if (row === null || draft === null) {
        throw new Error("the form is not open");
      }
      return updateProduct(row.id, draftToPayload(draft), row.version);
    },
    onSuccess: () => {
      setEditing(false);
      setDraft(null);
      setDraftErrors({});
      void invalidateResources(queryClient, "product", "products");
    },
  });

  function submitEdit(): void {
    if (draft === null) {
      return;
    }
    const errors = validateDraft(draft);
    setDraftErrors(errors);
    if (Object.keys(errors).length > 0) {
      return;
    }
    save.mutate();
  }

  const saveError = save.error ? presentApiError(save.error) : null;
  const saveFields = saveError?.surface === "fields" ? saveError.fields : {};

  async function refreshAfterConflict(): Promise<void> {
    save.reset();
    const fresh = await product.refetch();
    if (fresh.data) {
      setDraft(draftFrom(fresh.data));
      setDraftErrors({});
    }
  }

  // ------ archive / restore
  const [target, setTarget] = useState<{
    action: "archive" | "restore";
    key: string;
    reason: string;
  } | null>(null);
  const change = useMutation({
    mutationFn: (chosen: { action: "archive" | "restore"; key: string; reason: string }) => {
      if (row === null) {
        throw new Error("no product is loaded");
      }
      return chosen.action === "archive"
        ? archiveProduct(row.id, chosen.reason, chosen.key)
        : restoreProduct(row.id, chosen.reason, chosen.key);
    },
    onSuccess: () => {
      setTarget(null);
      void invalidateResources(queryClient, "product", "products");
    },
  });
  const changeError = change.error ? presentApiError(change.error) : null;

  if (!validId) {
    return <MissingProduct />;
  }
  if (product.isPending) {
    return <LoadingProduct />;
  }
  if (product.isError || row === null) {
    return (
      <ErrorPanel
        error={product.error}
        emptyState={<MissingProduct />}
        onRetry={() => void product.refetch()}
      />
    );
  }

  const categoryOptions = withProductCategory(categories.data?.results ?? [], row);
  const supplierOptions = (suppliers.data?.results ?? []).map((entry) => ({
    id: entry.id,
    name: entry.name,
  }));
  const valuationRow = valuation.data?.results[0] ?? null;
  const movementPosition = pagePosition(
    movements.data?.page ?? movementPage,
    movements.data?.page_size ?? MOVEMENT_PAGE_SIZE,
    movements.data?.count ?? 0,
  );

  return (
    <Stack spacing={2}>
      <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ justifyContent: "space-between" }}>
        <Box>
          <Button component={Link} to="/inventory" size="small" sx={{ mb: 1 }}>
            ← Inventory
          </Button>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
            <Typography variant="h4" component="h1">
              {row.name}
            </Typography>
            <Chip size="small" label={row.sku} sx={{ fontFamily: "monospace" }} />
            <Chip
              size="small"
              label={row.status === "ACTIVE" ? "Active" : "Archived"}
              color={row.status === "ACTIVE" ? "success" : "default"}
            />
            {row.is_pass_through ? <Chip size="small" label="PASS-THROUGH" color="info" /> : null}
            {row.is_low_stock ? <Chip size="small" label="LOW STOCK" color="warning" /> : null}
          </Stack>
        </Box>
        {staff ? (
          <Stack direction="row" spacing={1} sx={{ alignItems: "flex-start" }}>
            {editing ? null : (
              <Button variant="contained" onClick={startEditing} data-testid="edit-product">
                Edit
              </Button>
            )}
            <Button
              color={row.is_active ? "error" : "primary"}
              onClick={() => {
                change.reset();
                setTarget({
                  action: row.is_active ? "archive" : "restore",
                  key: crypto.randomUUID(),
                  reason: "",
                });
              }}
              data-testid="change-status"
            >
              {row.is_active ? "Archive" : "Restore"}
            </Button>
          </Stack>
        ) : null}
      </Stack>

      {editing && draft !== null ? (
        <Card data-testid="edit-form">
          <CardContent>
            <Typography variant="h6" component="h2" sx={{ mb: 2 }}>
              Edit product
            </Typography>
            {saveError !== null ? (
              <Box sx={{ mb: 2 }}>
                <ErrorSurface
                  presented={saveError}
                  onRefresh={() => void refreshAfterConflict()}
                />
              </Box>
            ) : null}
            <ProductFields
              draft={draft}
              onChange={(patch) => setDraft((current) => (current === null ? current : { ...current, ...patch }))}
              categories={categoryOptions}
              suppliers={supplierOptions}
              currentSupplier={supplier.data ?? null}
              errors={{ ...saveFields, ...draftErrors }}
              idPrefix="edit-product"
            />
            <Stack direction="row" spacing={1} sx={{ mt: 2 }}>
              <Button
                variant="contained"
                onClick={submitEdit}
                disabled={save.isPending}
                data-testid="save-product"
              >
                Save
              </Button>
              <Button onClick={stopEditing} disabled={save.isPending} data-testid="cancel-edit">
                Cancel
              </Button>
            </Stack>
          </CardContent>
        </Card>
      ) : (
        <ProductCard row={row} supplierName={supplier.data?.name ?? null} />
      )}

      {stocked ? (
        <Card data-testid="valuation-card">
          <CardContent>
            <Typography variant="h6" component="h2">
              FIFO value
            </Typography>
            {valuation.data === undefined ? (
              valuation.isPending ? (
                <Skeleton variant="rounded" height={40} />
              ) : (
                <ErrorPanel error={valuation.error} onRetry={() => void valuation.refetch()} />
              )
            ) : valuationRow === null ? (
              <Typography variant="body2" color="text.secondary" data-testid="valuation-empty">
                No FIFO layers remain, so nothing is valued. The on-hand figure above should be
                zero.
              </Typography>
            ) : (
              <Stack direction={{ xs: "column", sm: "row" }} spacing={3} data-testid="valuation">
                <Stack>
                  <Typography variant="caption" color="text.secondary">
                    Quantity in layers
                  </Typography>
                  <Typography data-testid="valuation-qty">
                    {formatQuantity(valuationRow.qty)}
                  </Typography>
                </Stack>
                <Stack>
                  <Typography variant="caption" color="text.secondary">
                    Remaining value
                  </Typography>
                  <Typography data-testid="valuation-value">
                    <Money amount={valuationRow.value} />
                  </Typography>
                </Stack>
              </Stack>
            )}
          </CardContent>
        </Card>
      ) : null}

      {stocked ? (
        <Card data-testid="movements-card">
          <CardContent>
            <Typography variant="h6" component="h2" sx={{ mb: 1 }}>
              Stock movements
            </Typography>
            {movements.data === undefined ? (
              movements.isPending ? (
                <Skeleton variant="rounded" height={120} />
              ) : (
                <ErrorPanel error={movements.error} onRetry={() => void movements.refetch()} />
              )
            ) : (
              <>
                <Table size="small" aria-label="Stock movements" sx={{ fontVariantNumeric: "tabular-nums" }}>
                  <TableHead>
                    <TableRow>
                      <TableCell>When</TableCell>
                      <TableCell align="right">Change</TableCell>
                      <TableCell>Source</TableCell>
                      <TableCell align="right">Unit cost</TableCell>
                      <TableCell align="right">On hand after</TableCell>
                      <TableCell>Operator</TableCell>
                      <TableCell>Note</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {movements.data.results.map((document, index) => (
                      // A page is a set of documents: the next page's rows start closed rather
                      // than inheriting the expansion of whatever sat at that index before.
                      <MovementRows
                        key={`${movementPage}:${index}`}
                        document={document}
                        index={index}
                      />
                    ))}
                  </TableBody>
                </Table>
                {movements.data.results.length === 0 ? (
                  <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }} data-testid="movements-empty">
                    No stock movements yet.
                  </Typography>
                ) : null}
                <Stack
                  direction={{ xs: "column", sm: "row" }}
                  spacing={2}
                  sx={{ mt: 2, justifyContent: "space-between", alignItems: { sm: "center" } }}
                  data-testid="movements-footer"
                >
                  <Typography variant="body2" color="text.secondary" data-testid="movements-position">
                    {movementPosition.rows} · {movementPosition.pages}
                  </Typography>
                  <Stack direction="row" spacing={1}>
                    <Button
                      size="small"
                      disabled={movementPage <= 1}
                      onClick={() => setMovementPage((current) => Math.max(current - 1, 1))}
                      data-testid="movements-prev"
                    >
                      Previous
                    </Button>
                    <Button
                      size="small"
                      disabled={
                        movements.data.pages === 0 || movementPage >= movements.data.pages
                      }
                      onClick={() => setMovementPage((current) => current + 1)}
                      data-testid="movements-next"
                    >
                      Next
                    </Button>
                  </Stack>
                </Stack>
              </>
            )}
          </CardContent>
        </Card>
      ) : null}

      <ReasonDialog
        key={target?.key ?? "no-change"}
        open={target !== null}
        action={target?.action ?? "archive"}
        productName={row.name}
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
    </Stack>
  );
}

/**
 * One ledger line as the screen reads it: a source document, not a FIFO layer (PRD §3.4, spec §8).
 *
 * The row carries the document's own figures — the summed change, the latest layer's resulting
 * on-hand — because the server already folded them. A document written over more than one FIFO
 * layer opens an expansion listing each layer's time, change, cost and resulting on-hand, indented
 * under it; a single-layer document has nothing behind it, so it carries no control at all. The
 * expansion is a labelled button, never an icon alone, and `aria-expanded` tells a screen reader
 * whether the layers below are showing.
 */
function MovementRows({ document, index }: { document: Movement; index: number }) {
  const [open, setOpen] = useState(false);
  const layers = document.movements;
  const panelId = `movement-layers-${index}`;

  return (
    <>
      <TableRow data-testid="movement-row">
        <TableCell>
          {/* The control sits under the instant, not beside it: every row's time stays on the
              same left edge, and the column does not widen for the documents that can expand. */}
          <Typography variant="body2">{formatShopDateTime(document.at)}</Typography>
          {layers.length > 1 ? (
            <Button
              size="small"
              aria-expanded={open}
              aria-controls={open ? panelId : undefined}
              onClick={() => setOpen((current) => !current)}
              data-testid="movement-expand"
              sx={{ px: 0, minWidth: 0 }}
            >
              {open ? "Hide layers" : `Show ${layers.length} layers`}
            </Button>
          ) : null}
        </TableCell>
        <TableCell align="right" data-testid="movement-delta">
          {signedQuantity(document.qty_delta)}
        </TableCell>
        <TableCell>{sourceLabel(document.source_type)}</TableCell>
        <TableCell align="right" data-testid="movement-cost">
          {documentUnitCost(document)}
        </TableCell>
        <TableCell align="right">{formatQuantity(document.on_hand_after)}</TableCell>
        <TableCell>{document.operator_name}</TableCell>
        <TableCell>{document.note ?? "—"}</TableCell>
      </TableRow>
      {open ? (
        <TableRow id={panelId} data-testid="movement-layers">
          <TableCell colSpan={7} sx={{ py: 0.5, pl: 6 }}>
            <Table
              size="small"
              aria-label="Layer movements"
              sx={{ fontVariantNumeric: "tabular-nums" }}
            >
              <TableHead>
                <TableRow>
                  <TableCell>When</TableCell>
                  <TableCell align="right">Change</TableCell>
                  <TableCell align="right">Unit cost</TableCell>
                  <TableCell align="right">On hand after</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {layers.map((layer) => (
                  <TableRow key={layer.id} data-testid="movement-layer">
                    <TableCell>{formatShopDateTime(layer.at)}</TableCell>
                    <TableCell align="right">{signedQuantity(layer.qty_delta)}</TableCell>
                    <TableCell align="right">
                      {layer.unit_cost === null ? "—" : <Money amount={layer.unit_cost} />}
                    </TableCell>
                    <TableCell align="right">{formatQuantity(layer.on_hand_after)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableCell>
        </TableRow>
      ) : null}
    </>
  );
}

/**
 * The document's cost, or honestly why it has none (PRD §3.4, spec §8).
 *
 * The server reports `unit_cost: null` both for "no cost at all" and for "the layers disagree",
 * so the layers decide which the operator is told: different costs read "mixed" rather than an
 * average or one layer's figure, and a document with no cost anywhere reads "—". Nothing here is
 * summed or averaged — both figures come from the response.
 */
function documentUnitCost(document: Movement): React.ReactNode {
  if (document.unit_cost !== null) {
    return <Money amount={document.unit_cost} />;
  }
  const distinct = new Set(document.movements.map((layer) => layer.unit_cost));
  return distinct.size > 1 ? "mixed" : "—";
}

/** The read-only master data, with no stock figures for a non-stock product (PRD §1.1, §1.2). */
function ProductCard({ row, supplierName }: { row: Product; supplierName: string | null }) {
  return (
    <Card data-testid="product-card">
      <CardContent>
        <Typography variant="h6" component="h2" sx={{ mb: 2 }}>
          Product
        </Typography>
        <Stack spacing={1.5}>
          <Field label="Name" value={row.name} testId="field-name" />
          <Field label="SKU" value={row.sku} testId="field-sku" mono />
          <Field label="Category" value={row.category?.name ?? "No category"} testId="field-category" />
          <Field
            label="Supplier"
            value={
              row.supplier === null
                ? "No supplier"
                : (supplierName ?? `Supplier #${row.supplier}`)
            }
            testId="field-supplier"
          />
          <Field
            label="Kind"
            value={row.kind === "STOCKED" ? "Stocked" : "Non-stock"}
            testId="field-kind"
          />
          {row.kind === "NON_STOCK" ? (
            <Field
              label="Pass-through"
              value={row.is_pass_through ? "Yes — sold at cost, zero margin" : "No"}
              testId="field-pass-through"
            />
          ) : null}
          {/* Read-only on purpose: v1 has no tax controls in the product form (PRD §1.2). */}
          <Field
            label="Tax category"
            value={`Reference #${row.tax_category}`}
            hint="Set in App Settings. This version has no tax controls in the product form."
            testId="field-tax-category"
          />
          <Field
            label="Cost price"
            value={row.cost_price === null ? "—" : <Money amount={row.cost_price} />}
            testId="field-cost"
          />
          <Field
            label="Retail price"
            value={row.retail_price === null ? "—" : <Money amount={row.retail_price} />}
            testId="field-retail"
          />
          {showsStock(row) ? (
            <>
              <Divider />
              <Field
                label="On hand"
                value={
                  <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                    <span data-testid="field-on-hand">{formatQuantity(row.on_hand_qty)}</span>
                    {row.is_low_stock ? <Chip size="small" label="LOW" color="warning" /> : null}
                  </Stack>
                }
                testId="field-on-hand-row"
              />
              <Field
                label="Minimum stock"
                value={
                  row.min_stock_level === null ? "—" : formatQuantity(row.min_stock_level)
                }
                testId="field-minimum"
              />
            </>
          ) : (
            <>
              <Divider />
              <Typography variant="body2" color="text.secondary" data-testid="no-stock-figures">
                Stock is not tracked for a non-stock product: it has no on-hand quantity, no
                minimum and no FIFO layers.
              </Typography>
            </>
          )}
        </Stack>
      </CardContent>
    </Card>
  );
}

function Field({
  label,
  value,
  hint,
  testId,
  mono = false,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
  testId: string;
  mono?: boolean;
}) {
  return (
    <Stack direction={{ xs: "column", sm: "row" }} spacing={1} data-testid={testId}>
      <Typography variant="body2" color="text.secondary" sx={{ minWidth: 150 }}>
        {label}
      </Typography>
      <Box sx={{ fontFamily: mono ? "monospace" : undefined }}>
        {typeof value === "string" ? <Typography variant="body2">{value}</Typography> : value}
        {hint === undefined ? null : (
          <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
            {hint}
          </Typography>
        )}
      </Box>
    </Stack>
  );
}

/** `-2.000` → `-2`, `4.000` → `+4`: the sign is the ledger's whole point, so it is explicit. */
function signedQuantity(value: string): string {
  const text = formatQuantity(value);
  return text.startsWith("-") ? text : `+${text}`;
}

/** `OPENING_STOCK` → `Opening stock`; the API's enum is not what an operator reads. */
function sourceLabel(source: string): string {
  const words = source.toLowerCase().replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** The current category, archived or not, kept beside the selector's active options. */
function withProductCategory(categories: Category[], row: Product): Category[] {
  if (row.category === null || categories.some((category) => category.id === row.category?.id)) {
    return categories;
  }
  return [...categories, { ...row.category, is_archived: true }];
}

function LoadingProduct() {
  return (
    <Paper sx={{ p: 2 }} aria-busy="true" data-testid="product-loading">
      <Stack spacing={1}>
        {[0, 1, 2, 3].map((index) => (
          <Skeleton key={index} variant="rounded" height={32} />
        ))}
      </Stack>
    </Paper>
  );
}

function MissingProduct() {
  return (
    <Stack spacing={1} data-testid="product-missing">
      <Typography variant="h5">That product no longer exists.</Typography>
      <Button component={Link} to="/inventory">
        Back to Inventory
      </Button>
    </Stack>
  );
}
