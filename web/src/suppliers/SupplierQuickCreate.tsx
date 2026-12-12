/**
 * The **New supplier** dialog every calling form opens (suppliers spec §2, §7; PRD §2.3).
 *
 * Name only, no navigation: the dialog posts `POST /api/suppliers/quick`, hands the created
 * supplier back to the calling form, and closes — so the receive header keeps its rows and its
 * selection instead of unmounting behind a route change. A duplicate is the server's `409`
 * `supplier_exists`; the dialog offers **Use this supplier** with the id the refusal names, and
 * nothing is merged (spec §2).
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

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { newIntentKey } from "../api/idempotency";
import { UppercaseTextField } from "../input/UppercaseTextField";
import {
  duplicateSupplier,
  quickCreateSupplier,
  type SupplierOption,
} from "./api";

export function SupplierQuickCreate({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  /** The supplier to select in the calling form: a new one, or the existing row a duplicate named. */
  onCreated: (supplier: SupplierOption) => void;
}) {
  const [name, setName] = useState("");
  const [nameError, setNameError] = useState<string | undefined>(undefined);
  const key = useRef<string | null>(null);

  const create = useMutation({
    mutationFn: (text: string) => quickCreateSupplier(text, key.current ?? newIntentKey()),
    onSuccess: (answer) => {
      key.current = null;
      onCreated({ id: answer.supplier.id, name: answer.supplier.name });
      close();
    },
  });

  // A new dialog is a new intent: a fresh key, an empty field, no failure from last time.
  useEffect(() => {
    if (open) {
      key.current = newIntentKey();
      setName("");
      setNameError(undefined);
      create.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  function close(): void {
    key.current = null;
    onClose();
  }

  function submit(): void {
    const trimmed = name.trim();
    if (trimmed === "") {
      setNameError("Enter the supplier's name.");
      return;
    }
    setNameError(undefined);
    create.mutate(trimmed);
  }

  const presented = create.error ? presentApiError(create.error) : null;
  const duplicate = duplicateSupplier(create.error);

  return (
    <Dialog open={open} onClose={close} aria-labelledby="supplier-quick-title" fullWidth maxWidth="xs">
      <DialogTitle id="supplier-quick-title">New supplier</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <UppercaseTextField
            name="supplier-name"
            label="Supplier name"
            value={name}
            onValueChange={(next) => {
              setName(next);
              setNameError(undefined);
            }}
            error={Boolean(nameError)}
            helperText={nameError}
            autoFocus
            fullWidth
            data-testid="supplier-quick-name"
          />
          {presented && presented.surface !== "fields" ? <ErrorPanel error={create.error} /> : null}
          {createdMessage(duplicate) ? (
            <Alert
              severity="warning"
              action={
                duplicate ? (
                  <Button
                    color="inherit"
                    size="small"
                    onClick={() => {
                      onCreated(duplicate);
                      close();
                    }}
                    data-testid="supplier-use-existing"
                  >
                    Use this supplier
                  </Button>
                ) : undefined
              }
            >
              {createdMessage(duplicate)}
            </Alert>
          ) : null}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close}>Cancel</Button>
        <Button variant="contained" onClick={submit} disabled={create.isPending} data-testid="supplier-quick-save">
          Create supplier
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/**
 * The sentence a refused create shows. A duplicate names the row the client may select instead;
 * anything else is the §4 table's message, already rendered by `ErrorPanel`.
 */
function createdMessage(duplicate: SupplierOption | null): string | null {
  return duplicate ? `${duplicate.name} already exists.` : null;
}
