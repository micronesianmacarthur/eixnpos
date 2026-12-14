/**
 * The New / Edit supplier form (suppliers PRD §1.2, §1.3, §6, §7; spec §6).
 *
 * One dialog for both: a create posts `POST /api/suppliers` with an idempotency key generated once
 * per opening, an edit PATCHes with the `version` the record was loaded at, so a stale form is the
 * API's `409 version_conflict` rather than a silent overwrite. A duplicate name is the server's
 * `409 supplier_exists`: the dialog replaces its primary action with **Use this supplier** and
 * hands the existing id back to the list, which opens that record's panel (PRD §1.5, spec §2).
 *
 * The server's field errors bind to their inputs and the rest of the form keeps its state
 * (frontend.md §4). The dialog cannot be dismissed while the request is in flight (frontend.md §7).
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Stack from "@mui/material/Stack";
import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { ErrorSurface } from "../api/ErrorPanel";
import { presentApiError, inputErrorProps } from "../api/errors";
import { newIntentKey } from "../api/idempotency";
import { UppercaseTextField } from "../input/UppercaseTextField";
import {
  createSupplier,
  duplicateSupplier,
  updateSupplier,
  type SupplierDetail,
  type SupplierDraft,
} from "./api";
import { EMPTY_DRAFT, draftFrom, validateDraft } from "./supplierRules";

export function SupplierFormDialog({
  open,
  detail,
  onClose,
  onSaved,
  onUseExisting,
  onRefresh,
}: {
  open: boolean;
  /** The record being edited; `null` opens the create form. */
  detail: SupplierDetail | null;
  onClose: () => void;
  onSaved: (supplier: SupplierDetail) => void;
  /** The existing supplier a duplicate names — the caller opens that supplier's page. */
  onUseExisting: (id: number) => void;
  /** Reloads the record a `409 version_conflict` says changed underneath. */
  onRefresh: () => void;
}) {
  const [draft, setDraft] = useState<SupplierDraft>(EMPTY_DRAFT);
  const [localErrors, setLocalErrors] = useState<Record<string, string>>({});
  const key = useRef<string | null>(null);

  const save = useMutation({
    mutationFn: () => {
      if (detail === null) {
        return createSupplier(draft, key.current ?? newIntentKey());
      }
      return updateSupplier(detail.id, draft, detail.version);
    },
    onSuccess: (saved) => {
      key.current = null;
      onSaved(saved);
    },
  });

  // A new opening is a new intent: seed from the record (or empty), and drop the last failure.
  useEffect(() => {
    if (open) {
      setDraft(detail === null ? EMPTY_DRAFT : draftFrom(detail));
      setLocalErrors({});
      key.current = detail === null ? newIntentKey() : null;
      save.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, detail?.id]);

  const presented = save.error ? presentApiError(save.error) : null;
  const duplicate = duplicateSupplier(save.error);
  const fields = presented?.surface === "fields" ? presented.fields : {};
  // Any refusal with a sentence is shown — including a `422` whose message is a business rule
  // with no field to bind (an archived name, a moved count).
  const general = presented !== null && presented.surface !== "login" ? presented : null;
  // The client's own checks and the server's field errors bind through the one helper (§4).
  const bound = { ...(presented ?? NO_FAILURE), fields: { ...fields, ...localErrors } };
  const bind = (name: string) => inputErrorProps(bound, name);

  function update(patch: Partial<SupplierDraft>): void {
    setDraft((current) => ({ ...current, ...patch }));
  }

  function submit(): void {
    const errors = validateDraft(draft);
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

  const title = detail === null ? "New supplier" : `Edit ${detail.name}`;

  return (
    <Dialog open={open} onClose={close} fullWidth maxWidth="sm" aria-labelledby="supplier-form-title">
      <DialogTitle id="supplier-form-title">{title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <UppercaseTextField
            name="name"
            label="Name"
            required
            value={draft.name}
            onValueChange={(value) => update({ name: value })}
            {...bind("name")}
            autoFocus
            fullWidth
            data-testid="supplier-name"
          />
          <UppercaseTextField
            name="contact_person"
            label="Contact person"
            value={draft.contact_person}
            onValueChange={(value) => update({ contact_person: value })}
            {...bind("contact_person")}
            fullWidth
            data-testid="supplier-contact"
          />
          <UppercaseTextField
            name="phone"
            label="Phone"
            value={draft.phone}
            onValueChange={(value) => update({ phone: value })}
            {...bind("phone")}
            fullWidth
            data-testid="supplier-phone"
          />
          <UppercaseTextField
            name="email"
            label="Email"
            type="email"
            value={draft.email}
            onValueChange={(value) => update({ email: value })}
            {...bind("email")}
            fullWidth
            data-testid="supplier-email"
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
            data-testid="supplier-address"
          />
          <UppercaseTextField
            name="notes"
            label="Notes"
            multiline
            minRows={2}
            value={draft.notes}
            onValueChange={(value) => update({ notes: value })}
            {...bind("notes")}
            fullWidth
            data-testid="supplier-notes"
          />
          {duplicate !== null ? (
            <Alert
              severity="warning"
              action={
                <Button
                  color="inherit"
                  size="small"
                  onClick={() => onUseExisting(duplicate.id)}
                  data-testid="supplier-use-existing"
                >
                  Use this supplier
                </Button>
              }
              data-testid="supplier-duplicate"
            >
              SUPPLIER ALREADY EXISTS — {duplicate.name} is already on file.
            </Alert>
          ) : null}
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
          disabled={save.isPending || duplicate !== null}
          data-testid="supplier-save"
        >
          {save.isPending ? "Saving…" : detail === null ? "Create supplier" : "Save"}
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
