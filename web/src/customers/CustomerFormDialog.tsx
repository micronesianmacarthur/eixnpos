/**
 * The New / Edit customer form (customers PRD §1.1, §1.2, §2, §6, §9, §11; spec §4).
 *
 * Three cards, as §1.2 asks: identity, the credit profile, and contact details. The create form
 * prefills the limit from App Settings' global default when the profile is switched on (§2.2) and
 * is the only place an initial balance is offered (§2.3); the edit form never sends one. An edit
 * PATCHes with the `version` it loaded, so a stale save is the API's `409 version_conflict` with
 * the §4 refresh action, and a credit-profile or limit change requires a reason, which the form
 * checks before the round trip with the server's wording (§9).
 *
 * A `403` for a caller whose role changed underneath binds inline; the server is the control and
 * this form is only the affordance (frontend.md §3, §4).
 */

import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import FormControlLabel from "@mui/material/FormControlLabel";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { ErrorSurface } from "../api/ErrorPanel";
import { inputErrorProps, presentApiError } from "../api/errors";
import { newIntentKey } from "../api/idempotency";
import { UppercaseTextField } from "../input/UppercaseTextField";
import {
  createCustomer,
  updateCustomer,
  type CustomerDetail,
  type CustomerDraft,
} from "./api";
import { creditChanged, draftFrom, emptyDraft, validateDraft } from "./customerRules";

export function CustomerFormDialog({
  open,
  detail,
  defaultCreditLimit,
  onClose,
  onSaved,
  onRefresh,
}: {
  open: boolean;
  /** The record being edited; `null` opens the create form. */
  detail: CustomerDetail | null;
  /** App Settings' global default, read through `GET /api/settings/defaults` (§2.2). */
  defaultCreditLimit: string | null;
  onClose: () => void;
  onSaved: (customer: CustomerDetail) => void;
  /** Reloads the record a `409` says changed underneath (§11). */
  onRefresh: () => void;
}) {
  const [draft, setDraft] = useState<CustomerDraft>(emptyDraft);
  const [reason, setReason] = useState("");
  const [localErrors, setLocalErrors] = useState<Record<string, string>>({});
  const key = useRef<string | null>(null);

  const save = useMutation({
    mutationFn: () => {
      if (detail === null) {
        return createCustomer(draft, key.current ?? newIntentKey());
      }
      return updateCustomer(detail.id, draft, detail.version, reason);
    },
    onSuccess: (saved) => {
      key.current = null;
      onSaved(saved);
    },
  });

  // A new opening (or a refreshed record) reseeds the form and drops the last failure.
  useEffect(() => {
    if (open) {
      setDraft(detail === null ? emptyDraft() : draftFrom(detail));
      setReason("");
      setLocalErrors({});
      key.current = detail === null ? newIntentKey() : null;
      save.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, detail?.id, detail?.version]);

  const presented = save.error ? presentApiError(save.error) : null;
  const fields = presented?.surface === "fields" ? presented.fields : {};
  // Any refusal with a sentence is shown, field-bound or not (a business-rule 422 has no input).
  const general = presented !== null && presented.surface !== "login" ? presented : null;
  const bound = { ...(presented ?? NO_FAILURE), fields: { ...fields, ...localErrors } };
  const bind = (name: string) => inputErrorProps(bound, name);

  function update(patch: Partial<CustomerDraft>): void {
    setDraft((current) => ({ ...current, ...patch }));
  }

  function toggleCredit(enabled: boolean): void {
    if (enabled && draft.credit_limit.trim() === "" && defaultCreditLimit !== null) {
      // §2.2: a new profile inherits the global default; the operator may override it.
      update({ credit_enabled: enabled, credit_limit: defaultCreditLimit });
      return;
    }
    update({
      credit_enabled: enabled,
      initial_balance: enabled ? draft.initial_balance : "",
    });
  }

  function submit(): void {
    const errors = validateDraft(draft, detail === null ? "create" : "edit");
    if (detail !== null && creditChanged(draft, detail) && reason.trim() === "") {
      errors.reason = "A reason is required to change the credit profile.";
    }
    setLocalErrors(errors);
    if (Object.keys(errors).length > 0) {
      return;
    }
    save.mutate();
  }

  function close(): void {
    if (save.isPending) {
      return;
    }
    onClose();
  }

  const title = detail === null ? "New customer" : `Edit ${detail.name}`;

  return (
    <Dialog open={open} onClose={close} fullWidth maxWidth="md" aria-labelledby="customer-form-title">
      <DialogTitle id="customer-form-title">{title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }} data-testid="customer-form">
          <Card variant="outlined">
            <CardContent>
              <Typography variant="subtitle1" sx={{ mb: 2 }}>
                Identity
              </Typography>
              <Stack spacing={2}>
                <UppercaseTextField
                  name="name"
                  label="Name"
                  required
                  value={draft.name}
                  onValueChange={(value) => update({ name: value })}
                  {...bind("name")}
                  autoFocus
                  fullWidth
                  data-testid="customer-name"
                />
                {detail === null ? null : (
                  <Typography variant="body2" color="text.secondary">
                    Status: {detail.is_active ? "Active" : "Archived (read-only until restored)"}
                  </Typography>
                )}
              </Stack>
            </CardContent>
          </Card>

          <Card variant="outlined">
            <CardContent>
              <Typography variant="subtitle1" sx={{ mb: 1 }}>
                Credit profile
              </Typography>
              <FormControlLabel
                control={
                  <Switch
                    checked={draft.credit_enabled}
                    onChange={(event) => toggleCredit(event.target.checked)}
                    disabled={detail !== null && !detail.is_active}
                  />
                }
                label="Credit profile enabled"
              />
              {draft.credit_enabled ? (
                <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ mt: 1 }}>
                  <TextField
                    label="Credit limit"
                    size="small"
                    inputMode="decimal"
                    value={draft.credit_limit}
                    onChange={(event) => update({ credit_limit: event.target.value })}
                    {...bind("credit_limit")}
                    helperText={bind("credit_limit").helperText ?? "Money, greater than zero."}
                    data-testid="customer-credit-limit"
                  />
                  {detail === null ? (
                    <TextField
                      label="Initial balance"
                      size="small"
                      inputMode="decimal"
                      value={draft.initial_balance}
                      onChange={(event) => update({ initial_balance: event.target.value })}
                      {...bind("initial_balance")}
                      helperText={
                        bind("initial_balance").helperText ?? "Accepted only at creation."
                      }
                      data-testid="customer-initial-balance"
                    />
                  ) : null}
                </Stack>
              ) : null}
              {detail === null ? null : (
                <TextField
                  label="Reason"
                  size="small"
                  fullWidth
                  multiline
                  minRows={2}
                  value={reason}
                  onChange={(event) => setReason(event.target.value)}
                  {...bind("reason")}
                  helperText={
                    bind("reason").helperText ??
                    "Required when the credit profile or its limit changes."
                  }
                  sx={{ mt: 2 }}
                  data-testid="customer-reason"
                />
              )}
            </CardContent>
          </Card>

          <Card variant="outlined">
            <CardContent>
              <Typography variant="subtitle1" sx={{ mb: 2 }}>
                Contact details
              </Typography>
              <Stack spacing={2}>
                <UppercaseTextField
                  name="email"
                  label="Email"
                  type="email"
                  value={draft.email}
                  onValueChange={(value) => update({ email: value })}
                  {...bind("email")}
                  fullWidth
                  data-testid="customer-email"
                />
                <UppercaseTextField
                  name="phone"
                  label="Phone"
                  value={draft.phone}
                  onValueChange={(value) => update({ phone: value })}
                  {...bind("phone")}
                  fullWidth
                  data-testid="customer-phone"
                />
                <UppercaseTextField
                  name="address"
                  label="Address"
                  multiline
                  minRows={2}
                  value={draft.address}
                  onValueChange={(value) => update({ address: value })}
                  {...bind("address")}
                  fullWidth
                  data-testid="customer-address"
                />
              </Stack>
            </CardContent>
          </Card>

          {general !== null ? <ErrorSurface presented={general} onRefresh={onRefresh} /> : null}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={save.isPending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={submit}
          disabled={save.isPending}
          data-testid="customer-save"
        >
          {save.isPending ? "Saving…" : detail === null ? "Create customer" : "Save"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** The shape `inputErrorProps` reads when nothing has failed yet. */
const NO_FAILURE = {
  kind: "validation" as const,
  surface: "fields" as const,
  status: 400,
  code: "none",
  message: "",
  fields: {},
  retryable: false,
  refreshable: false,
};
