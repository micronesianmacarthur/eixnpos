/**
 * The reason dialog behind a customer's archive and restore (customers PRD §1.4, §3.4, §6, §9).
 *
 * The reason is required by the server and becomes the audit row's text, so an empty one is
 * refused here first with the server's wording; a `422` binds its `reason` message back to this
 * input. A state refusal — an outstanding balance, the owner flag — arrives as a `422` with no
 * reason-field error, and its sentence (the PRD quotes the archive one) is shown verbatim.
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

export function CustomerReasonDialog({
  open,
  action,
  name,
  pending,
  error,
  onConfirm,
  onClose,
}: {
  open: boolean;
  action: "archive" | "restore";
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
  const requiredError = touched && reason.trim() === "" ? requiredMessage(action) : undefined;
  const generalError =
    error !== null && error.surface !== "login" && fieldError === undefined ? error.message : null;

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
      data-testid={`customer-${action}-dialog`}
    >
      <DialogTitle id={titleId}>
        {action === "archive" ? "Archive" : "Restore"} {name}
      </DialogTitle>
      <DialogContent>
        <DialogContentText sx={{ mb: 2 }}>
          {action === "archive"
            ? "An archived customer disappears from the sale screen and becomes read-only, but every " +
              "posted sale and payment keeps the link. Archiving is refused while the balance is " +
              "outstanding and while the owner flag is set."
            : "A restored customer becomes selectable on a new sale again. Its history and credit " +
              "profile are unchanged, and the owner flag is never restored with it."}
        </DialogContentText>
        {generalError === null ? null : (
          <Alert severity="error" sx={{ mb: 2 }} data-testid={`customer-${action}-error`}>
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
          data-testid={`customer-${action}-reason`}
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={pending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          color={action === "archive" ? "error" : "primary"}
          onClick={confirm}
          disabled={pending}
          data-testid={`customer-${action}-confirm`}
        >
          {pending ? "Saving…" : action === "archive" ? "Archive" : "Restore"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** The server's own wording for the missing reason (`validation.clean_reason`). */
function requiredMessage(action: "archive" | "restore"): string {
  return `A reason is required to ${action} a customer.`;
}
