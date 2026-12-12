/**
 * The reason dialog behind archive and restore (inventory PRD §1.4, spec §7; frontend.md §7).
 *
 * The reason is required by the server (`clean_reason`) and becomes the audit row's text, so this
 * dialog will not send an empty one: it says the field is required before the round trip, and a
 * `422` from the server binds its `reason` message back to this input. While the request is in
 * flight the dialog stays open and cannot be dismissed — a destructive write with no answer is
 * worse than a slow one (frontend.md §7).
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

export function ReasonDialog({
  open,
  action,
  productName,
  pending,
  error,
  onConfirm,
  onClose,
}: {
  open: boolean;
  action: "archive" | "restore";
  productName: string;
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
  // A refusal with no reason-field message (a conflict, an offline banner, a business-rule 422)
  // still has to be visible: the dialog is the only thing on screen.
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
      data-testid={`${action}-dialog`}
    >
      <DialogTitle id={titleId}>
        {action === "archive" ? "Archive" : "Restore"} {productName}
      </DialogTitle>
      <DialogContent>
        <DialogContentText sx={{ mb: 2 }}>
          {action === "archive"
            ? "An archived product disappears from picking and receiving but stays in history. It is never deleted."
            : "A restored product becomes available to picking and receiving again. Its SKU does not change."}
        </DialogContentText>
        {generalError === null ? null : (
          <Alert severity="error" sx={{ mb: 2 }} data-testid={`${action}-error`}>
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
          data-testid={`${action}-reason`}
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
          data-testid={`${action}-confirm`}
        >
          {pending ? "Saving…" : action === "archive" ? "Archive" : "Restore"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** The server's own wording for the missing reason (`validation.clean_reason`). */
function requiredMessage(action: "archive" | "restore"): string {
  return `A reason is required to ${action} a product.`;
}
