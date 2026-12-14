/**
 * The **+ Category** dialog a receive line opens (inventory spec §8, §9; PRD §1.6).
 *
 * Name only, no navigation, the same shape as the suppliers slice's `SupplierQuickCreate`: the
 * dialog posts `POST /api/categories`, hands the created category back to the calling line and
 * closes — so the receive header, the product search and every other row keep their state. A
 * duplicate is the server's `409` `category_exists`; the dialog names the existing category and
 * offers **Use this category** with the id the refusal carries, and nothing is merged (PRD §1.6).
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
import { createCategory, duplicateCategory, type CategoryOption } from "./api";

export function CategoryQuickCreate({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  /** The category to select on the calling line: a new one, or the existing row a duplicate named. */
  onCreated: (category: CategoryOption) => void;
}) {
  const [name, setName] = useState("");
  const [nameError, setNameError] = useState<string | undefined>(undefined);
  const key = useRef<string | null>(null);

  const create = useMutation({
    mutationFn: (text: string) => createCategory(text, key.current ?? newIntentKey()),
    onSuccess: (category) => {
      key.current = null;
      onCreated({ id: category.id, name: category.name });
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

  /** The backdrop and `Esc` dismiss; a request in flight is not a moment to lose the dialog. */
  function dismiss(): void {
    if (create.isPending) {
      return;
    }
    close();
  }

  function close(): void {
    key.current = null;
    onClose();
  }

  function submit(): void {
    const trimmed = name.trim();
    if (trimmed === "") {
      setNameError("Enter the category's name.");
      return;
    }
    setNameError(undefined);
    create.mutate(trimmed);
  }

  const presented = create.error ? presentApiError(create.error) : null;
  const duplicate = duplicateCategory(create.error);
  // A `422`/`400` names the field it is about; the message stays bound to the name input.
  const fieldError = presented?.surface === "fields" ? presented.fields.name : undefined;
  const helper = nameError ?? fieldError;

  return (
    <Dialog
      open={open}
      onClose={dismiss}
      aria-labelledby="category-quick-title"
      fullWidth
      maxWidth="xs"
    >
      <DialogTitle id="category-quick-title">New category</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <UppercaseTextField
            name="category"
            label="Category name"
            value={name}
            onValueChange={(next) => {
              setName(next);
              setNameError(undefined);
            }}
            error={Boolean(helper)}
            helperText={helper}
            autoFocus
            fullWidth
            data-testid="category-quick-name"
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
                    data-testid="category-use-existing"
                  >
                    Use this category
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
        <Button onClick={dismiss} disabled={create.isPending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={submit}
          disabled={create.isPending}
          data-testid="category-quick-save"
        >
          Create category
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/**
 * The sentence a refused create shows. A duplicate names the row the line may select instead;
 * anything else is the §4 table's message, already rendered by `ErrorPanel`.
 */
function createdMessage(duplicate: CategoryOption | null): string | null {
  return duplicate ? `${duplicate.name} already exists.` : null;
}
