/**
 * The supervisor approval modal (users PRD §4; PRD sales §4.2, §6.1).
 *
 * Sales owns this UI; users owns eligibility, re-authentication and the record. So the modal
 * collects the approver's **username and PIN** plus the reason the record requires, and nothing
 * else: it does not decide whether the account is a manager, or whether the PIN is right — the
 * sale's completion carries the entry to the server, where `users.services.verify_approver` runs
 * the same checks as sign-in, counts a failure on the *approver's* lockout counter and refuses the
 * whole sale atomically. A refusal therefore leaves the cart exactly as it was.
 *
 * The only eligibility the UI applies is the one the PRD names: a manager or admin performs the
 * action themselves, so the till never opens this modal for them (users PRD §4.1).
 */

import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useEffect, useState } from "react";

import type { ApprovalAction } from "./api";
import { UppercaseTextField } from "../input/UppercaseTextField";

/** One collected approval, exactly as the completion body carries it (users PRD §4.4). */
export type ApprovalEntry = {
  action: ApprovalAction;
  approver: string;
  pin: string;
  reason: string;
};

const ACTION_LABELS: Record<ApprovalAction, string> = {
  PRICE_OVERRIDE: "Price override",
  LINE_DISCOUNT: "Line discount",
  CREDIT_OVERRIDE: "Credit override",
};

export function ApprovalDialog({
  open,
  action,
  summary,
  onApprove,
  onClose,
}: {
  open: boolean;
  /** The action the supervisor is authorising, or `null` while the dialog is closed. */
  action: ApprovalAction | null;
  /** What the action does, in the operator's words, so the approver knows what they sign. */
  summary: string;
  onApprove: (entry: ApprovalEntry) => void;
  onClose: () => void;
}) {
  const [approver, setApprover] = useState("");
  const [pin, setPin] = useState("");
  const [reason, setReason] = useState("");
  const [errors, setErrors] = useState<{ approver?: string; pin?: string; reason?: string }>({});

  // A new action is a new approval: nothing the previous approver typed carries over.
  useEffect(() => {
    if (open) {
      setApprover("");
      setPin("");
      setReason("");
      setErrors({});
    }
  }, [open, action]);

  if (action === null) {
    return null;
  }

  function submit() {
    const next: typeof errors = {};
    if (approver.trim() === "") {
      next.approver = "Enter the approver's username.";
    }
    if (pin.trim() === "") {
      next.pin = "Enter the approver's PIN.";
    }
    if (reason.trim() === "") {
      next.reason = "A reason is required.";
    }
    setErrors(next);
    if (Object.keys(next).length > 0 || action === null) {
      return;
    }
    onApprove({
      action,
      approver: approver.trim(),
      pin: pin.trim(),
      reason: reason.trim(),
    });
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      maxWidth="xs"
      fullWidth
      aria-labelledby="approval-dialog-title"
    >
      <DialogTitle id="approval-dialog-title">
        Manager approval — {ACTION_LABELS[action]}
      </DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2" color="text.secondary" data-testid="approval-summary">
            {summary}
          </Typography>
          <TextField
            label="Supervisor username"
            name="username"
            value={approver}
            onChange={(event) => setApprover(event.target.value)}
            autoFocus
            autoComplete="off"
            error={errors.approver !== undefined}
            helperText={errors.approver}
            size="small"
            fullWidth
          />
          <TextField
            label="PIN"
            name="pin"
            type="password"
            value={pin}
            onChange={(event) => setPin(event.target.value)}
            autoComplete="off"
            slotProps={{ htmlInput: { inputMode: "numeric", maxLength: 6 } }}
            error={errors.pin !== undefined}
            helperText={errors.pin}
            size="small"
            fullWidth
          />
          <UppercaseTextField
            name="reason"
            label="Reason"
            value={reason}
            onValueChange={setReason}
            multiline
            minRows={2}
            error={errors.reason !== undefined}
            helperText={errors.reason ?? "Recorded on the sale's approval record."}
            size="small"
            fullWidth
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={submit}>
          Approve
        </Button>
      </DialogActions>
    </Dialog>
  );
}
