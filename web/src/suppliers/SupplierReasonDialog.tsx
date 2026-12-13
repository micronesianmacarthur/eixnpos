/**
 * The reason dialog behind a supplier's archive and restore (suppliers PRD §1.4, §6; spec §4).
 *
 * Archive is allowed while active products default to the supplier, so the confirmation states
 * the count the server reported before the click (PRD §1.4's sentence). The reason is required by
 * the server (`clean_reason`) and becomes the audit row's text, so an empty one is refused here
 * first; a `422` from the server binds its `reason` message back to the input, and a state refusal
 * (a count that moved, an already-archived row) shows the server's sentence verbatim.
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
import type { SupplierDetail } from "./api";
import { archiveWarning, restoreWarning } from "./supplierRules";

export function SupplierReasonDialog({
  open,
  action,
  detail,
  pending,
  error,
  onConfirm,
  onClose,
}: {
  open: boolean;
  action: "archive" | "restore";
  detail: SupplierDetail;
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
      data-testid={`supplier-${action}-dialog`}
    >
      <DialogTitle id={titleId}>
        {action === "archive" ? "Archive" : "Restore"} {detail.name}
      </DialogTitle>
      <DialogContent>
        <DialogContentText sx={{ mb: 2 }} data-testid={`supplier-${action}-warning`}>
          {action === "archive" ? archiveWarning(detail) : restoreWarning(detail)}
        </DialogContentText>
        {generalError === null ? null : (
          <Alert severity="error" sx={{ mb: 2 }} data-testid={`supplier-${action}-error`}>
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
          data-testid={`supplier-${action}-reason`}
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
          data-testid={`supplier-${action}-confirm`}
        >
          {pending ? "Saving…" : action === "archive" ? "Archive" : "Restore"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** The server's own wording for the missing reason (`validation.clean_reason`). */
function requiredMessage(action: "archive" | "restore"): string {
  return `A reason is required to ${action} a supplier.`;
}
