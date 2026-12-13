/**
 * Set or clear the single owner flag (customers PRD §3.1–§3.3, §9, §10).
 *
 * The PRD's two refusals are the server's, verbatim: setting the flag on a second customer names
 * the current owner ("A is already the owner account; clear that flag first."), and clearing it is
 * blocked while the charge balance or any contribution's unapplied remainder is non-zero. This
 * dialog only gathers the explicit confirmation and the reason §9 requires for an owner-flag
 * change; the refusal sentence it shows is whatever the API answered.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import TextField from "@mui/material/TextField";
import { useId, useState } from "react";

import type { PresentedError } from "../api/errors";

export function OwnerFlagDialog({
  open,
  action,
  name,
  pending,
  error,
  onConfirm,
  onClose,
}: {
  open: boolean;
  action: "set" | "clear";
  name: string;
  pending: boolean;
  error: PresentedError | null;
  onConfirm: (reason: string) => void;
  onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const [touched, setTouched] = useState(false);
  const titleId = useId();
  const fieldError = error?.surface === "fields" ? error.fields.reason : undefined;
  const requiredError = touched && reason.trim() === "" ? REQUIRED_REASON : undefined;
  // A business-rule 422 carries no reason-field message: its sentence still has to be visible.
  const generalError =
    error !== null && error.surface !== "login" && fieldError === undefined
      ? error.message
      : null;

  function confirm(): void {
    setTouched(true);
    if (reason.trim() === "") {
      return;
    }
    onConfirm(reason.trim());
  }

  function close(): void {
    if (pending) {
      return;
    }
    setReason("");
    setTouched(false);
    onClose();
  }

  return (
    <Dialog
      open={open}
      onClose={close}
      maxWidth="sm"
      fullWidth
      aria-labelledby={titleId}
      data-testid={`owner-${action}-dialog`}
    >
      <DialogTitle id={titleId}>
        {action === "set" ? `Make ${name} the owner account` : `Clear the owner flag on ${name}`}
      </DialogTitle>
      <DialogContent>
        <DialogContentText sx={{ mb: 2 }}>
          {action === "set"
            ? "Only one customer may be the owner. Setting the flag enables the credit profile in " +
              "the same step, prefilled from the global default when it was off, and moves any " +
              "owner contributions to this account."
            : "The owner flag can only move once the account is fully settled: a non-zero charge " +
              "balance or any unapplied contribution remainder blocks it."}
        </DialogContentText>
        {generalError === null ? null : (
          <Alert severity="error" sx={{ mb: 2 }} data-testid={`owner-${action}-error`}>
            {generalError}
          </Alert>
        )}
        <TextField
          autoFocus
          fullWidth
          multiline
          minRows={2}
          label="Reason"
          required
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          onBlur={() => setTouched(true)}
          error={Boolean(requiredError ?? fieldError)}
          helperText={requiredError ?? fieldError}
          disabled={pending}
          data-testid={`owner-${action}-reason`}
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={pending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={confirm}
          disabled={pending}
          data-testid={`owner-${action}-confirm`}
        >
          {pending
            ? "Saving…"
            : action === "set"
              ? "Set owner flag"
              : "Clear owner flag"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** §9: a reason is required for an owner-flag change, so the dialog refuses an empty one first. */
const REQUIRED_REASON = "A reason is required to change the owner flag.";
