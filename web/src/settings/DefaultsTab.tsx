/**
 * The Defaults tab (app-settings PRD §4, §9; spec §5).
 *
 * Two operational defaults that prefill other screens: the product margin Inventory offers as a
 * retail hint, and the credit limit a new customer profile starts from. Both are manager-editable,
 * both require a reason, and both are audited. The screen sends strings exactly as typed; the
 * server parses and bounds them (0–100 for the percentage, > 0 for the money).
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { inputErrorProps, presentApiError } from "../api/errors";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useMoney } from "../money/Money";
import { fetchDefaults, updateDefaults, type Defaults } from "./api";
import { useDirtyReport, useTabEdits } from "./useTabEdits";

type Draft = { default_margin: string; default_credit_limit: string };

function toDraft(record: Defaults): Draft {
  return {
    default_margin: record.default_margin,
    default_credit_limit: record.default_credit_limit,
  };
}

export function DefaultsTab({ onDirtyChange }: { onDirtyChange: (dirty: boolean) => void }) {
  const queryClient = useQueryClient();
  const defaults = useResourceQuery("settingsDefaults", fetchDefaults);
  const record = defaults.data ?? null;
  const { draft, set, dirty, clear } = useTabEdits(record === null ? null : toDraft(record));
  useDirtyReport(dirty, onDirtyChange);

  const [reason, setReason] = useState("");
  const [savedNote, setSavedNote] = useState<string | null>(null);
  const money = useMoney();

  const save = useMutation({
    mutationFn: () => {
      if (record === null || draft === null) {
        throw new Error("no record");
      }
      return updateDefaults(draft, record.version, reason);
    },
    onSuccess: () => {
      clear();
      setReason("");
      setSavedNote("Defaults saved.");
      void invalidateResources(queryClient, "settingsDefaults", "settingsTax");
    },
  });
  const presented = save.error ? presentApiError(save.error) : null;

  if (record === null || draft === null) {
    return defaults.isPending ? (
      <Paper sx={{ p: 2 }}>
        <Skeleton height={180} />
      </Paper>
    ) : (
      <ErrorPanel error={defaults.error} onRetry={() => void defaults.refetch()} />
    );
  }

  return (
    <Paper sx={{ p: 2 }} data-testid="settings-tab-defaults">
      <Stack spacing={2}>
        <Stack spacing={0.5}>
          <Typography variant="h6" component="h2">
            Defaults
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Prefilled values, never overrides: the margin suggests a retail price from cost, and
            the credit limit seeds a new customer&apos;s profile.
          </Typography>
        </Stack>

        {presented !== null && presented.surface !== "login" ? (
          <ErrorPanel error={save.error} />
        ) : null}
        {savedNote !== null ? (
          <Alert severity="success" role="status">
            {savedNote}
          </Alert>
        ) : null}

        <TextField
          label="Default margin (%)"
          value={draft.default_margin}
          onChange={(event) => {
            set("default_margin", event.target.value);
            setSavedNote(null);
          }}
          disabled={save.isPending}
          inputMode="decimal"
          error={inputErrorProps(presented ?? emptyPresentation, "default_margin").error}
          helperText={
            inputErrorProps(presented ?? emptyPresentation, "default_margin").helperText ??
            "0 to 100, up to 2 decimals. Inventory prefills a retail hint with it."
          }
          data-testid="settings-default-margin"
        />
        <TextField
          label="Default credit limit"
          value={draft.default_credit_limit}
          onChange={(event) => {
            set("default_credit_limit", event.target.value);
            setSavedNote(null);
          }}
          disabled={save.isPending}
          inputMode="decimal"
          error={inputErrorProps(presented ?? emptyPresentation, "default_credit_limit").error}
          helperText={
            inputErrorProps(presented ?? emptyPresentation, "default_credit_limit").helperText ??
            `Money, more than zero.${money.format === null ? "" : ` Saved value: ${money.format(record.default_credit_limit)}.`}`
          }
          data-testid="settings-default-credit-limit"
        />
        <TextField
          label="Reason"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          multiline
          minRows={2}
          error={presented?.surface === "fields" && presented.fields.reason !== undefined}
          helperText={
            presented?.surface === "fields"
              ? (presented.fields.reason ?? "A reason is required for this change.")
              : "Required; recorded on the settings history with the old and new values."
          }
          data-testid="settings-default-reason"
        />
        <Stack direction="row" spacing={1}>
          <Button
            variant="contained"
            onClick={() => save.mutate()}
            disabled={!dirty || save.isPending}
            data-testid="settings-default-save"
          >
            Save
          </Button>
          {dirty ? (
            <Button onClick={clear} disabled={save.isPending}>
              Discard
            </Button>
          ) : null}
        </Stack>
      </Stack>
    </Paper>
  );
}

/** A neutral presentation for a field when there is no error, so `inputErrorProps` has a shape. */
const emptyPresentation = {
  kind: "validation",
  surface: "fields",
  status: 0,
  code: "",
  message: "",
  fields: {},
  retryable: false,
  refreshable: false,
} as const;
