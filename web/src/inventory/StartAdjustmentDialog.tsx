/**
 * The start-count dialog (inventory-adjustments PRD §1.1/§6, spec §8).
 *
 * Three choices and an optional note: what the sheet is seeded with, the default cause every new
 * line inherits, and the document note. Starting posts nothing — an `OPEN` sheet changes no stock
 * (ADR 0017) — and the sheet opens immediately behind the dialog, so a start is one submit and no
 * second navigation.
 *
 * A second start while one is open is the server's `409 open_adjustment_exists`, which names the
 * open sheet and carries its id; the dialog renders that sentence and a link to the sheet, because
 * the remedy is to cancel or resume that one (ADR 0025).
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Link as RouterLink, useNavigate } from "react-router";

import { presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources } from "../api/query";
import { UppercaseTextField } from "../input/UppercaseTextField";
import type { Category } from "./api";
import {
  CAUSE_OPTIONS,
  SCOPE_OPTIONS,
} from "./adjustmentRules";
import {
  openSheetIdFrom,
  startAdjustment,
  type CauseCode,
  type ScopeKind,
} from "./adjustmentsApi";

export function StartAdjustmentDialog({
  open,
  categories,
  onClose,
}: {
  open: boolean;
  categories: readonly Category[];
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const intent = useIntentKey("inventory.adjustment");
  const titleId = useId();

  // The PRD's own defaults: a count is a `COUNT ERROR` until the manager says otherwise, and an
  // empty sheet is the one seed that writes no lines the manager did not ask for (PRD §5, §6).
  const [scope, setScope] = useState<ScopeKind>("NONE");
  const [category, setCategory] = useState("");
  const [cause, setCause] = useState<CauseCode>("COUNT ERROR");
  const [note, setNote] = useState("");

  const start = useMutation({
    mutationFn: () =>
      startAdjustment(
        {
          scope:
            scope === "CATEGORY" && category !== ""
              ? { kind: scope, category_id: Number.parseInt(category, 10) }
              : { kind: scope },
          default_cause: cause,
          ...(note.trim() === "" ? {} : { note: note.trim() }),
        },
        intent.key(),
      ),
    onSuccess: (body) => {
      intent.end();
      void invalidateResources(queryClient, "adjustments", "adjustment");
      onClose();
      navigate(`/inventory/adjustments/${body.adjustment.id}`);
    },
  });

  const presented = start.error ? presentApiError(start.error) : null;
  const openSheetId = start.error ? openSheetIdFrom(start.error) : null;
  const fields = presented?.surface === "fields" ? presented.fields : {};
  const fieldError = (name: string): string | undefined => fields[name];

  function close(): void {
    if (start.isPending) {
      return;
    }
    intent.end();
    start.reset();
    setScope("NONE");
    setCategory("");
    setCause("COUNT ERROR");
    setNote("");
    onClose();
  }

  const conflict =
    presented !== null && presented.surface !== "fields" && presented.surface !== "login"
      ? presented
      : null;

  return (
    <Dialog
      open={open}
      onClose={close}
      maxWidth="sm"
      fullWidth
      aria-labelledby={titleId}
      data-testid="start-count-dialog"
    >
      <DialogTitle id={titleId}>Start a stock count</DialogTitle>
      <DialogContent>
        <DialogContentText sx={{ mb: 2 }}>
          A count sheet changes no stock. Anyone on the floor fills it in, and a manager posts it.
        </DialogContentText>

        {conflict === null ? null : (
          <Alert
            severity="warning"
            sx={{ mb: 2 }}
            data-testid="start-count-conflict"
            action={
              openSheetId === null ? undefined : (
                <Button
                  color="inherit"
                  size="small"
                  component={RouterLink}
                  to={`/inventory/adjustments/${openSheetId}`}
                  onClick={close}
                >
                  Open the count
                </Button>
              )
            }
          >
            {conflict.message}
          </Alert>
        )}

        <Stack spacing={2} sx={{ pt: 1 }}>
          <TextField
            select
            label="What to count"
            size="small"
            value={scope}
            onChange={(event) => setScope(event.target.value as ScopeKind)}
            error={Boolean(fieldError("scope"))}
            helperText={fieldError("scope") ?? "Products can be added while the sheet is open."}
            data-testid="start-scope"
          >
            {SCOPE_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>

          {scope === "CATEGORY" ? (
            <TextField
              select
              label="Category"
              size="small"
              value={category}
              onChange={(event) => setCategory(event.target.value)}
              error={Boolean(fieldError("scope_category"))}
              helperText={fieldError("scope_category") ?? "Only this category is seeded."}
              data-testid="start-category"
            >
              {categories.map((row) => (
                <MenuItem key={row.id} value={String(row.id)}>
                  {row.name}
                </MenuItem>
              ))}
            </TextField>
          ) : null}

          <TextField
            select
            label="Default cause"
            size="small"
            value={cause}
            onChange={(event) => setCause(event.target.value as CauseCode)}
            error={Boolean(fieldError("default_cause"))}
            helperText={
              fieldError("default_cause") ?? "Every new line inherits it and may override it."
            }
            data-testid="start-cause"
          >
            {CAUSE_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>

          <UppercaseTextField
            name="note"
            label="Note"
            size="small"
            value={note}
            onValueChange={setNote}
            slotProps={{ htmlInput: { maxLength: 500 } }}
            error={Boolean(fieldError("note"))}
            helperText={fieldError("note") ?? "Optional, up to 500 characters."}
            data-testid="start-note"
          />

          {presented?.surface === "fields" ? (
            <Alert severity="error" data-testid="start-count-error">
              {presented.message}
            </Alert>
          ) : null}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={start.isPending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={() => start.mutate()}
          disabled={start.isPending}
          data-testid="start-count-submit"
        >
          {start.isPending ? "Starting…" : "Start count"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
