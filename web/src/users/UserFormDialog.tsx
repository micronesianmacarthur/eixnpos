/**
 * The New user form and the identity edit (users PRD §1.2, §1.3; spec §4).
 *
 * Two cards, as the PRD draws them: identity (display name, username, role, email, phone) and
 * credentials (initial password, initial PIN). The creator cannot switch `must_change_password`
 * off — the spec sets it whenever someone else chooses the password, so the dialog states the
 * fact rather than offering a control that could contradict it.
 *
 * The role options are the actor's ceiling (`roleOptionsFor`): a manager's form has no Admin
 * row at all, which is the PRD's "the option does not exist" — while `users.services` still
 * refuses it server-side (PRD §2.2).
 *
 * An edit sends the version the card loaded; a 409 is the API's "updated by someone else"
 * sentence, and the dialog offers the detail screen's Refresh to load the new version.
 */

import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";

import { presentApiError, inputErrorProps } from "../api/errors";
import { ErrorSurface } from "../api/ErrorPanel";
import { useIntentKey } from "../api/idempotency";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { createUser, updateUser, type Role, type StaffDetail } from "./api";
import { ROLE_LABEL, roleOptionsFor } from "./userRules";

type Draft = {
  username: string;
  display_name: string;
  role: Role;
  email: string;
  phone: string;
  password: string;
  pin: string;
};

const EMPTY: Draft = {
  username: "",
  display_name: "",
  role: "CASHIER",
  email: "",
  phone: "",
  password: "",
  pin: "",
};

export function UserFormDialog({
  open,
  detail,
  actorRole,
  onClose,
  onSaved,
  onRefresh,
}: {
  open: boolean;
  /** The account being edited, or `null` for a create. */
  detail: StaffDetail | null;
  actorRole: Role | undefined;
  onClose: () => void;
  onSaved: (saved: StaffDetail) => void;
  /** A 409's Refresh: reload the record and close the stale form (PRD §9). */
  onRefresh?: () => void;
}) {
  const editing = detail !== null;
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [touched, setTouched] = useState(false);
  const titleId = useId();
  const intent = useIntentKey(editing ? "users.update" : "users.create");

  useEffect(() => {
    if (!open) {
      return;
    }
    setTouched(false);
    setDraft(
      detail === null
        ? { ...EMPTY, role: roleOptionsFor(actorRole)[0] ?? "CASHIER" }
        : {
            username: detail.username,
            display_name: detail.display_name,
            role: detail.role,
            email: detail.email,
            phone: detail.phone,
            password: "",
            pin: "",
          },
    );
  }, [open, detail, actorRole]);

  const save = useMutation({
    mutationFn: () => {
      if (detail === null) {
        return createUser(
          {
            username: draft.username,
            display_name: draft.display_name,
            role: draft.role,
            email: draft.email,
            phone: draft.phone,
            password: draft.password,
            pin: draft.pin,
          },
          intent.key(),
        );
      }
      return updateUser(
        detail.id,
        {
          display_name: draft.display_name,
          email: draft.email,
          phone: draft.phone,
        },
        detail.version,
      );
    },
    onSuccess: (saved) => {
      intent.end();
      onSaved(saved);
    },
  });

  const presented = save.error ? presentApiError(save.error) : null;
  const field = (name: string) =>
    presented ? inputErrorProps(presented, name) : { error: false };

  const local = localErrors(draft, editing);
  const required = touched ? local : {};

  function submit(): void {
    setTouched(true);
    if (Object.keys(localErrors(draft, editing)).length > 0) {
      return;
    }
    save.mutate();
  }

  return (
    <Dialog
      open={open}
      onClose={() => {
        if (!save.isPending) {
          save.reset();
          onClose();
        }
      }}
      maxWidth="sm"
      fullWidth
      aria-labelledby={titleId}
      data-testid={editing ? "user-edit-dialog" : "user-create-dialog"}
    >
      <DialogTitle id={titleId}>{editing ? "Edit user" : "New user"}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          {presented !== null ? (
            <ErrorSurface presented={presented} onRefresh={onRefresh} />
          ) : null}
          <Typography variant="subtitle2">Identity</Typography>
          <UppercaseTextField
            name="display_name"
            label="Display name"
            value={draft.display_name}
            onValueChange={(value) => setDraft({ ...draft, display_name: value })}
            helperText={required.display_name ?? field("display_name").helperText}
            error={field("display_name").error || Boolean(required.display_name)}
            data-testid="user-field-display-name"
          />
          <TextField
            label="Username"
            value={draft.username}
            onChange={(event) => setDraft({ ...draft, username: event.target.value })}
            disabled={editing}
            helperText={
              editing
                ? "A username is set at creation and never changed."
                : (required.username ?? field("username").helperText)
            }
            error={field("username").error || Boolean(required.username)}
            slotProps={{ htmlInput: { autoCapitalize: "none", spellCheck: false } }}
            sx={{ fontFamily: "monospace" }}
            data-testid="user-field-username"
          />
          {editing ? null : (
            <TextField
              select
              label="Role"
              value={draft.role}
              onChange={(event) => setDraft({ ...draft, role: event.target.value as Role })}
              helperText={field("role").helperText}
              error={field("role").error}
              data-testid="user-field-role"
            >
              {roleOptionsFor(actorRole).map((role) => (
                <MenuItem key={role} value={role}>
                  {ROLE_LABEL[role]}
                </MenuItem>
              ))}
            </TextField>
          )}
          <TextField
            label="Email"
            value={draft.email}
            onChange={(event) => setDraft({ ...draft, email: event.target.value })}
            helperText={required.email ?? field("email").helperText}
            error={field("email").error || Boolean(required.email)}
            slotProps={{ htmlInput: { autoCapitalize: "none", spellCheck: false } }}
            data-testid="user-field-email"
          />
          <UppercaseTextField
            name="phone"
            label="Phone"
            value={draft.phone}
            onValueChange={(value) => setDraft({ ...draft, phone: value })}
            helperText={field("phone").helperText}
            error={field("phone").error}
            data-testid="user-field-phone"
          />

          {editing ? null : (
            <>
              <Typography variant="subtitle2">Credentials</Typography>
              <TextField
                label="Initial password"
                type="password"
                autoComplete="new-password"
                value={draft.password}
                onChange={(event) => setDraft({ ...draft, password: event.target.value })}
                helperText={
                  required.password ??
                  field("password").helperText ??
                  "At least 8 characters, not the username."
                }
                error={field("password").error || Boolean(required.password)}
                data-testid="user-field-password"
              />
              <TextField
                label="Initial PIN"
                type="password"
                autoComplete="off"
                value={draft.pin}
                onChange={(event) => setDraft({ ...draft, pin: event.target.value })}
                helperText={
                  required.pin ?? field("pin").helperText ?? "4 to 6 digits, unique among active accounts."
                }
                error={field("pin").error || Boolean(required.pin)}
                data-testid="user-field-pin"
              />
              <Typography variant="body2" color="text.secondary">
                The account starts with <strong>must change password</strong> set, so the password
                you type here is never its standing password.
              </Typography>
            </>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button
          onClick={() => {
            save.reset();
            onClose();
          }}
          disabled={save.isPending}
        >
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={submit}
          disabled={save.isPending}
          data-testid="user-form-save"
        >
          {editing ? "Save" : "Create user"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** The PRD's own sentences, so the client and the server refuse in the same words (§8). */
function localErrors(draft: Draft, editing: boolean): Record<string, string> {
  const errors: Record<string, string> = {};
  if (draft.display_name.trim() === "") {
    errors.display_name = "Enter a display name.";
  }
  if (!editing && draft.username.trim() === "") {
    errors.username = "Enter a username.";
  }
  if (!editing && draft.password.length < 8) {
    errors.password = "A password must be at least 8 characters.";
  }
  if (!editing && !/^[0-9]{4,6}$/.test(draft.pin)) {
    errors.pin = "A PIN must be 4 to 6 digits.";
  }
  return errors;
}
