/**
 * The account-activity ledger (customers PRD §6.4): On Account charges, pay-on-account payments,
 * owner settlements and credit reversals, newest first, each with the balance the server stored
 * when it wrote the row. `?order=asc` is the reconciliation reading. Cashiers see it view-only.
 *
 * The running balance is `running_balance` from the API; this panel never integrates the page — a
 * client-side sum would disagree with the ledger the moment a page is anything but the first.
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
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { pagePosition } from "../api/page";
import { useResourceQuery } from "../api/query";
import { Money } from "../money/Money";
import { formatShopDateTime } from "../time/time";
import { fetchActivity } from "./api";
import { activityKindLabel, activitySign } from "./customerRules";

export function ActivityPanel({ customerId }: { customerId: number }) {
  const [page, setPage] = useState(1);
  const [order, setOrder] = useState<"desc" | "asc">("desc");
  const ledger = useResourceQuery(
    "customerActivity",
    () => fetchActivity(customerId, page, order),
    { id: customerId, page, order },
  );
  const rows = ledger.data ?? null;
  const position = pagePosition(rows?.page ?? page, rows?.page_size ?? 25, rows?.count ?? 0);

  return (
    <Paper sx={{ p: 2 }} data-testid="activity-panel">
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={2}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" }, mb: 2 }}
      >
        <Typography variant="h6" component="h2">
          Account activity
        </Typography>
        <TextField
          select
          size="small"
          label="Order"
          value={order}
          onChange={(event) => {
            setOrder(event.target.value === "asc" ? "asc" : "desc");
            setPage(1);
          }}
          sx={{ minWidth: 170 }}
          data-testid="activity-order"
        >
          <MenuItem value="desc">Newest first</MenuItem>
          <MenuItem value="asc">Oldest first</MenuItem>
        </TextField>
      </Stack>

      {rows === null ? (
        ledger.isPending ? (
          <Skeleton height={120} />
        ) : (
          <ErrorPanel error={ledger.error} onRetry={() => void ledger.refetch()} />
        )
      ) : rows.results.length === 0 ? (
        <Typography variant="body2" color="text.secondary" data-testid="activity-empty">
          No account activity yet.
        </Typography>
      ) : (
        <>
          <Table size="small" aria-label="Account activity" sx={{ fontVariantNumeric: "tabular-nums" }}>
            <TableHead>
              <TableRow>
                <TableCell>Date</TableCell>
                <TableCell>Kind</TableCell>
                <TableCell>Reference</TableCell>
                <TableCell align="right">Amount</TableCell>
                <TableCell align="right">Balance after</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.results.map((row) => (
                <TableRow key={row.id} data-testid={`activity-row-${row.id}`}>
                  <TableCell>{formatShopDateTime(row.at)}</TableCell>
                  <TableCell>{activityKindLabel(row.kind)}</TableCell>
                  <TableCell>{row.reference ?? "—"}</TableCell>
                  <TableCell align="right" data-testid={`activity-amount-${row.id}`}>
                    {activitySign(row.direction) === "−" ? "−" : "+"}
                    <Money amount={row.amount} />
                  </TableCell>
                  <TableCell align="right" data-testid={`activity-balance-${row.id}`}>
                    <Money amount={row.running_balance} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Stack
            direction="row"
            spacing={2}
            sx={{ pt: 2, justifyContent: "space-between", alignItems: "center" }}
          >
            <Typography variant="body2" color="text.secondary" data-testid="activity-position">
              {position.rows} · {position.pages}
            </Typography>
            <Stack direction="row" spacing={1}>
              <Button
                size="small"
                disabled={page <= 1}
                onClick={() => setPage((current) => Math.max(current - 1, 1))}
                data-testid="activity-prev"
              >
                Previous
              </Button>
              <Button
                size="small"
                disabled={rows.pages === 0 || page >= rows.pages}
                onClick={() => setPage((current) => current + 1)}
                data-testid="activity-next"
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
