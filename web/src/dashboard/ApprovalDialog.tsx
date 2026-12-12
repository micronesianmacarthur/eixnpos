/**
 * The backup card's approval modal (dashboard PRD §6, spec §6; users PRD §4).
 *
 * A cashier's copy of the database needs a second person: the modal collects the approver's
 * username and PIN, and nothing else — the server owns eligibility, the PIN check, the lockout
 * counter and the audit trail (`users.services.verify_approver`, close spec §6). Managers and
 * admins never see this dialog, because their request is answered directly and the screen only
 * opens it after the server's `403 approval_required`.
 *
 * There is no reason field here: unlike a price override, a copy is not a change to the shop's
 * records, and users PRD §4 asks for an approver, not a justification.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useEffect, useState } from "react";

import { presentApiError } from "../api/errors";
import type { ApprovalPayload } from "./api";

export function ApprovalDialog({
  open,
  busy,
  error,
  onApprove,
  onClose,
}: {
  open: boolean;
  /** A request is in flight: the dialog stays open and cannot be dismissed (frontend.md §7). */
  busy: boolean;
  /** The server's refusal of the credentials just entered, shown inside the dialog. */
  error: unknown;
  onApprove: (approval: ApprovalPayload) => void;
  onClose: () => void;
}) {
  const [approver, setApprover] = useState("");
  const [pin, setPin] = useState("");
  const [errors, setErrors] = useState<{ approver?: string; pin?: string }>({});

  // A new copy is a new approval: nothing the previous approver typed carries over.
  useEffect(() => {
    if (open) {
      setApprover("");
      setPin("");
      setErrors({});
    }
  }, [open]);

  function submit() {
    const next: typeof errors = {};
    if (approver.trim() === "") {
      next.approver = "Enter the approver's username.";
    }
    if (pin.trim() === "") {
      next.pin = "Enter the approver's PIN.";
    }
    setErrors(next);
    if (Object.keys(next).length > 0) {
      return;
    }
    onApprove({ approver_username: approver.trim(), approver_pin: pin.trim() });
  }

  const presented = error ? presentApiError(error) : null;

  return (
    <Dialog
      open={open}
      onClose={() => {
        if (!busy) {
          onClose();
        }
      }}
      maxWidth="xs"
      fullWidth
      aria-labelledby="backup-approval-title"
    >
      <DialogTitle id="backup-approval-title">Manager approval — Export a copy</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2" color="text.secondary">
            A cashier&apos;s copy of the database needs a manager or admin to approve it. The
            approver must be a different account.
          </Typography>
          {presented ? (
            <Alert severity="error" role="alert">
              {presented.message}
            </Alert>
          ) : null}
          <TextField
            label="Supervisor username"
            name="approver_username"
            value={approver}
            onChange={(event) => setApprover(event.target.value)}
            autoFocus
            autoComplete="off"
            disabled={busy}
            error={errors.approver !== undefined}
            helperText={errors.approver}
            size="small"
            fullWidth
          />
          <TextField
            label="PIN"
            name="approver_pin"
            type="password"
            value={pin}
            onChange={(event) => setPin(event.target.value)}
            autoComplete="off"
            disabled={busy}
            slotProps={{ htmlInput: { inputMode: "numeric", maxLength: 6 } }}
            error={errors.pin !== undefined}
            helperText={errors.pin}
            size="small"
            fullWidth
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>
          Cancel
        </Button>
        <Button variant="contained" onClick={submit} disabled={busy}>
          {busy ? "Approving…" : "Approve"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
