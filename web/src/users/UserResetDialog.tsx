/**
 * The Reset password / Reset PIN dialog (users PRD §3.6, §5.2, §7; spec §4).
 *
 * The manager types the new credential once. The request is keyed so a double submit sets it
 * once, the response carries the account again and **never the value**, and this dialog's
 * confirmation therefore says only that the credential was set and when — there is nothing
 * stored that could be shown again, and the screen must not imply otherwise.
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
import type { StaffDetail } from "./api";
import { credentialLabel } from "./userRules";

export function UserResetDialog({
  open,
  kind,
  name,
  pending,
  error,
  saved,
  onConfirm,
  onClose,
}: {
  open: boolean;
  kind: "password" | "pin";
  name: string;
  pending: boolean;
  error: PresentedError | null;
  /** The account as it came back once the reset committed; `null` while typing. */
  saved: StaffDetail | null;
  onConfirm: (value: string, reason: string) => void;
  onClose: () => void;
}) {
  const [value, setValue] = useState("");
  const [reason, setReason] = useState("");
  const [touched, setTouched] = useState(false);
  const titleId = useId();
  const label = kind === "password" ? "Password" : "PIN";
  const fieldError = error?.surface === "fields" ? error.fields.value : undefined;
  const reasonFieldError = error?.surface === "fields" ? error.fields.reason : undefined;
  const generalError =
    error !== null &&
    error.surface !== "login" &&
    fieldError === undefined &&
    reasonFieldError === undefined
      ? error.message
      : null;
  const valueError =
    touched && kind === "password" && value.length < 8
      ? "A password must be at least 8 characters."
      : touched && kind === "pin" && !/^[0-9]{4,6}$/.test(value)
        ? "A PIN must be 4 to 6 digits."
        : undefined;
  const reasonError = touched && reason.trim() === "" ? "A reason is required." : undefined;

  useEffect(() => {
    if (open) {
      setValue("");
      setReason("");
      setTouched(false);
    }
  }, [open, kind, name]);

  function confirm(): void {
    setTouched(true);
    const tooShort = kind === "password" ? value.length < 8 : !/^[0-9]{4,6}$/.test(value);
    if (tooShort || reason.trim() === "") {
      return;
    }
    onConfirm(value, reason.trim());
  }

  const confirmation =
    saved === null
      ? null
      : credentialLabel(kind === "password" ? saved.credentials.password : saved.credentials.pin);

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
      data-testid={`user-reset-${kind}-dialog`}
    >
      <DialogTitle id={titleId}>
        Reset {label.toLowerCase()} — {name}
      </DialogTitle>
      {saved === null ? (
        <>
          <DialogContent>
            <DialogContentText sx={{ mb: 2 }}>
              {kind === "password"
                ? "The account is flagged to change this password at its next sign-in; you hand it " +
                  "to the operator once and it is never shown again."
                : "A PIN is a secondary credential for sign-in and supervisor approval. It must be " +
                  "unique among active accounts and is never shown again."}
            </DialogContentText>
            {generalError !== null ? (
              <Alert severity="error" role="alert" sx={{ mb: 2 }}>
                {generalError}
              </Alert>
            ) : null}
            <TextField
              label={`New ${label.toLowerCase()}`}
              type="password"
              autoComplete="new-password"
              value={value}
              onChange={(event) => setValue(event.target.value)}
              error={Boolean(valueError ?? fieldError)}
              helperText={
                valueError ??
                fieldError ??
                (kind === "password" ? "At least 8 characters, not the username." : "4 to 6 digits.")
              }
              fullWidth
              sx={{ mb: 2 }}
              data-testid={`user-reset-${kind}-value`}
            />
            <TextField
              label="Reason"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              error={Boolean(reasonError ?? reasonFieldError)}
              helperText={
                reasonError ?? reasonFieldError ?? "Recorded on the account's audit trail."
              }
              fullWidth
              multiline
              minRows={2}
              data-testid={`user-reset-${kind}-reason`}
            />
          </DialogContent>
          <DialogActions>
            <Button onClick={onClose} disabled={pending}>
              Cancel
            </Button>
            <Button
              variant="contained"
              onClick={confirm}
              disabled={pending}
              data-testid={`user-reset-${kind}-confirm`}
            >
              Set {label.toLowerCase()}
            </Button>
          </DialogActions>
        </>
      ) : (
        <>
          <DialogContent>
            <Alert severity="success" role="status" data-testid={`user-reset-${kind}-done`}>
              {label} set — {confirmation}. The value is not shown again, here or anywhere else;
              hand it to the operator directly.
            </Alert>
          </DialogContent>
          <DialogActions>
            <Button variant="contained" onClick={onClose} data-testid={`user-reset-${kind}-close`}>
              Done
            </Button>
          </DialogActions>
        </>
      )}
    </Dialog>
  );
}
