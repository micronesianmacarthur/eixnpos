/**
 * The customer audit trail (customers PRD §6.6, §9): manager/admin only, one row per changed
 * field, newest first, append-only. Cashiers never see this panel — the tab itself is absent, and
 * the route is refused to them server-side.
 */

import Button from "@mui/material/Button";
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
import { pagePosition } from "../api/page";
import { useResourceQuery } from "../api/query";
import { formatShopDateTime } from "../time/time";
import { fetchCustomerAudit } from "./api";
import { auditActionLabel, auditFieldLabel } from "./customerRules";

export function AuditPanel({ customerId }: { customerId: number }) {
  const [page, setPage] = useState(1);
  const audit = useResourceQuery(
    "customerAudit",
    () => fetchCustomerAudit(customerId, page),
    { id: customerId, page },
  );
  const rows = audit.data ?? null;
  const position = pagePosition(rows?.page ?? page, rows?.page_size ?? 25, rows?.count ?? 0);

  return (
    <Paper sx={{ p: 2 }} data-testid="customer-audit-panel">
      <Typography variant="h6" component="h2" sx={{ mb: 2 }}>
        Audit trail
      </Typography>
      {rows === null ? (
        audit.isPending ? (
          <Skeleton height={120} />
        ) : (
          <ErrorPanel error={audit.error} onRetry={() => void audit.refetch()} />
        )
      ) : rows.results.length === 0 ? (
        <Typography variant="body2" color="text.secondary" data-testid="customer-audit-empty">
          No changes recorded yet.
        </Typography>
      ) : (
        <>
          <Table size="small" aria-label="Customer audit trail">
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
                <TableRow key={entry.id} data-testid={`customer-audit-${entry.id}`}>
                  <TableCell>{formatShopDateTime(entry.at)}</TableCell>
                  <TableCell>{entry.actor_name}</TableCell>
                  <TableCell>{auditActionLabel(entry.action)}</TableCell>
                  <TableCell>{auditFieldLabel(entry.field)}</TableCell>
                  <TableCell>{entry.old_value ?? "—"}</TableCell>
                  <TableCell>{entry.new_value ?? "—"}</TableCell>
                  <TableCell>{entry.reason ?? "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Stack
            direction="row"
            spacing={2}
            sx={{ pt: 2, justifyContent: "space-between", alignItems: "center" }}
          >
            <Typography variant="body2" color="text.secondary" data-testid="customer-audit-position">
              {position.rows} · {position.pages}
            </Typography>
            <Stack direction="row" spacing={1}>
              <Button
                size="small"
                disabled={page <= 1}
                onClick={() => setPage((current) => Math.max(current - 1, 1))}
                data-testid="customer-audit-prev"
              >
                Previous
              </Button>
              <Button
                size="small"
                disabled={rows.pages === 0 || page >= rows.pages}
                onClick={() => setPage((current) => current + 1)}
                data-testid="customer-audit-next"
              >
                Next
              </Button>
            </Stack>
          </Stack>
        </>
      )}
    </Paper>
  );
}
