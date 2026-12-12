/**
 * One confirmation for the register's destructive acts: close, close anyway, recount and discard
 * (PRD §4.2-§4.4, §8, §UI "Confirmation dialogs for close, discard, and close-anyway").
 *
 * Deliberately dumb: the caller owns the wording — each sentence is the PRD's — and the action.
 * Esc closes it while nothing has been sent; `busy` keeps it open with its buttons disabled once a
 * destructive request is in flight (frontend.md §7: "no dismiss while a destructive request is in
 * flight"), so the operator cannot walk away from a half-answered confirmation.
 */

import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import type { ReactNode } from "react";

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel,
  busy = false,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: string;
  /** The caller's sentence; a node so an amount renders with the shop's own currency. */
  message: ReactNode;
  confirmLabel: string;
  busy?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={busy ? undefined : onClose}
      maxWidth="xs"
      fullWidth
      aria-labelledby="close-confirm-title"
    >
      <DialogTitle id="close-confirm-title">{title}</DialogTitle>
      <DialogContent>
        <DialogContentText>{message}</DialogContentText>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>
          Cancel
        </Button>
        <Button color="error" variant="contained" onClick={onConfirm} disabled={busy}>
          {confirmLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
