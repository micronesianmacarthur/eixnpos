/**
 * Pay on account — the dialog and the display-only receipt (customers PRD §4, §6.4, §10).
 *
 * Both roles may take a payment down (PRD §4.1) and `CHEQUE` stays manager/admin-only, which is
 * why the method list is built from the caller's role (PRD §4.2). The amount is validated as a
 * money **string** and its ceiling is the server's: an overpayment comes back as the API's `422`
 * and binds to the amount input, never as a figure this screen decided (§4, frontend.md §5).
 *
 * The answer is the immutable payment record; the receipt below renders its `PAY-` reference and
 * the balance it left, because those are the two numbers a customer is told (PRD §4.4).
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Divider from "@mui/material/Divider";
import MenuItem from "@mui/material/MenuItem";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation } from "@tanstack/react-query";
import Big from "big.js";
import { useEffect, useRef, useState } from "react";

import { ErrorSurface } from "../api/ErrorPanel";
import { inputErrorProps, presentApiError } from "../api/errors";
import { newIntentKey } from "../api/idempotency";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { Money } from "../money/Money";
import { formatShopDateTime } from "../time/time";
import { recordPayment, type PaymentRow } from "./api";
import { paymentMethods } from "./customerRules";

export function PaymentDialog({
  open,
  customerId,
  customerName,
  staff,
  onClose,
  onPaid,
}: {
  open: boolean;
  customerId: number;
  customerName: string;
  /** Manager/admin get `CHEQUE`; a cashier does not (PRD §4.2). */
  staff: boolean;
  onClose: () => void;
  onPaid: (payment: PaymentRow) => void;
}) {
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState("CASH");
  const [note, setNote] = useState("");
  const [localError, setLocalError] = useState<string | undefined>(undefined);
  const key = useRef<string | null>(null);
  const methods = paymentMethods(staff);

  const pay = useMutation({
    mutationFn: () =>
      recordPayment(customerId, amount.trim(), method, note, key.current ?? newIntentKey()),
    onSuccess: (payment) => {
      key.current = null;
      onPaid(payment);
    },
  });

  useEffect(() => {
    if (open) {
      setAmount("");
      setMethod("CASH");
      setNote("");
      setLocalError(undefined);
      key.current = newIntentKey();
      pay.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, customerId]);

  const presented = pay.error ? presentApiError(pay.error) : null;
  const fields = presented?.surface === "fields" ? presented.fields : {};
  const general = presented !== null && presented.surface !== "login" ? presented : null;
  const bound = { ...(presented ?? NO_FAILURE), fields: { ...fields } };

  function submit(): void {
    const text = amount.trim();
    if (text === "") {
      setLocalError("Enter the amount received.");
      return;
    }
    if (!/^\d{1,10}(?:\.\d{1,2})?$/.test(text) || new Big(text).lte(0)) {
      setLocalError("Enter an amount greater than zero.");
      return;
    }
    setLocalError(undefined);
    pay.mutate();
  }

  function close(): void {
    if (pay.isPending) {
      return;
    }
    onClose();
  }

  return (
    <Dialog open={open} onClose={close} fullWidth maxWidth="sm" aria-labelledby="payment-title">
      <DialogTitle id="payment-title">Pay on account — {customerName}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2" color="text.secondary">
            A payment reduces the credit balance and writes an immutable payment receipt. It is not
            a sale and does not change stock.
          </Typography>
          <TextField
            label="Amount"
            required
            inputMode="decimal"
            value={amount}
            onChange={(event) => {
              setAmount(event.target.value);
              setLocalError(undefined);
            }}
            {...inputErrorProps(bound, "amount")}
            error={Boolean(localError ?? fields.amount)}
            helperText={localError ?? fields.amount}
            autoFocus
            data-testid="payment-amount"
          />
          <TextField
            select
            label="Method"
            value={method}
            onChange={(event) => setMethod(event.target.value)}
            {...inputErrorProps(bound, "method")}
            data-testid="payment-method"
          >
            {methods.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          <UppercaseTextField
            name="note"
            label="Note"
            multiline
            minRows={2}
            value={note}
            onValueChange={setNote}
            {...inputErrorProps(bound, "note")}
            fullWidth
            data-testid="payment-note"
          />
          {general !== null ? <ErrorSurface presented={general} /> : null}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={pay.isPending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={submit}
          disabled={pay.isPending}
          data-testid="payment-confirm"
        >
          {pay.isPending ? "Recording…" : "Record payment"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** The display-only payment receipt (PRD §4.4) — never a sale receipt. */
export function PaymentReceipt({
  payment,
  onDismiss,
}: {
  payment: PaymentRow;
  onDismiss: () => void;
}) {
  return (
    <Paper sx={{ p: 2 }} data-testid="payment-receipt">
      <Stack spacing={1}>
        <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center" }}>
          <Typography variant="subtitle1">PAYMENT RECEIPT</Typography>
          <Typography variant="h6" data-testid="payment-receipt-reference">
            {payment.reference}
          </Typography>
        </Stack>
        <Divider />
        <Typography variant="body2">{formatShopDateTime(payment.at)}</Typography>
        <Typography variant="body2">{payment.customer_name}</Typography>
        <Typography variant="body2">
          Amount: <Money amount={payment.amount} /> · {payment.method}
        </Typography>
        <Typography variant="body2">Recorded by {payment.operator_name}</Typography>
        {payment.note === null ? null : <Typography variant="body2">Note: {payment.note}</Typography>}
        <Typography variant="body2" data-testid="payment-receipt-balance">
          Balance after payment: <Money amount={payment.balance_after} />
        </Typography>
        <Alert severity="info">
          This is a payment receipt, not a sale receipt. It cannot be reversed in this version.
        </Alert>
        <Button size="small" onClick={onDismiss} data-testid="payment-receipt-dismiss">
          Done
        </Button>
      </Stack>
    </Paper>
  );
}

const NO_FAILURE = {
  kind: "validation" as const,
  surface: "fields" as const,
  status: 400,
  code: "none",
  message: "",
  fields: {},
  retryable: false,
  refreshable: false,
};
