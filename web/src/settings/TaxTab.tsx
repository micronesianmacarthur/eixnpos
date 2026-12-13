/**
 * The Tax tab (app-settings PRD §3, §9; spec §5).
 *
 * Categories are rate bands; a rate change is a **new version effective today**, never an
 * in-place edit, so the tab renders each band's history by `effective_from` and the admin form
 * offers no date at all. A manager reads the tab (the bands and their history are the point) and
 * gets no write controls.
 *
 * Archiving a band warns with the number of active products that use it. That number is *not* a
 * settings aggregate: it is the inventory list's pagination total for this category
 * (`GET /api/products?tax_category=…&status=active`), read when the warning opens, so the screen
 * counts nothing itself and can never disagree with the catalogue (PRD §3; spec §7).
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources, useResourceQuery } from "../api/query";
import type { Role } from "../auth/session";
import {
  addTaxRate,
  archiveTaxCategory,
  createTaxCategory,
  fetchTaxCategories,
  fetchTaxCategoryProductCount,
  type TaxCategoryRow,
  type TaxRateRow,
} from "./api";
import { canWriteTab, rateCell } from "./settingsRules";
import { useDirtyReport } from "./useTabEdits";

type DialogState =
  | { mode: "category" }
  | { mode: "rate"; category: TaxCategoryRow }
  | { mode: "archive"; category: TaxCategoryRow }
  | null;

export function TaxTab({
  role,
  onDirtyChange,
}: {
  role: Role | undefined;
  onDirtyChange: (dirty: boolean) => void;
}) {
  // The tab has no draft of its own — every write is a dialog that commits on its own — so it is
  // never dirty and switching away needs no prompt.
  useDirtyReport(false, onDirtyChange);

  const queryClient = useQueryClient();
  const categories = useResourceQuery("settingsTax", fetchTaxCategories);
  const [dialog, setDialog] = useState<DialogState>(null);
  const [savedNote, setSavedNote] = useState<string | null>(null);
  const writable = canWriteTab(role, "tax");

  const intent = useIntentKey("app_settings.tax");
  const write = useMutation<TaxCategoryRow | TaxRateRow, Error, TaxConfirm>({
    mutationFn: (input) => {
      if (input.mode === "category") {
        return createTaxCategory(input.name, input.reason, intent.key());
      }
      if (input.mode === "rate") {
        return addTaxRate(input.categoryId, input.rate, input.reason, intent.key());
      }
      return archiveTaxCategory(input.categoryId, input.reason, intent.key());
    },
    onSuccess: (_result, input) => {
      intent.end();
      setDialog(null);
      setSavedNote(
        input.mode === "category"
          ? "Tax category created."
          : input.mode === "rate"
            ? "New rate version saved, effective today."
            : "Tax category archived.",
      );
      void invalidateResources(queryClient, "settingsTax");
    },
  });
  const presented = write.error ? presentApiError(write.error) : null;

  if (categories.data === undefined) {
    return categories.isPending ? (
      <Paper sx={{ p: 2 }}>
        <Skeleton height={180} />
      </Paper>
    ) : (
      <ErrorPanel error={categories.error} onRetry={() => void categories.refetch()} />
    );
  }

  const rows = categories.data.results;

  return (
    <Paper sx={{ p: 2 }} data-testid="settings-tab-tax">
      <Stack spacing={2}>
        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={1}
          sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
        >
          <Stack spacing={0.5}>
            <Typography variant="h6" component="h2">
              Tax
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Rate bands products reference. A change adds a new version effective today; a posted
              sale keeps the rate it snapshotted.
            </Typography>
          </Stack>
          {writable ? (
            <Button
              variant="contained"
              size="small"
              onClick={() => setDialog({ mode: "category" })}
              data-testid="settings-tax-new-category"
            >
              New category
            </Button>
          ) : null}
        </Stack>

        {!writable ? (
          <Alert severity="info" data-testid="settings-tax-read-only">
            A manager reads the tax bands and their rate history; only an admin changes them.
          </Alert>
        ) : null}
        {savedNote !== null ? (
          <Alert severity="success" role="status" data-testid="settings-tax-saved">
            {savedNote}
          </Alert>
        ) : null}
        {presented !== null && presented.surface !== "login" ? (
          <ErrorPanel error={write.error} />
        ) : null}

        <Table size="small" aria-label="Tax categories" data-testid="settings-tax-categories">
          <TableHead>
            <TableRow>
              <TableCell>Category</TableCell>
              <TableCell align="right">Rate in force</TableCell>
              <TableCell>Effective from</TableCell>
              <TableCell>Status</TableCell>
              <TableCell>Rate history</TableCell>
              {writable ? <TableCell align="right">Actions</TableCell> : null}
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={row.id} hover data-testid={`settings-tax-row-${row.id}`}>
                <TableCell>{row.name}</TableCell>
                <TableCell align="right" data-testid={`settings-tax-rate-${row.id}`}>
                  {rateCell(row.current_rate)}
                </TableCell>
                <TableCell>{row.effective_from ?? "—"}</TableCell>
                <TableCell>
                  <Chip
                    size="small"
                    variant={row.is_archived ? "outlined" : "filled"}
                    label={row.is_archived ? "Archived" : "Active"}
                  />
                </TableCell>
                <TableCell>
                  {row.rates.length === 0 ? (
                    <Typography variant="body2" color="text.secondary">
                      No rate versions.
                    </Typography>
                  ) : (
                    <Stack spacing={0.25} data-testid={`settings-tax-history-${row.id}`}>
                      {row.rates.map((rate) => (
                        <Typography variant="body2" key={rate.id}>
                          {rate.rate}% from {rate.effective_from}
                          {rate.reason === null ? "" : ` — ${rate.reason}`}
                        </Typography>
                      ))}
                    </Stack>
                  )}
                </TableCell>
                {writable ? (
                  <TableCell align="right">
                    <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end" }}>
                      <Button
                        size="small"
                        disabled={row.is_archived}
                        onClick={() => setDialog({ mode: "rate", category: row })}
                        data-testid={`settings-tax-add-rate-${row.id}`}
                      >
                        New rate
                      </Button>
                      <Button
                        size="small"
                        color="error"
                        disabled={row.is_archived}
                        onClick={() => setDialog({ mode: "archive", category: row })}
                        data-testid={`settings-tax-archive-${row.id}`}
                      >
                        Archive
                      </Button>
                    </Stack>
                  </TableCell>
                ) : null}
              </TableRow>
            ))}
          </TableBody>
        </Table>

        {dialog !== null ? (
          <TaxDialog
            state={dialog}
            pending={write.isPending}
            error={presented}
            onClose={() => {
              write.reset();
              setDialog(null);
            }}
            onConfirm={(input) => write.mutate(input)}
          />
        ) : null}
      </Stack>
    </Paper>
  );
}

type TaxConfirm =
  | { mode: "category"; name: string; reason: string }
  | { mode: "rate"; categoryId: number; rate: string; reason: string }
  | { mode: "archive"; categoryId: number; reason: string };

function TaxDialog({
  state,
  pending,
  error,
  onConfirm,
  onClose,
}: {
  state: Exclude<DialogState, null>;
  pending: boolean;
  error: ReturnType<typeof presentApiError> | null;
  onConfirm: (input: TaxConfirm) => void;
  onClose: () => void;
}) {
  const titleId = useId();
  const [name, setName] = useState("");
  const [rate, setRate] = useState("");
  const [reason, setReason] = useState("");
  const [touched, setTouched] = useState(false);

  // The archive warning's count is the inventory read, not a settings field (PRD §3).
  const count = useResourceQuery(
    "products",
    () => fetchTaxCategoryProductCount(state.mode === "archive" ? state.category.id : 0),
    state.mode === "archive"
      ? { tax_category: state.category.id, status: "active", page_size: 1 }
      : { tax_category: 0 },
    { enabled: state.mode === "archive" },
  );

  const fieldErrors = error?.surface === "fields" ? error.fields : {};
  const generalError =
    error !== null && error.surface !== "login" && error.surface !== "fields"
      ? error.message
      : null;
  const title =
    state.mode === "category"
      ? "New tax category"
      : state.mode === "rate"
        ? `New rate — ${state.category.name}`
        : `Archive ${state.category.name}`;

  function confirm(): void {
    setTouched(true);
    if (reason.trim() === "") {
      return;
    }
    if (state.mode === "category") {
      if (name.trim() === "") {
        return;
      }
      onConfirm({ mode: "category", name: name.trim(), reason: reason.trim() });
    } else if (state.mode === "rate") {
      if (rate.trim() === "") {
        return;
      }
      onConfirm({ mode: "rate", categoryId: state.category.id, rate: rate.trim(), reason: reason.trim() });
    } else {
      onConfirm({ mode: "archive", categoryId: state.category.id, reason: reason.trim() });
    }
  }

  return (
    <Dialog
      open
      onClose={() => {
        if (!pending) {
          onClose();
        }
      }}
      maxWidth="sm"
      fullWidth
      aria-labelledby={titleId}
      data-testid={`settings-tax-${state.mode}-dialog`}
    >
      <DialogTitle id={titleId}>{title}</DialogTitle>
      <DialogContent>
        {state.mode === "archive" ? (
          <DialogContentText sx={{ mb: 2 }} data-testid="settings-tax-archive-warning">
            {count.data === undefined
              ? "Counting the active products that use this category…"
              : `${count.data} active ${count.data === 1 ? "product uses" : "products use"} this ` +
                "category. They keep working after it is archived, and posted sales keep the " +
                "rate they snapped."}
          </DialogContentText>
        ) : null}
        {state.mode === "rate" ? (
          <DialogContentText sx={{ mb: 2 }}>
            The new rate takes effect today. A past rate is never edited or back-dated.
          </DialogContentText>
        ) : null}
        {generalError !== null ? (
          <Alert severity="error" role="alert" sx={{ mb: 2 }}>
            {generalError}
          </Alert>
        ) : null}
        {state.mode === "category" ? (
          <TextField
            label="Category name"
            value={name}
            onChange={(event) => setName(event.target.value.toUpperCase())}
            error={touched && name.trim() === ""}
            helperText={
              (touched && name.trim() === "" ? "Enter a category name." : undefined) ??
              fieldErrors.name ??
              "Stored uppercased; the first rate is a separate change."
            }
            fullWidth
            sx={{ mb: 2 }}
            data-testid="settings-tax-name"
          />
        ) : null}
        {state.mode === "rate" ? (
          <TextField
            label="Rate (%)"
            value={rate}
            onChange={(event) => setRate(event.target.value)}
            error={touched && rate.trim() === ""}
            helperText={
              (touched && rate.trim() === "" ? "Enter a rate between 0 and 100." : undefined) ??
              fieldErrors.rate ??
              "A percentage, up to 2 decimals."
            }
            inputMode="decimal"
            fullWidth
            sx={{ mb: 2 }}
            data-testid="settings-tax-rate-input"
          />
        ) : null}
        <TextField
          label="Reason"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          error={touched && reason.trim() === ""}
          helperText={
            (touched && reason.trim() === "" ? "A reason is required for this change." : undefined) ??
            fieldErrors.reason ??
            "Recorded on the settings history."
          }
          fullWidth
          multiline
          minRows={2}
          data-testid="settings-tax-reason"
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={pending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          color={state.mode === "archive" ? "error" : "primary"}
          onClick={confirm}
          disabled={pending}
          data-testid="settings-tax-confirm"
        >
          {state.mode === "category" ? "Create" : state.mode === "rate" ? "Add rate" : "Archive"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
