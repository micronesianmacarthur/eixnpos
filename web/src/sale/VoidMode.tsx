/**
 * Void mode — `/sale?mode=void&sale=<number>` (PRD §9; sales-manager §7 hand-off).
 *
 * The sale loads **read-only**, with what voiding it will do: the tender lines that come back, the
 * stock that returns to the shelves, and the credit that is released. The operator supplies the
 * reason the reversal record requires and posts the whole sale — a partial void does not exist
 * (PRD §9.2). The hand-off is re-validated on load with `?action=VOID`, so a session posted between
 * the Sales manager list and this screen answers with the till's own sentence instead of letting a
 * void be attempted that the server will refuse (sales-manager §5.5).
 *
 * Nothing here is computed as an authority. `refund_total` is the sale's own total, the tender
 * figures are the ones the sale took, and the server writes the reversal in one transaction
 * (PRD §9.4). Success leaves the mode for the receipt, which renders the `VOIDED` marker.
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Divider from "@mui/material/Divider";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources, useResourceQuery } from "../api/query";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { formatShopDateTime } from "../time/time";
import { fetchHandoff, fetchReceipt, voidSale } from "./api";
import { ConfirmDialog } from "./ConfirmDialog";

export function VoidMode({ saleNumber }: { saleNumber: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  // The hand-off is the eligibility read (it answers the till's own 409/403 when the sale can no
  // longer be voided), and the receipt is the sale as the till already renders it.
  const handoff = useResourceQuery(
    "handoff",
    () => fetchHandoff(saleNumber, "VOID"),
    { number: saleNumber, action: "VOID" },
  );
  const sale = useResourceQuery("receipt", () => fetchReceipt(saleNumber), { number: saleNumber });

  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);
  const [leaveOpen, setLeaveOpen] = useState(false);
  const intent = useIntentKey("sales.void");

  const posting = useMutation({
    mutationFn: (input: { reason: string; key: string }) =>
      voidSale(saleNumber, input.reason, input.key),
    onSuccess: () => {
      intent.end();
      void invalidateResources(queryClient, "stock", "dashboard", "receipt", "tradingSession");
      // The receipt renders the VOIDED marker beside the document that was reversed (PRD §9.4).
      void navigate(`/receipt/${saleNumber}`);
    },
  });

  function post() {
    if (posting.isPending) {
      return;
    }
    if (reason.trim() === "") {
      setReasonError("A reason is required.");
      return;
    }
    setReasonError(null);
    posting.mutate({ reason: reason.trim(), key: intent.key() });
  }

  // PRD §11: void mode reuses the map — Ctrl+Enter posts the reversal, Esc abandons it after a
  // confirmation. The confirmation is repeated here rather than in a dialog's own handler so the
  // keyboard works with the pointer nowhere near the button.
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Enter" && event.ctrlKey) {
        event.preventDefault();
        post();
        return;
      }
      if (event.key === "Escape" && !leaveOpen) {
        event.preventDefault();
        setLeaveOpen(true);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  const presented = posting.error ? presentApiError(posting.error) : null;
  const reasonFieldMessage =
    presented?.surface === "fields" ? presented.fields.reason : undefined;
  const refundTotal = sale.data?.total ?? "0.00";
  const credit = (sale.data?.tenders ?? []).filter((tender) => tender.method === "ON_ACCOUNT");

  return (
    <Stack spacing={2}>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ alignItems: "baseline" }}>
        <Box sx={{ flexGrow: 1 }}>
          <Typography variant="h4" component="h1">
            Void sale {saleNumber}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            The whole sale is reversed: money goes back, stock returns to the shelves and any credit
            is released. Voiding is final — there is no un-void.
          </Typography>
        </Box>
        <Button onClick={() => setLeaveOpen(true)}>Leave void mode (Esc)</Button>
      </Stack>

      <ErrorPanel
        error={handoff.error}
        onRefresh={() => void handoff.refetch()}
        emptyState={
          <Alert severity="warning">
            Sale {saleNumber} cannot be voided from here.
          </Alert>
        }
      />
      {handoff.data?.reason ? (
        <Alert severity="warning">{handoff.data.reason}</Alert>
      ) : null}

      {sale.isPending ? (
        <Typography variant="body2" color="text.secondary" aria-busy="true">
          Loading the sale…
        </Typography>
      ) : sale.error ? (
        <ErrorPanel
          error={sale.error}
          onRetry={() => void sale.refetch()}
          emptyState={
            <Typography variant="body2" color="text.secondary">
              No sale carries that number.
            </Typography>
          }
        />
      ) : sale.data ? (
        <>
          <Paper sx={{ p: 2 }} data-testid="void-preview">
            <Stack spacing={1.5}>
              <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
                <Typography variant="body2" data-testid="void-sale-number">
                  <strong>{sale.data.number}</strong>
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  {formatShopDateTime(sale.data.at)}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  Session {sale.data.session_ref}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  {sale.data.cashier}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  {sale.data.customer ?? "Walk-in"}
                </Typography>
              </Stack>

              <Divider />

              <Typography variant="subtitle2" component="h2">
                Stock returned to the shelves
              </Typography>
              <Table size="small" aria-label="Stock to be returned">
                <TableHead>
                  <TableRow>
                    <TableCell>Item</TableCell>
                    <TableCell align="right">Qty</TableCell>
                    <TableCell align="right">Line total</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {sale.data.lines.map((line) => (
                    <TableRow key={`${line.sku}-${line.name}`} data-testid={`void-line-${line.sku}`}>
                      <TableCell>
                        <Typography variant="body2">{line.name}</Typography>
                        <Typography variant="caption" color="text.secondary">
                          {line.sku}
                        </Typography>
                      </TableCell>
                      <TableCell align="right">{formatQuantity(line.qty)}</TableCell>
                      <TableCell align="right">
                        <Money amount={line.line_total} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <Typography variant="caption" color="text.secondary">
                Stocked lines are restored at the cost captured on this sale, not at today&apos;s
                cost; non-stock lines move no stock.
              </Typography>

              <Divider />

              <Typography variant="subtitle2" component="h2">
                Tenders that will be reversed
              </Typography>
              <Stack spacing={0.5} data-testid="void-tenders">
                {sale.data.tenders.map((tender) => (
                  <Stack
                    key={`${tender.method}-${tender.amount}`}
                    direction="row"
                    spacing={2}
                    sx={{ justifyContent: "space-between" }}
                  >
                    <Typography variant="body2">{tender.label}</Typography>
                    <Typography variant="body2">
                      <Money amount={tender.amount} />
                      {tender.change_due === null ? null : (
                        <>
                          {" — change "}
                          <Money amount={tender.change_due} />
                        </>
                      )}
                    </Typography>
                  </Stack>
                ))}
                <Typography variant="caption" color="text.secondary">
                  Each line is reversed net of the change handed back at the counter.
                </Typography>
              </Stack>

              <Stack direction="row" spacing={2} sx={{ justifyContent: "space-between" }}>
                <Typography variant="subtitle1">Money leaving the till</Typography>
                <Typography variant="h5" component="p" data-testid="void-refund-total">
                  <Money amount={refundTotal} />
                </Typography>
              </Stack>

              {credit.length === 0 ? (
                <Typography variant="caption" color="text.secondary">
                  No credit to release — no part of this sale was on account.
                </Typography>
              ) : (
                <Alert severity="info" data-testid="void-credit">
                  Credit released:{" "}
                  {credit.map((tender) => (
                    <Money key={tender.amount} amount={tender.amount} />
                  ))}{" "}
                  back to {sale.data.customer ?? "the customer"}&apos;s account.
                </Alert>
              )}
            </Stack>
          </Paper>

          <Card>
            <CardContent>
              <Stack spacing={2}>
                <Typography variant="subtitle1" component="h2">
                  Why is this sale being voided?
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  The reason is recorded on the reversal and cannot be changed afterwards.
                </Typography>
                {posting.error ? (
                  <ErrorPanel
                    error={posting.error}
                    onRetry={post}
                    onRefresh={() => {
                      void handoff.refetch();
                      void sale.refetch();
                    }}
                  />
                ) : null}
                <UppercaseTextField
                  name="reason"
                  label="Reason"
                  value={reason}
                  onValueChange={(value) => {
                    setReason(value);
                    setReasonError(null);
                    if (posting.isError) {
                      posting.reset();
                    }
                  }}
                  multiline
                  minRows={2}
                  error={reasonError !== null || reasonFieldMessage !== undefined}
                  helperText={reasonError ?? reasonFieldMessage ?? "Required."}
                  fullWidth
                />
                <Stack direction="row" spacing={2} sx={{ justifyContent: "flex-end" }}>
                  <Button onClick={() => setLeaveOpen(true)}>Back</Button>
                  <Button
                    color="error"
                    variant="contained"
                    onClick={post}
                    disabled={posting.isPending}
                  >
                    Void this sale (Ctrl+Enter)
                  </Button>
                </Stack>
              </Stack>
            </CardContent>
          </Card>
        </>
      ) : null}

      <ConfirmDialog
        open={leaveOpen}
        title="Leave void mode?"
        message="Nothing has been voided and nothing has changed. The sale stays as it is."
        confirmLabel="Leave"
        onClose={() => setLeaveOpen(false)}
        onConfirm={() => {
          setLeaveOpen(false);
          // Back to the sale's detail in Sales manager, where the hand-off came from.
          void navigate(`/sales-manager?sale=${encodeURIComponent(saleNumber)}`);
        }}
      />
    </Stack>
  );
}
