/**
 * The Set role dialog (users PRD §1.3, §2.3, §7).
 *
 * A role change always needs a reason and is audited. The options are the actor's ceiling with
 * the current role left out: a manager's list holds only Cashier and Manager, so Admin is not
 * offered (and the server refuses it anyway); an admin moving another admin sees all three.
 * Demoting the last active admin is the API's `last_active_admin` sentence, shown verbatim.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import MenuItem from "@mui/material/MenuItem";
import TextField from "@mui/material/TextField";
import { useEffect, useId, useState } from "react";

import type { PresentedError } from "../api/errors";
import type { Role } from "./api";
import { ROLE_LABEL, rolesToOffer } from "./userRules";

export function UserRoleDialog({
  open,
  name,
  currentRole,
  actorRole,
  pending,
  error,
  onConfirm,
  onClose,
}: {
  open: boolean;
  name: string;
  currentRole: Role;
  actorRole: Role | undefined;
  pending: boolean;
  error: PresentedError | null;
  onConfirm: (role: Role, reason: string) => void;
  onClose: () => void;
}) {
  const options = rolesToOffer(actorRole, currentRole);
  const [role, setRole] = useState<Role | "">(options[0] ?? "");
  const [reason, setReason] = useState("");
  const [touched, setTouched] = useState(false);
  const titleId = useId();
  const fieldError = error?.surface === "fields" ? error.fields.reason : undefined;
  const roleFieldError = error?.surface === "fields" ? error.fields.role : undefined;
  const generalError =
    error !== null && error.surface !== "login" && fieldError === undefined && roleFieldError === undefined
      ? error.message
      : null;
  const reasonError = touched && reason.trim() === "" ? "A reason is required." : undefined;

  useEffect(() => {
    if (open) {
      setRole(options[0] ?? "");
      setReason("");
      setTouched(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, currentRole, actorRole]);

  function confirm(): void {
    setTouched(true);
    if (role === "" || reason.trim() === "") {
      return;
    }
    onConfirm(role, reason.trim());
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
      data-testid="user-role-dialog"
    >
      <DialogTitle id={titleId}>Set role — {name}</DialogTitle>
      <DialogContent>
        <DialogContentText sx={{ mb: 2 }}>
          The new role applies immediately. A role change is recorded on the account&apos;s trail
          with your name and the reason you give.
        </DialogContentText>
        {generalError !== null ? (
          <Alert severity="error" role="alert" sx={{ mb: 2 }}>
            {generalError}
          </Alert>
        ) : null}
        <TextField
          select
          fullWidth
          label="New role"
          value={role}
          onChange={(event) => setRole(event.target.value as Role)}
          helperText={roleFieldError ?? `Current role: ${ROLE_LABEL[currentRole]}.`}
          error={Boolean(roleFieldError)}
          sx={{ mb: 2 }}
          data-testid="user-role-field"
        >
          {options.map((option) => (
            <MenuItem key={option} value={option}>
              {ROLE_LABEL[option]}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          label="Reason"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          error={Boolean(reasonError ?? fieldError)}
          helperText={reasonError ?? fieldError ?? "Recorded on the account's audit trail."}
          fullWidth
          multiline
          minRows={2}
          data-testid="user-role-reason"
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={pending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={confirm}
          disabled={pending || role === ""}
          data-testid="user-role-confirm"
        >
          Set role
        </Button>
      </DialogActions>
    </Dialog>
  );
}
