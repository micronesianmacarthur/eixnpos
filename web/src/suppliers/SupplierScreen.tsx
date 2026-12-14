/**
 * `/suppliers/:id` — the supplier detail page (suppliers PRD §4.2, §5; spec §5, §7).
 *
 * The id lives in the path, so a supplier is a URL a manager can send to another manager, the
 * back button works and a refresh lands here — the reason the list's **View** is a link and the
 * old `?supplier=<id>` drawer is gone. One read, `GET /api/suppliers/{id}`, answers the identity,
 * the default-supplier products, the last ten receivings and the figures beside them; the audit
 * trail is its own read because it is paginated and manager/admin only.
 *
 * The write actions — Edit, Archive, Restore — are the dialogs the list already had, opened here
 * for this record. A cashier reads every card except the audit trail and sees no write action at
 * all (PRD "Users and permissions", §5). An id that names no supplier is a not-found state inside
 * the shell, not a blank page and not a crash (spec §8 "Detail page").
 */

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
import { useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { pagePosition } from "../api/page";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { formatShopDateTime } from "../time/time";
import {
  archiveSupplier,
  fetchSupplierAudit,
  fetchSupplierDetail,
  restoreSupplier,
  type SupplierDetail,
} from "./api";
import { canWrite, statusBadge, valueOrDash } from "./supplierRules";
import { SupplierFormDialog } from "./SupplierFormDialog";
import { SupplierReasonDialog } from "./SupplierReasonDialog";

export function SupplierScreen() {
  const { id } = useParams();
  const supplierId = Number.parseInt(id ?? "", 10);
  const validId = Number.isFinite(supplierId) && supplierId > 0;
  const [params, setParams] = useSearchParams();
  const queryClient = useQueryClient();
  const session = useSession();
  const staff = canWrite(session.status === "authenticated" ? session.user.role : undefined);

  const supplier = useResourceQuery(
    "supplier",
    () => fetchSupplierDetail(supplierId),
    { id: supplierId },
    { enabled: validId },
  );
  const record = supplier.data ?? null;

  // `?edit=1` opens the form for this record, the same shape the customer detail uses: the
  // dialog is linkable and closing it leaves the page's own state alone.
  const editing = staff && record !== null && params.get("edit") === "1";
  const [statusAction, setStatusAction] = useState<"archive" | "restore" | null>(null);
  const statusReason = useRef<string | null>(null);

  const change = useMutation({
    mutationFn: (chosen: { id: number; action: "archive" | "restore" }) =>
      chosen.action === "archive"
        ? archiveSupplier(chosen.id, statusReason.current ?? "")
        : restoreSupplier(chosen.id, statusReason.current ?? ""),
    onSuccess: () => {
      statusReason.current = null;
      setStatusAction(null);
      invalidateSupplier(queryClient);
    },
  });
  const changeError = change.error ? presentApiError(change.error) : null;

  function openEdit(): void {
    const next = new URLSearchParams(params);
    next.set("edit", "1");
    setParams(next);
  }

  function closeEdit(): void {
    const next = new URLSearchParams(params);
    next.delete("edit");
    setParams(next);
  }

  if (!validId) {
    return <MissingSupplier />;
  }
  if (supplier.isPending) {
    return (
      <Paper sx={{ p: 2 }} data-testid="supplier-loading">
        <Skeleton height={40} />
        <Skeleton height={80} />
        <Skeleton height={80} />
      </Paper>
    );
  }
  if (supplier.isError || record === null) {
    return (
      <ErrorPanel
        error={supplier.error}
        emptyState={<MissingSupplier />}
        onRetry={() => void supplier.refetch()}
      />
    );
  }

  const badge = statusBadge(record.is_active);

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", md: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { md: "center" } }}
        data-testid="supplier-header"
      >
        <Stack spacing={1}>
          <Button component={Link} to="/suppliers" size="small" data-testid="supplier-back">
            ← Suppliers
          </Button>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
            <Typography variant="h4" component="h1">
              {record.name}
            </Typography>
            <Chip
              size="small"
              label={badge.label}
              color={badge.color}
              data-testid="supplier-status"
            />
          </Stack>
        </Stack>
      </Stack>

      <IdentityCard
        detail={record}
        staff={staff}
        onEdit={() => {
          change.reset();
          openEdit();
        }}
        onChangeStatus={() => {
          change.reset();
          setStatusAction(record.is_active ? "archive" : "restore");
        }}
      />

      <ProductsCard detail={record} />

      <ReceivingsCard detail={record} />

      {staff ? <SupplierAuditCard supplierId={record.id} /> : null}

      <SupplierFormDialog
        open={editing}
        detail={record}
        onClose={closeEdit}
        onSaved={() => {
          closeEdit();
          invalidateSupplier(queryClient);
        }}
        onUseExisting={() => closeEdit()}
        onRefresh={() => void supplier.refetch()}
      />

      {statusAction !== null ? (
        <SupplierReasonDialog
          open
          action={statusAction}
          detail={record}
          pending={change.isPending}
          error={changeError}
          onConfirm={(reason) => {
            statusReason.current = reason;
            change.mutate({ id: record.id, action: statusAction });
          }}
          onClose={() => {
            change.reset();
            setStatusAction(null);
          }}
        />
      ) : null}
    </Stack>
  );
}

/** Card 1 — identity and this record's write actions (PRD §4.2 card 1). */
function IdentityCard({
  detail,
  staff,
  onEdit,
  onChangeStatus,
}: {
  detail: SupplierDetail;
  staff: boolean;
  onEdit: () => void;
  onChangeStatus: () => void;
}) {
  return (
    <Card data-testid="supplier-identity-card">
      <CardContent>
        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={1}
          sx={{ justifyContent: "space-between", alignItems: { sm: "flex-start" }, mb: 2 }}
        >
          <Typography variant="h6" component="h2">
            Identity
          </Typography>
          {staff ? (
            <Stack direction="row" spacing={1}>
              <Button variant="contained" onClick={onEdit} data-testid="supplier-edit">
                Edit
              </Button>
              <Button
                color={detail.is_active ? "error" : "primary"}
                onClick={onChangeStatus}
                data-testid="supplier-change-status"
              >
                {detail.is_active ? "Archive" : "Restore"}
              </Button>
            </Stack>
          ) : null}
        </Stack>

        <Stack spacing={0.5} sx={{ maxWidth: 640 }}>
          {detail.contact_person === null ? null : (
            <Typography variant="body2">
              <strong>Contact person:</strong> {detail.contact_person}
            </Typography>
          )}
          {detail.phone === null ? null : (
            <Typography variant="body2">
              <strong>Phone:</strong> {detail.phone}
            </Typography>
          )}
          {detail.email === null ? null : (
            <Typography variant="body2">
              <strong>Email:</strong> {detail.email}
            </Typography>
          )}
          {detail.address === null ? null : (
            <Typography variant="body2" sx={{ whiteSpace: "pre-line" }}>
              <strong>Address:</strong> {detail.address}
            </Typography>
          )}
          {detail.notes === null ? null : (
            <Typography variant="body2" sx={{ whiteSpace: "pre-line" }}>
              <strong>Notes:</strong> {detail.notes}
            </Typography>
          )}
          <Typography variant="body2" color="text.secondary">
            Created {formatShopDateTime(detail.created_at)} · Updated{" "}
            {formatShopDateTime(detail.updated_at)}
          </Typography>
        </Stack>
      </CardContent>
    </Card>
  );
}

/** Card 2 — the active products whose default supplier this is (PRD §4.2 card 2, ADR 0004). */
function ProductsCard({ detail }: { detail: SupplierDetail }) {
  const count = detail.active_product_count;
  const summary =
    count === 1
      ? "1 active product lists this supplier as its default."
      : `${count} active products list this supplier as their default.`;

  return (
    <Card data-testid="supplier-products-card">
      <CardContent>
        <Typography variant="h6" component="h2" sx={{ mb: 0.5 }}>
          Products
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          {summary}
        </Typography>

        {detail.products.length === 0 ? (
          <Typography variant="body2" color="text.secondary" data-testid="supplier-products-empty">
            No active products default to this supplier.
          </Typography>
        ) : (
          <Paper variant="outlined">
            <Table size="small" aria-label="Products supplied">
              <TableHead>
                <TableRow>
                  <TableCell>Name</TableCell>
                  <TableCell>SKU</TableCell>
                  <TableCell align="right">On hand</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {detail.products.map((product) => (
                  <TableRow key={product.id} data-testid={`supplier-product-${product.id}`}>
                    <TableCell>
                      <Link to={`/inventory/product/${product.id}`}>{product.name}</Link>
                    </TableCell>
                    <TableCell>{product.sku}</TableCell>
                    <TableCell align="right">{formatQuantity(product.on_hand_qty)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Paper>
        )}
      </CardContent>
    </Card>
  );
}

/** Card 3 — the last ten receiving records, newest first (PRD §4.2 card 3, spec §5). */
function ReceivingsCard({ detail }: { detail: SupplierDetail }) {
  return (
    <Card data-testid="supplier-receivings-card">
      <CardContent>
        <Typography variant="h6" component="h2" sx={{ mb: 2 }}>
          Recent receiving records
        </Typography>

        {detail.recent_receivings.length === 0 ? (
          <Typography variant="body2" color="text.secondary" data-testid="supplier-receivings-empty">
            No receiving records yet.
          </Typography>
        ) : (
          <Paper variant="outlined">
            <Table size="small" aria-label="Recent receiving records">
              <TableHead>
                <TableRow>
                  <TableCell>Date</TableCell>
                  <TableCell>Reference</TableCell>
                  <TableCell>Operator</TableCell>
                  <TableCell align="right">Lines</TableCell>
                  <TableCell align="right">Total</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {detail.recent_receivings.map((row) => (
                  <TableRow key={row.id} data-testid={`supplier-receiving-${row.id}`}>
                    <TableCell>{formatShopDateTime(row.at)}</TableCell>
                    <TableCell>{valueOrDash(row.supplier_ref)}</TableCell>
                    <TableCell>{row.operator_name}</TableCell>
                    <TableCell align="right">{row.line_count}</TableCell>
                    <TableCell align="right">
                      <Money amount={row.total_cost} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Paper>
        )}
      </CardContent>
    </Card>
  );
}

/** Card 4 — the append-only trail, manager/admin only (PRD §4.2 card 4, §5); one page at a time. */
function SupplierAuditCard({ supplierId }: { supplierId: number }) {
  const [page, setPage] = useState(1);
  const audit = useResourceQuery(
    "supplierAudit",
    () => fetchSupplierAudit(supplierId, page),
    { id: supplierId, page },
  );
  const rows = audit.data ?? null;
  const position = pagePosition(rows?.page ?? page, rows?.page_size ?? 25, rows?.count ?? 0);

  return (
    <Card data-testid="supplier-audit-card">
      <CardContent>
        <Typography variant="h6" component="h2" sx={{ mb: 1 }}>
          Audit trail
        </Typography>
        {rows === null ? (
          audit.isPending ? (
            <Skeleton height={80} data-testid="supplier-audit-loading" />
          ) : (
            <ErrorPanel error={audit.error} onRetry={() => void audit.refetch()} />
          )
        ) : rows.results.length === 0 ? (
          <Typography variant="body2" color="text.secondary" data-testid="supplier-audit-empty">
            No changes recorded yet.
          </Typography>
        ) : (
          <Paper variant="outlined" data-testid="supplier-audit">
            <Table size="small" aria-label="Supplier audit trail">
              <TableHead>
                <TableRow>
                  <TableCell>When</TableCell>
                  <TableCell>Actor</TableCell>
                  <TableCell>Action</TableCell>
                  <TableCell>Field</TableCell>
                  <TableCell>Old</TableCell>
                  <TableCell>New</TableCell>
                  <TableCell>Reason</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {rows.results.map((entry) => (
                  <TableRow key={entry.id} data-testid={`supplier-audit-${entry.id}`}>
                    <TableCell>{formatShopDateTime(entry.at)}</TableCell>
                    <TableCell>{entry.actor.display_name}</TableCell>
                    <TableCell>{entry.action}</TableCell>
                    <TableCell>{valueOrDash(entry.field)}</TableCell>
                    <TableCell>{valueOrDash(entry.old_value)}</TableCell>
                    <TableCell>{valueOrDash(entry.new_value)}</TableCell>
                    <TableCell>{valueOrDash(entry.reason)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <Divider />
            <Stack
              direction="row"
              spacing={2}
              sx={{ p: 1, justifyContent: "space-between", alignItems: "center" }}
            >
              <Typography variant="body2" color="text.secondary" data-testid="supplier-audit-position">
                {position.rows} · {position.pages}
              </Typography>
              <Stack direction="row" spacing={1}>
                <Button
                  size="small"
                  disabled={page <= 1}
                  onClick={() => setPage((current) => Math.max(current - 1, 1))}
                  data-testid="supplier-audit-prev"
                >
                  Previous
                </Button>
                <Button
                  size="small"
                  disabled={rows.pages === 0 || page >= rows.pages}
                  onClick={() => setPage((current) => current + 1)}
                  data-testid="supplier-audit-next"
                >
                  Next
                </Button>
              </Stack>
            </Stack>
          </Paper>
        )}
      </CardContent>
    </Card>
  );
}

/** An unknown id: the page says so inside the shell and offers the way back (spec §8). */
function MissingSupplier() {
  return (
    <Paper sx={{ p: 3 }} data-testid="supplier-missing">
      <Typography variant="h6">Supplier not found</Typography>
      <Typography variant="body2" color="text.secondary">
        The address names a supplier that does not exist. <Link to="/suppliers">Back to suppliers</Link>
      </Typography>
    </Paper>
  );
}

/** Everything a supplier write moves: the record, the list and its audit trail. */
function invalidateSupplier(queryClient: ReturnType<typeof useQueryClient>): void {
  void invalidateResources(queryClient, "supplier", "suppliers", "supplierAudit");
}
