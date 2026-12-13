/**
 * The blind count sheet (inventory-adjustments PRD §1.2, §6, §8; spec §2, §3, §8).
 *
 * While the sheet is `OPEN` the payload carries **no** `expected_qty`, `difference_qty` or
 * `unit_cost` for any role (ADR 0024), and this screen neither computes nor hints at them: there is
 * no expected column, no difference, no on-hand figure in the product search, and nothing here
 * reads the three optional fields. Products are identified by name, SKU and category, and each row
 * shows what was counted, its cause and its note.
 *
 * Counting is open to every role (PRD "Users and permissions"): a row saves on `Enter` so walking
 * away loses nothing, and `Recount` is the explicit re-measure — it resets the line, which is the
 * only way a fresh expected figure is captured (decision A2).
 */

import Button from "@mui/material/Button";
import Box from "@mui/material/Box";
import Chip from "@mui/material/Chip";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import MenuItem from "@mui/material/MenuItem";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";

import { ErrorPanel, ErrorSurface } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { newIntentKey } from "../api/idempotency";
import { invalidateResources } from "../api/query";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { formatQuantity, isQuantityString, toQuantitySubmission } from "../quantity/quantity";
import { StockedProductSearch } from "./StockedProductSearch";
import { CAUSE_OPTIONS, causeLabel, coverageLabel } from "./adjustmentRules";
import {
  cancelAdjustment,
  countAdjustmentLine,
  resetAdjustmentLine,
  type AdjustmentDetail,
  type AdjustmentLine,
  type CauseCode,
} from "./adjustmentsApi";

/** The product the save will name; the search yields one, a seeded row can select itself. */
type Chosen = { id: number; sku: string; name: string };

export function OpenSheet({
  detail,
  staff,
  onPreview,
}: {
  detail: AdjustmentDetail;
  staff: boolean;
  onPreview: () => void;
}) {
  const adjustment = detail.adjustment;
  const queryClient = useQueryClient();
  const typeahead = useRef<HTMLDivElement | null>(null);
  const qtyRef = useRef<HTMLInputElement | null>(null);
  const cancelTitleId = useId();
  const recountTitleId = useId();

  const [item, setItem] = useState<Chosen | null>(null);
  const [qty, setQty] = useState("");
  const [cause, setCause] = useState<CauseCode>(adjustment.default_cause);
  const [note, setNote] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const [recount, setRecount] = useState<AdjustmentLine | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [cancelReason, setCancelReason] = useState("");

  // Once a product is chosen the one thing left to type is the quantity.
  useEffect(() => {
    if (item !== null) {
      qtyRef.current?.focus();
    }
  }, [item]);

  const save = useMutation({
    mutationFn: () =>
      countAdjustmentLine(adjustment.id, {
        product_id: item!.id,
        counted_qty: toQuantitySubmission(qty),
        cause_code: cause,
        ...(note.trim() === "" ? {} : { note: note.trim() }),
      }),
    onSuccess: () => {
      setItem(null);
      setQty("");
      setNote("");
      setLocalError(null);
      setCause(adjustment.default_cause);
      void invalidateResources(queryClient, "adjustment", "adjustments", "adjustmentPreview");
      typeahead.current?.focus();
    },
  });

  const reset = useMutation({
    mutationFn: (lineId: number) => resetAdjustmentLine(adjustment.id, lineId),
    onSuccess: () => {
      setRecount(null);
      void invalidateResources(queryClient, "adjustment", "adjustments", "adjustmentPreview");
    },
  });

  const cancel = useMutation({
    mutationFn: () => cancelAdjustment(adjustment.id, cancelReason, newIntentKey()),
    onSuccess: () => {
      setCancelling(false);
      setCancelReason("");
      void invalidateResources(queryClient, "adjustment", "adjustments");
    },
  });

  const presented = save.error ? presentApiError(save.error) : null;
  const fields = presented?.surface === "fields" ? presented.fields : {};
  const fieldError = (name: string): string | undefined => fields[name];
  const canSave = item !== null && qty.trim() !== "" && isQuantityString(qty) && !save.isPending;

  function submit(): void {
    if (item === null || save.isPending) {
      return;
    }
    if (!isQuantityString(qty)) {
      setLocalError("Enter a quantity with up to three decimals.");
      return;
    }
    setLocalError(null);
    save.mutate();
  }

  function beginLine(line: AdjustmentLine): void {
    setItem({ id: line.product_id, sku: line.sku, name: line.name });
    setQty(line.counted_qty === null ? "" : formatQuantity(line.counted_qty));
    setCause(line.cause_code ?? adjustment.default_cause);
    setNote(line.note ?? "");
    setLocalError(null);
  }

  return (
    <Stack spacing={2} data-testid="open-sheet">
      <Paper sx={{ p: 2 }}>
        <Stack
          direction={{ xs: "column", md: "row" }}
          spacing={2}
          sx={{ justifyContent: "space-between", alignItems: { md: "flex-start" } }}
        >
          <Stack spacing={0.5}>
            <Typography variant="h5" component="h2">
              Open stock count
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Started by {adjustment.started_by_name} · default cause {causeLabel(adjustment.default_cause)}
              {adjustment.note === null ? "" : ` · note: ${adjustment.note}`}
            </Typography>
            <Typography variant="body2" data-testid="coverage">
              {coverageLabel(adjustment.counted, adjustment.lines)}
            </Typography>
          </Stack>
          {staff ? (
            <Stack direction="row" spacing={1}>
              <Button variant="contained" onClick={onPreview} data-testid="open-preview">
                Preview count
              </Button>
              <Button color="error" onClick={() => setCancelling(true)} data-testid="cancel-count">
                Cancel count
              </Button>
            </Stack>
          ) : null}
        </Stack>
      </Paper>

      <Paper sx={{ p: 2 }} data-testid="count-form">
        <Stack spacing={2}>
          <Typography variant="h6" component="h3">
            Count a product
          </Typography>

          {item === null ? (
            <Box ref={typeahead}>
              <StockedProductSearch
                label="Find a product"
                showOnHand={false}
                onPick={(product) => {
                  setItem({ id: product.id, sku: product.sku, name: product.name });
                  setQty("");
                  setNote("");
                  setCause(adjustment.default_cause);
                  setLocalError(null);
                  save.reset();
                }}
              />
            </Box>
          ) : (
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Chip
                label={`${item.sku} ${item.name}`}
                onDelete={() => {
                  setItem(null);
                  setQty("");
                }}
                data-testid="count-product"
              />
            </Stack>
          )}

          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <TextField
              label="Counted quantity"
              size="small"
              type="text"
              inputMode="decimal"
              value={qty}
              inputRef={qtyRef}
              onChange={(event) => {
                setQty(event.target.value);
                setLocalError(null);
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  submit();
                }
              }}
              error={Boolean(localError ?? fieldError("counted_qty"))}
              helperText={localError ?? fieldError("counted_qty") ?? "Enter saves the row."}
              data-testid="count-qty"
            />
            <TextField
              select
              label="Cause"
              size="small"
              value={cause}
              onChange={(event) => setCause(event.target.value as CauseCode)}
              helperText={fieldError("cause_code") ?? "Defaults to the sheet's; a line may differ."}
              error={Boolean(fieldError("cause_code"))}
              sx={{ minWidth: 180 }}
              data-testid="count-cause"
            >
              {CAUSE_OPTIONS.map((option) => (
                <MenuItem key={option.value} value={option.value}>
                  {option.label}
                </MenuItem>
              ))}
            </TextField>
          </Stack>

          <UppercaseTextField
            name="note"
            label="Note"
            size="small"
            value={note}
            onValueChange={setNote}
            slotProps={{ htmlInput: { maxLength: 500 } }}
            error={Boolean(fieldError("note"))}
            helperText={fieldError("note") ?? "Optional detail a cause cannot carry."}
            data-testid="count-note"
          />

          {presented && presented.surface !== "fields" ? <ErrorPanel error={save.error} /> : null}
          {presented?.surface === "fields" ? <ErrorSurface presented={presented} /> : null}

          <Box>
            <Button
              variant="contained"
              onClick={submit}
              disabled={!canSave}
              data-testid="save-count"
            >
              {save.isPending ? "Saving…" : "Save row"}
            </Button>
          </Box>
        </Stack>
      </Paper>

      <Paper data-testid="sheet">
        <Table size="small" aria-label="Count sheet" sx={{ fontVariantNumeric: "tabular-nums" }}>
          <TableHead>
            <TableRow>
              <TableCell>Product</TableCell>
              <TableCell>Category</TableCell>
              <TableCell>Counted</TableCell>
              <TableCell>Cause</TableCell>
              <TableCell>Note</TableCell>
              <TableCell align="right">Actions</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {detail.lines.map((line) => {
              const counted = line.state === "COUNTED";
              return (
                <TableRow key={line.id} data-testid={`sheet-line-${line.id}`}>
                  <TableCell>
                    {line.name} · {line.sku}
                    {line.is_archived ? " (archived)" : ""}
                  </TableCell>
                  <TableCell>{line.category_name ?? "—"}</TableCell>
                  <TableCell data-testid={`line-counted-${line.id}`}>
                    {counted && line.counted_qty !== null ? formatQuantity(line.counted_qty) : "Not counted"}
                  </TableCell>
                  <TableCell data-testid={`line-cause-${line.id}`}>{causeLabel(line.cause_code)}</TableCell>
                  <TableCell data-testid={`line-note-${line.id}`}>{line.note ?? "—"}</TableCell>
                  <TableCell align="right">
                    <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end" }}>
                      <Button
                        size="small"
                        onClick={() => beginLine(line)}
                        data-testid={`count-line-${line.id}`}
                      >
                        {counted ? "Edit" : "Count"}
                      </Button>
                      {counted ? (
                        <Button
                          size="small"
                          color="warning"
                          onClick={() => setRecount(line)}
                          data-testid={`recount-${line.id}`}
                        >
                          Recount
                        </Button>
                      ) : null}
                    </Stack>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
        {detail.lines.length === 0 ? (
          <Typography variant="body2" color="text.secondary" sx={{ p: 3 }} data-testid="sheet-empty">
            This sheet was started empty. Search for a product above to count it.
          </Typography>
        ) : null}
      </Paper>

      <Dialog
        open={recount !== null}
        onClose={() => (reset.isPending ? undefined : setRecount(null))}
        aria-labelledby={recountTitleId}
        data-testid="recount-dialog"
      >
        <DialogTitle id={recountTitleId}>Recount {recount?.name}?</DialogTitle>
        <DialogContent>
          <DialogContentText>
            This clears the counted figure so the next count measures the shelf again. Nothing is
            posted either way.
          </DialogContentText>
          {reset.error ? <ErrorPanel error={reset.error} /> : null}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setRecount(null)} disabled={reset.isPending}>
            Keep the count
          </Button>
          <Button
            variant="contained"
            onClick={() => (recount === null ? undefined : reset.mutate(recount.id))}
            disabled={reset.isPending}
            data-testid="recount-confirm"
          >
            {reset.isPending ? "Clearing…" : "Clear and recount"}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog
        open={cancelling}
        onClose={() => (cancel.isPending ? undefined : setCancelling(false))}
        aria-labelledby={cancelTitleId}
        data-testid="cancel-count-dialog"
      >
        <DialogTitle id={cancelTitleId}>Cancel this count?</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ mb: 2 }}>
            A cancelled sheet posts nothing and is final. Its lines are kept in the history, and it
            never consumes an adjustment number.
          </DialogContentText>
          <UppercaseTextField
            name="cancel-reason"
            label="Reason"
            size="small"
            fullWidth
            value={cancelReason}
            onValueChange={setCancelReason}
            slotProps={{ htmlInput: { maxLength: 500 } }}
            helperText="Optional."
            data-testid="cancel-reason"
          />
          {cancel.error ? <ErrorPanel error={cancel.error} /> : null}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setCancelling(false)} disabled={cancel.isPending}>
            Keep it open
          </Button>
          <Button
            color="error"
            variant="contained"
            onClick={() => cancel.mutate()}
            disabled={cancel.isPending}
            data-testid="cancel-count-confirm"
          >
            {cancel.isPending ? "Cancelling…" : "Cancel the count"}
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
