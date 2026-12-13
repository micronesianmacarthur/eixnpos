/**
 * The customer's purchase history (customers PRD §6.5; spec §4).
 *
 * The read is `GET /api/sales-manager/customers/{id}/purchases` — the sales app's read-only
 * surface, not a customers route, because it reads the sales tables and the declared edge runs
 * sales → customers only (spec §4's note). A row opens the sale's on-screen receipt, which a
 * cashier may view (PRD §6.5 cross-PRD amendment). Walk-in sales never appear here: the server
 * filters on the customer's own sales.
 */

import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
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
import { Link } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { pagePosition } from "../api/page";
import { useResourceQuery } from "../api/query";
import { Money } from "../money/Money";
import { formatShopDateTime } from "../time/time";
import { fetchPurchases } from "./api";
import { purchaseStateBadge } from "./customerRules";

export function PurchasesPanel({ customerId }: { customerId: number }) {
  const [page, setPage] = useState(1);
  const purchases = useResourceQuery(
    "customerPurchases",
    () => fetchPurchases(customerId, page),
    { id: customerId, page },
  );
  const rows = purchases.data ?? null;
  const position = pagePosition(rows?.page ?? page, rows?.page_size ?? 25, rows?.count ?? 0);

  return (
    <Paper sx={{ p: 2 }} data-testid="purchases-panel">
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={2}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" }, mb: 2 }}
      >
        <Typography variant="h6" component="h2">
          Purchase history
        </Typography>
        <Typography variant="body2" color="text.secondary" data-testid="purchases-count">
          {rows === null ? "…" : `${rows.count} ${rows.count === 1 ? "purchase" : "purchases"}`}
        </Typography>
      </Stack>

      {rows === null ? (
        purchases.isPending ? (
          <Skeleton height={120} />
        ) : (
          <ErrorPanel error={purchases.error} onRetry={() => void purchases.refetch()} />
        )
      ) : rows.results.length === 0 ? (
        <Typography variant="body2" color="text.secondary" data-testid="purchases-empty">
          No completed sales for this customer yet.
        </Typography>
      ) : (
        <>
          <Table size="small" aria-label="Purchase history" sx={{ fontVariantNumeric: "tabular-nums" }}>
            <TableHead>
              <TableRow>
                <TableCell>Date</TableCell>
                <TableCell>Sale</TableCell>
                <TableCell>Session</TableCell>
                <TableCell>Operator</TableCell>
                <TableCell align="right">Lines</TableCell>
                <TableCell>Status</TableCell>
                <TableCell>Tenders</TableCell>
                <TableCell align="right">Total</TableCell>
                <TableCell align="right">Returned</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.results.map((row) => {
                const badge = purchaseStateBadge(row.state);
                return (
                  <TableRow key={`${row.number}-${row.occurred_at}`} data-testid={`purchase-${row.number}`}>
                    <TableCell>{formatShopDateTime(row.occurred_at)}</TableCell>
                    <TableCell>
                      <Button
                        size="small"
                        component={Link}
                        to={`/receipt/${row.number}`}
                        data-testid={`purchase-receipt-${row.number}`}
                      >
                        {row.number}
                      </Button>
                    </TableCell>
                    <TableCell>{row.session.ref}</TableCell>
                    <TableCell data-testid={`purchase-operator-${row.number}`}>
                      {row.cashier}
                    </TableCell>
                    <TableCell align="right" data-testid={`purchase-lines-${row.number}`}>
                      {row.line_count}
                    </TableCell>
                    <TableCell>{badge.label}</TableCell>
                    <TableCell data-testid={`purchase-tenders-${row.number}`}>
                      <TenderLabels payments={row.payments} />
                    </TableCell>
                    <TableCell align="right">
                      <Money amount={row.total} />
                    </TableCell>
                    <TableCell align="right">
                      <Money amount={row.returned_value} />
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          <Stack
            direction="row"
            spacing={2}
            sx={{ pt: 2, justifyContent: "space-between", alignItems: "center" }}
          >
            <Typography variant="body2" color="text.secondary" data-testid="purchases-position">
              {position.rows} · {position.pages}
            </Typography>
            <Stack direction="row" spacing={1}>
              <Button
                size="small"
                disabled={page <= 1}
                onClick={() => setPage((current) => Math.max(current - 1, 1))}
                data-testid="purchases-prev"
              >
                Previous
              </Button>
              <Button
                size="small"
                disabled={rows.pages === 0 || page >= rows.pages}
                onClick={() => setPage((current) => current + 1)}
                data-testid="purchases-next"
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

/** The server's tender labels, in the order taken — a split sale prints every method (§6.5). */
function TenderLabels({ payments }: { payments: string[] }) {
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
