/**
 * The Localisation tab (app-settings PRD §2, §2.3; spec §3, §4).
 *
 * Timezone and currency are server-authoritative lists: the screen renders the options the API
 * sends and never derives a zone from `Intl.supportedValuesOf` (PRD §2.1).
 *
 * Three states, and they are deliberately different shapes, not one disabled form:
 *  - **Frozen** — text, a lock icon and the PRD's explanation naming the session that closed;
 *    no inputs at all, for everyone including an admin (PRD §2.3).
 *  - **Manager, unfrozen** — the same text with the read-only reason; a manager reads the two
 *    values but only an admin changes them (PRD §4 note ³).
 *  - **Admin, unfrozen** — the two selects, a reason (required, PRD §9) and Save.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import MenuItem from "@mui/material/MenuItem";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { IconLock } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { invalidateResources, useResourceQuery } from "../api/query";
import type { Role } from "../auth/session";
import {
  fetchLocalisation,
  fetchLocalisationOptions,
  updateLocalisation,
  type LocalisationDraft,
  type LocalisationSettings,
} from "./api";
import { readOnlyReason } from "./settingsRules";
import { useDirtyReport, useTabEdits } from "./useTabEdits";

function toDraft(record: LocalisationSettings): LocalisationDraft {
  return { timezone: record.timezone, currency: record.currency };
}

export function LocalisationTab({
  role,
  onDirtyChange,
}: {
  role: Role | undefined;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const localisation = useResourceQuery("settingsLocalisation", fetchLocalisation);
  const options = useResourceQuery("settingsLocalisationOptions", fetchLocalisationOptions);
  const record = localisation.data ?? null;
  const { draft, set, dirty, clear } = useTabEdits(record === null ? null : toDraft(record));
  useDirtyReport(dirty, onDirtyChange);

  const [reason, setReason] = useState("");
  const [savedNote, setSavedNote] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: () => {
      if (record === null || draft === null) {
        throw new Error("no record");
      }
      return updateLocalisation(draft, record.version, reason);
    },
    onSuccess: () => {
      clear();
      setReason("");
      setSavedNote("Localisation saved.");
      void invalidateResources(queryClient, "settingsLocalisation", "shopSettings");
    },
  });

  const presented = save.error ? presentApiError(save.error) : null;

  if (record === null || draft === null) {
    return localisation.isPending ? (
      <Paper sx={{ p: 2 }}>
        <Skeleton height={160} />
      </Paper>
    ) : (
      <ErrorPanel error={localisation.error} onRetry={() => void localisation.refetch()} />
    );
  }

  const zoneLabel =
    options.data?.timezones.find((zone) => zone.id === record.timezone)?.label ?? record.timezone;
  const currency = options.data?.currencies.find((row) => row.code === record.currency);
  const currencyLabel =
    currency === undefined ? record.currency : `${currency.code} — ${currency.symbol}`;
  const readOnly = readOnlyReason(role, "localisation");

  return (
    <Paper sx={{ p: 2 }} data-testid="settings-tab-localisation">
      <Stack spacing={2}>
        <Stack spacing={0.5}>
          <Typography variant="h6" component="h2">
            Localisation
          </Typography>
          <Typography variant="body2" color="text.secondary">
            The two settings every date bucket and every amount depends on. One currency per
            install; there is no conversion.
          </Typography>
        </Stack>

        {record.frozen ? (
          <Stack
            direction="row"
            spacing={1.5}
            sx={{ alignItems: "flex-start", p: 2, border: 1, borderColor: "divider", borderRadius: 1 }}
            data-testid="settings-localisation-frozen"
          >
            <IconLock size={18} aria-hidden data-testid="settings-localisation-lock" />
            <Stack spacing={0.5}>
              <Typography variant="subtitle2">Localisation is locked</Typography>
              <Typography variant="body2" data-testid="settings-localisation-frozen-reason">
                {record.frozen_reference ??
                  "Localisation is locked: a session has been posted. Changing the timezone or currency now would reinterpret every past report."}
              </Typography>
              <Typography variant="body2" color="text.secondary">
                Correcting a mis-set zone after the freeze is an administrative data operation,
                not a settings edit; there is no button for it here.
              </Typography>
              <Typography variant="body2" data-testid="settings-localisation-values">
                Timezone: {zoneLabel}. Currency: {currencyLabel}.
              </Typography>
            </Stack>
          </Stack>
        ) : (
          <>
            {readOnly !== null ? (
              <Alert severity="info" data-testid="settings-localisation-read-only">
                {readOnly}
              </Alert>
            ) : null}
            {readOnly !== null ? (
              <Stack spacing={1} data-testid="settings-localisation-values">
                <Typography variant="body2">Timezone: {zoneLabel}</Typography>
                <Typography variant="body2">Currency: {currencyLabel}</Typography>
              </Stack>
            ) : (
              <>
                {presented !== null && presented.surface !== "login" ? (
                  <ErrorPanel error={save.error} />
                ) : null}
                {savedNote !== null ? (
                  <Alert severity="success" role="status">
                    {savedNote}
                  </Alert>
                ) : null}
                <TextField
                  select
                  label="Timezone"
                  value={draft.timezone}
                  onChange={(event) => {
                    set("timezone", event.target.value);
                    setSavedNote(null);
                  }}
                  disabled={options.isPending || save.isPending}
                  helperText="A canonical IANA zone from the server's list."
                  data-testid="settings-localisation-timezone"
                >
                  {(options.data?.timezones ?? []).map((zone) => (
                    <MenuItem key={zone.id} value={zone.id}>
                      {zone.label}
                    </MenuItem>
                  ))}
                </TextField>
                <TextField
                  select
                  label="Currency"
                  value={draft.currency}
                  onChange={(event) => {
                    set("currency", event.target.value);
                    setSavedNote(null);
                  }}
                  disabled={options.isPending || save.isPending}
                  data-testid="settings-localisation-currency"
                >
                  {(options.data?.currencies ?? []).map((row) => (
                    <MenuItem key={row.code} value={row.code}>
                      {row.code} — {row.symbol}
                    </MenuItem>
                  ))}
                </TextField>
                <TextField
                  label="Reason"
                  value={reason}
                  onChange={(event) => setReason(event.target.value)}
                  helperText={
                    presented?.surface === "fields"
                      ? (presented.fields.reason ?? "Required for a timezone or currency change.")
                      : "Required; recorded on the settings history with the old and new values."
                  }
                  error={presented?.surface === "fields" && presented.fields.reason !== undefined}
                  multiline
                  minRows={2}
                  data-testid="settings-localisation-reason"
                />
                <Stack direction="row" spacing={1}>
                  <Button
                    variant="contained"
                    onClick={() => save.mutate()}
                    disabled={!dirty || save.isPending}
                    data-testid="settings-localisation-save"
                  >
                    Save
                  </Button>
                  {dirty ? (
                    <Button onClick={clear} disabled={save.isPending}>
                      Discard
                    </Button>
                  ) : null}
                </Stack>
              </>
            )}
          </>
        )}
      </Stack>
    </Paper>
  );
}
