/**
 * One supplier's detail panel (suppliers PRD §4.2, §5; spec §5).
 *
 * The list keeps the selection in the URL (`?supplier=<id>`), so this panel is reachable, linkable
 * and back-button-safe without a second route. It renders the record itself plus the three
 * inventory figures the API relays — the active product count, the last receiving date and the
 * last ten deliveries — and never derives one of them (frontend.md §5; the products *list* is not
 * on this payload, so the card shows the count only).
 *
 * The audit trail is manager/admin only (PRD §5): a cashier's panel has no audit affordance at
 * all, not a disabled one.
 */

import Alert from "@mui/material/Alert";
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
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import { pagePosition } from "../api/page";
import { Money } from "../money/Money";
import { formatShopDateTime } from "../time/time";
import { fetchSupplierAudit, type SupplierDetail } from "./api";
import { activeProductsLabel, lastReceivingLabel, statusBadge, valueOrDash } from "./supplierRules";

export function SupplierDetailPanel({
  detail,
  staff,
  onEdit,
  onChangeStatus,
  onClose,
}: {
  detail: SupplierDetail;
  /** Manager/admin: the write actions and the audit trail (PRD "Users and permissions"). */
  staff: boolean;
  onEdit: () => void;
  onChangeStatus: () => void;
  onClose: () => void;
}) {
  const badge = statusBadge(detail.is_active);

  return (
    <Card data-testid="supplier-panel">
      <CardContent>
        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={1}
          sx={{ justifyContent: "space-between", alignItems: { sm: "flex-start" }, mb: 2 }}
        >
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
            <Typography variant="h6" component="h2">
              {detail.name}
            </Typography>
            <Chip size="small" label={badge.label} color={badge.color} data-testid="supplier-status" />
          </Stack>
          <Stack direction="row" spacing={1}>
            {staff ? (
              <>
                <Button size="small" variant="contained" onClick={onEdit} data-testid="supplier-edit">
                  Edit
                </Button>
                <Button
                  size="small"
                  color={detail.is_active ? "error" : "primary"}
                  onClick={onChangeStatus}
                  data-testid="supplier-change-status"
                >
                  {detail.is_active ? "Archive" : "Restore"}
                </Button>
              </>
            ) : null}
            <Button size="small" onClick={onClose} data-testid="supplier-close">
              Close
            </Button>
          </Stack>
        </Stack>

        <Stack direction={{ xs: "column", md: "row" }} spacing={3}>
          <Stack spacing={0.5} sx={{ minWidth: 260 }}>
            {detail.contact_person === null ? null : (
              <Typography variant="body2">
                <strong>Contact:</strong> {detail.contact_person}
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

          <Stack spacing={1} sx={{ flexGrow: 1 }}>
            <Typography variant="subtitle2" color="text.secondary">
              Inventory
            </Typography>
            <Stack direction="row" spacing={4}>
              <Box>
                <Typography
                  variant="caption"
                  color="text.secondary"
                  sx={{ display: "block" }}
                >
                  Active products
                </Typography>
                <Typography variant="h6" data-testid="supplier-figure-products">
                  {activeProductsLabel(detail.active_product_count)}
                </Typography>
              </Box>
              <Box>
                <Typography
                  variant="caption"
                  color="text.secondary"
                  sx={{ display: "block" }}
                >
                  Last receiving
                </Typography>
                <Typography variant="h6" data-testid="supplier-figure-last-receiving">
                  {lastReceivingLabel(detail.last_receiving_at, formatShopDateTime)}
                </Typography>
              </Box>
            </Stack>
            <Divider />
            <Typography variant="subtitle2">Recent receiving records</Typography>
            {detail.recent_receivings.length === 0 ? (
              <Typography variant="body2" color="text.secondary" data-testid="supplier-receivings-empty">
                No receiving records yet.
              </Typography>
            ) : (
              <Paper variant="outlined" data-testid="supplier-receivings">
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
          </Stack>
        </Stack>
      </CardContent>
      {staff ? <SupplierAuditTrail supplierId={detail.id} /> : null}
    </Card>
  );
}

/** The append-only trail, manager/admin only (PRD §5); one page at a time. */
function SupplierAuditTrail({ supplierId }: { supplierId: number }) {
  const [page, setPage] = useState(1);
  const audit = useResourceQuery(
    "supplierAudit",
    () => fetchSupplierAudit(supplierId, page),
    { id: supplierId, page },
  );
  const rows = audit.data ?? null;
  const position = pagePosition(rows?.page ?? page, rows?.page_size ?? 25, rows?.count ?? 0);

  return (
    <Box sx={{ px: 2, pb: 2 }} data-testid="supplier-audit">
      <Divider sx={{ mb: 2 }} />
      <Typography variant="subtitle2" sx={{ mb: 1 }}>
        Audit trail
      </Typography>
      {rows === null ? (
        audit.isPending ? (
          <Skeleton height={80} />
        ) : (
          <ErrorPanel error={audit.error} onRetry={() => void audit.refetch()} />
        )
      ) : rows.results.length === 0 ? (
        <Alert severity="info">No changes recorded yet.</Alert>
      ) : (
        <Paper variant="outlined">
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
    </Box>
  );
}
