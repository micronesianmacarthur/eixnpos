/**
 * Apply an owner contribution to the owner charge balance (customers PRD §3.5, §3.6, §10;
 * inventory spec §7).
 *
 * Manager/admin only: a cashier reads the owner panel but sees no Apply affordance, and the
 * server refuses the same caller (`require_role`). The operator picks one contribution (the
 * panel's row supplies it), types an amount, and the panel shows both ceilings it is bounded by —
 * the contribution's remaining and the owner charge balance. Neither number is computed here: the
 * server's `422` sentence (`settlement_exceeds_owner_balance`) binds to the input when the amount
 * is over, and no cash-out exists in v1.
 */

import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation } from "@tanstack/react-query";
import Big from "big.js";
import { useEffect, useRef, useState } from "react";

import { ErrorSurface } from "../api/ErrorPanel";
import { inputErrorProps, presentApiError } from "../api/errors";
import { newIntentKey } from "../api/idempotency";
import { Money } from "../money/Money";
import { settleContribution, type OwnerContribution } from "./api";

export function SettlementDialog({
  open,
  contribution,
  ownerBalance,
  onClose,
  onApplied,
}: {
  open: boolean;
  contribution: OwnerContribution;
  /** The owner charge balance the server reported, shown as the second ceiling (§3.6). */
  ownerBalance: string;
  onClose: () => void;
  onApplied: () => void;
}) {
  const [amount, setAmount] = useState("");
  const [localError, setLocalError] = useState<string | undefined>(undefined);
  const key = useRef<string | null>(null);

  const apply = useMutation({
    mutationFn: () =>
      settleContribution(contribution.id, amount.trim(), key.current ?? newIntentKey()),
    onSuccess: () => {
      key.current = null;
      onApplied();
    },
  });

  useEffect(() => {
    if (open) {
      setAmount("");
      setLocalError(undefined);
      key.current = newIntentKey();
      apply.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, contribution.id]);

  const presented = apply.error ? presentApiError(apply.error) : null;
  const fields = presented?.surface === "fields" ? presented.fields : {};
  const general = presented !== null && presented.surface !== "login" ? presented : null;

  function submit(): void {
    const text = amount.trim();
    if (text === "" || !/^\d{1,10}(?:\.\d{1,2})?$/.test(text) || new Big(text).lte(0)) {
      setLocalError("Enter an amount greater than zero.");
      return;
    }
    setLocalError(undefined);
    apply.mutate();
  }

  function close(): void {
    if (apply.isPending) {
      return;
    }
    onClose();
  }

  return (
    <Dialog open={open} onClose={close} fullWidth maxWidth="sm" aria-labelledby="settlement-title">
      <DialogTitle id="settlement-title">
        Apply settlement — {contribution.reference}
      </DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <DialogContentText>
            An application reduces the owner charge balance and the contribution's unapplied
            remainder by the same amount. A partial application is allowed; there is no cash-out.
          </DialogContentText>
          <Typography variant="body2" data-testid="settlement-ceilings">
            Contribution remaining: <Money amount={contribution.remaining} /> · Owner charge
            balance: <Money amount={ownerBalance} />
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
            {...inputErrorProps(
              { ...(presented ?? NO_FAILURE), fields: { ...fields } },
              "amount",
            )}
            error={Boolean(localError ?? fields.amount)}
            helperText={localError ?? fields.amount}
            autoFocus
            data-testid="settlement-amount"
          />
          {general !== null ? <ErrorSurface presented={general} /> : null}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={apply.isPending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={submit}
          disabled={apply.isPending}
          data-testid="settlement-confirm"
        >
          {apply.isPending ? "Applying…" : "Apply settlement"}
        </Button>
      </DialogActions>
    </Dialog>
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
