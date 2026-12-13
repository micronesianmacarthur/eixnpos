/**
 * The reason dialog behind a staff account's archive and restore (users PRD §1.5, §1.6, §7).
 *
 * The reason is required by the server and becomes the audit row's text, so an empty one is
 * refused here first with the server's wording. A refusal with no `reason` field — the last
 * active admin, an admin target — arrives as its own sentence and is shown verbatim.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import TextField from "@mui/material/TextField";
import { useEffect, useId, useState } from "react";

import type { PresentedError } from "../api/errors";

export function UserReasonDialog({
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
  const requiredError = touched && reason.trim() === "" ? "A reason is required." : undefined;
  const generalError =
    error !== null && error.surface !== "login" && fieldError === undefined
      ? error.message
      : null;

  useEffect(() => {
    if (open) {
      setReason("");
      setTouched(false);
    }
  }, [open, action, name]);

  function confirm(): void {
    setTouched(true);
    if (reason.trim() === "") {
      return;
    }
    onConfirm(reason.trim());
  }

  return (
    <Dialog
      open={open}
      onClose={() => {
        if (!pending) {
          onClose();
        }
      }}
      maxWidth="sm"
      fullWidth
      aria-labelledby={titleId}
      data-testid={`user-${action}-dialog`}
    >
      <DialogTitle id={titleId}>
        {action === "archive" ? "Archive" : "Restore"} {name}
      </DialogTitle>
      <DialogContent>
        <DialogContentText sx={{ mb: 2 }}>
          {action === "archive"
            ? "An archived account cannot sign in and stops being offered anywhere, but its sales, " +
              "payments and audit trail stay linked to it. Its username stays reserved. Any session " +
              "it has open ends on its next request."
            : "Restoring reactivates the account with its role and history unchanged. It keeps the " +
              "password and PIN it had when it was archived."}
        </DialogContentText>
        {generalError !== null ? (
          <Alert severity="error" role="alert" sx={{ mb: 2 }}>
            {generalError}
          </Alert>
        ) : null}
        <TextField
          label="Reason"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          error={Boolean(requiredError ?? fieldError)}
          helperText={requiredError ?? fieldError ?? "Recorded on the account's audit trail."}
          fullWidth
          multiline
          minRows={2}
          data-testid="user-reason-field"
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={pending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          color={action === "archive" ? "error" : "primary"}
          onClick={confirm}
          disabled={pending}
          data-testid="user-reason-confirm"
        >
          {action === "archive" ? "Archive account" : "Restore account"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
