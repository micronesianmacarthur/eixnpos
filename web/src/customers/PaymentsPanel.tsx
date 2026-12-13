/**
 * The payments tab (customers PRD §4, §6.4): the immutable receipts and the Pay on account action.
 *
 * Both roles may record a payment (PRD §4.1); the action is offered only when the customer is
 * active, credit-enabled and owes something, and `CHEQUE` is absent for a cashier. A recorded
 * payment's receipt — its `PAY-` reference and the balance it left — is shown on screen and can be
 * reopened from any row (PRD §4.4). Payments are immutable: the tab has no edit or reversal.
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
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { pagePosition } from "../api/page";
import { invalidateResources, useResourceQuery } from "../api/query";
import { Money } from "../money/Money";
import { formatShopDateTime } from "../time/time";
import { fetchPayments, type CustomerDetail, type PaymentRow } from "./api";
import { canTakePayment } from "./customerRules";
import { PaymentDialog, PaymentReceipt } from "./PaymentDialog";

export function PaymentsPanel({
  customer,
  staff,
}: {
  customer: CustomerDetail;
  staff: boolean;
}) {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [recording, setRecording] = useState(false);
  const [receipt, setReceipt] = useState<PaymentRow | null>(null);
  const payments = useResourceQuery(
    "customerPayments",
    () => fetchPayments(customer.id, page),
    { id: customer.id, page },
  );
  const rows = payments.data ?? null;
  const position = pagePosition(rows?.page ?? page, rows?.page_size ?? 25, rows?.count ?? 0);
  const eligible = canTakePayment(customer);

  function paid(payment: PaymentRow): void {
    setRecording(false);
    setReceipt(payment);
    void invalidateResources(
      queryClient,
      "customer",
      "customers",
      "customerPayments",
      "customerActivity",
      "customerOwner",
    );
  }

  return (
    <Stack spacing={2} data-testid="payments-panel">
      {receipt === null ? null : (
        <PaymentReceipt payment={receipt} onDismiss={() => setReceipt(null)} />
      )}

      <Paper sx={{ p: 2 }}>
        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={2}
          sx={{ justifyContent: "space-between", alignItems: { sm: "center" }, mb: 2 }}
        >
          <Stack spacing={0.5}>
            <Typography variant="h6" component="h2">
              Payments
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {eligible
                ? "A payment reduces the balance and writes an immutable receipt."
                : "Pay on account is available on an active credit customer with a balance."}
            </Typography>
          </Stack>
          {eligible ? (
            <Button
              variant="contained"
              onClick={() => setRecording(true)}
              data-testid="record-payment"
            >
              Record payment
            </Button>
          ) : (
            <span />
          )}
        </Stack>

        {rows === null ? (
          payments.isPending ? (
            <Skeleton height={100} />
          ) : (
            <ErrorPanel error={payments.error} onRetry={() => void payments.refetch()} />
          )
        ) : rows.results.length === 0 ? (
          <Typography variant="body2" color="text.secondary" data-testid="payments-empty">
            No payments recorded yet.
          </Typography>
        ) : (
          <>
            <Table size="small" aria-label="Payments" sx={{ fontVariantNumeric: "tabular-nums" }}>
              <TableHead>
                <TableRow>
                  <TableCell>Receipt</TableCell>
                  <TableCell>Date</TableCell>
                  <TableCell>Method</TableCell>
                  <TableCell>Operator</TableCell>
                  <TableCell>Note</TableCell>
                  <TableCell align="right">Amount</TableCell>
                  <TableCell align="right">Balance after</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {rows.results.map((row) => (
                  <TableRow key={row.id} data-testid={`payment-row-${row.id}`}>
                    <TableCell>
                      <Button size="small" onClick={() => setReceipt(row)}>
                        {row.reference}
                      </Button>
                    </TableCell>
                    <TableCell>{formatShopDateTime(row.at)}</TableCell>
                    <TableCell>{row.method}</TableCell>
                    <TableCell>{row.operator_name}</TableCell>
                    <TableCell>{row.note ?? "—"}</TableCell>
                    <TableCell align="right">
                      <Money amount={row.amount} />
                    </TableCell>
                    <TableCell align="right">
                      <Money amount={row.balance_after} />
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
              <Typography variant="body2" color="text.secondary" data-testid="payments-position">
                {position.rows} · {position.pages}
              </Typography>
              <Stack direction="row" spacing={1}>
                <Button
                  size="small"
                  disabled={page <= 1}
                  onClick={() => setPage((current) => Math.max(current - 1, 1))}
                  data-testid="payments-prev"
                >
                  Previous
                </Button>
                <Button
                  size="small"
                  disabled={rows.pages === 0 || page >= rows.pages}
                  onClick={() => setPage((current) => current + 1)}
                  data-testid="payments-next"
                >
                  Next
                </Button>
              </Stack>
            </Stack>
          </>
        )}
      </Paper>

      <PaymentDialog
        open={recording}
        customerId={customer.id}
        customerName={customer.name}
        staff={staff}
        onClose={() => setRecording(false)}
        onPaid={paid}
      />
    </Stack>
  );
}
