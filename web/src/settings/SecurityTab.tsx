/**
 * The Security tab (app-settings PRD §5, §9; ADR 0012; spec §5).
 *
 * One setting: the idle window in whole minutes, 1–120. The absolute 12-hour limit is fixed and
 * deliberately not exposed — this screen says so rather than offering it.
 *
 * The idle timeout is configuration, not client behaviour: the SPA runs no timer. The server
 * re-applies the window on every request and ends the session when it lapses
 * (`users.middleware.SessionPolicyMiddleware`), so a closed laptop cannot keep a session alive.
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
import { fetchSecurity, updateSecurity } from "./api";
import { useDirtyReport, useTabEdits } from "./useTabEdits";

export function SecurityTab({ onDirtyChange }: { onDirtyChange: (dirty: boolean) => void }) {
  const queryClient = useQueryClient();
  const security = useResourceQuery("settingsSecurity", fetchSecurity);
  const record = security.data ?? null;
  const { draft, set, dirty, clear } = useTabEdits(
    record === null ? null : { idle_timeout_minutes: String(record.idle_timeout_minutes) },
  );
  useDirtyReport(dirty, onDirtyChange);

  const [reason, setReason] = useState("");
  const [savedNote, setSavedNote] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: () => {
      if (record === null || draft === null) {
        throw new Error("no record");
      }
      return updateSecurity(Number(draft.idle_timeout_minutes), record.version, reason);
    },
    onSuccess: () => {
      clear();
      setReason("");
      setSavedNote("Idle timeout saved.");
      void invalidateResources(queryClient, "settingsSecurity", "session");
    },
  });
  const presented = save.error ? presentApiError(save.error) : null;

  if (record === null || draft === null) {
    return security.isPending ? (
      <Paper sx={{ p: 2 }}>
        <Skeleton height={160} />
      </Paper>
    ) : (
      <ErrorPanel error={security.error} onRetry={() => void security.refetch()} />
    );
  }

  return (
    <Paper sx={{ p: 2 }} data-testid="settings-tab-security">
      <Stack spacing={2}>
        <Stack spacing={0.5}>
          <Typography variant="h6" component="h2">
            Security
          </Typography>
          <Typography variant="body2" color="text.secondary">
            How long a till may sit untouched before the server ends its session. The app itself
            runs no timer: the next request is what re-applies the window.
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
          label="Idle timeout (minutes)"
          value={draft.idle_timeout_minutes}
          onChange={(event) => {
            set("idle_timeout_minutes", event.target.value);
            setSavedNote(null);
          }}
          type="number"
          slotProps={{ htmlInput: { min: 1, max: 120, step: 1 } }}
          error={inputErrorProps(presented ?? emptyPresentation, "idle_timeout_minutes").error}
          helperText={
            inputErrorProps(presented ?? emptyPresentation, "idle_timeout_minutes").helperText ??
            "1 to 120 minutes. Never \"never\"."
          }
          sx={{ maxWidth: 260 }}
          data-testid="settings-security-idle"
        />
        <Typography variant="body2" color="text.secondary">
          The absolute 12-hour limit from sign-in is fixed; it is not configurable and not shown
          as a field.
        </Typography>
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
              : "Required; recorded on the settings history."
          }
          data-testid="settings-security-reason"
        />
        <Stack direction="row" spacing={1}>
          <Button
            variant="contained"
            onClick={() => save.mutate()}
            disabled={!dirty || save.isPending}
            data-testid="settings-security-save"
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
