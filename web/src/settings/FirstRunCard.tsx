/**
 * The first-run Business info card and its banner (app-settings PRD §8; spec §5, §6).
 *
 * One card, one save, no steps and no tour. It is due while `first_run_completed_at` is null and
 * it never blocks the till; skipping stamps the timestamp, leaves every default alone and the
 * banner keeps showing until the business name is saved.
 *
 * A manager sees the timezone and currency prefilled from the server's current values but may not
 * write them (PRD §4's matrix is admin-write for Localisation), so the card renders them as text
 * for a manager and as selects for an admin. Saving composes the business save, the localisation
 * save when the actor may make it and the completion stamp: the card's own "saved" fact is the
 * stamp, because a business save alone does not complete the first run (spec §5's skip route is
 * the only writer of `first_run_completed_at`).
 *
 * The phone is required (PRD §1), and a fresh install's read carries the seed's "—" — a display
 * mark, not a number. The field therefore opens empty through `phoneForForm` (the Business tab's
 * rule, in `settingsRules`), so an untouched save is refused by the server's required rule rather
 * than persisting "—" as the shop's number (spec §1, §5).
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import MenuItem from "@mui/material/MenuItem";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { inputErrorProps, presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources, useResourceQuery } from "../api/query";
import type { Role } from "../auth/session";
import { UppercaseTextField } from "../input/UppercaseTextField";
import {
  fetchBusiness,
  fetchFirstRun,
  fetchLocalisation,
  fetchLocalisationOptions,
  skipFirstRun,
  updateBusiness,
  updateLocalisation,
} from "./api";
import { phoneForForm } from "./settingsRules";

export function FirstRunCard({ role }: { role: Role | undefined }) {
  const queryClient = useQueryClient();
  const firstRun = useResourceQuery("settingsFirstRun", fetchFirstRun);
  const business = useResourceQuery("settingsBusiness", fetchBusiness);
  const localisation = useResourceQuery("settingsLocalisation", fetchLocalisation);
  const options = useResourceQuery("settingsLocalisationOptions", fetchLocalisationOptions);

  const [name, setName] = useState<string | null>(null);
  const [phone, setPhone] = useState<string | null>(null);
  const [timezone, setTimezone] = useState<string | null>(null);
  const [currency, setCurrency] = useState<string | null>(null);
  const [savedNote, setSavedNote] = useState<string | null>(null);

  const businessIntent = useIntentKey("app_settings.update");
  const skipIntent = useIntentKey("app_settings.first_run_skip");

  const save = useMutation({
    mutationFn: async () => {
      if (business.data === undefined) {
        throw new Error("no business record");
      }
      const record = business.data;
      await updateBusiness(
        {
          business_name: name ?? record.business_name,
          // The seed's "—" is a mark, not a number: an untouched field goes up empty and the
          // server's required rule refuses it (one rule with the Business tab — `phoneForForm`).
          phone: phone ?? phoneForForm(record.phone),
          email: record.email ?? "",
          website: record.website ?? "",
        },
        record.version,
      );
      const local = localisation.data;
      if (
        role === "ADMIN" &&
        local !== undefined &&
        !local.frozen &&
        ((timezone !== null && timezone !== local.timezone) ||
          (currency !== null && currency !== local.currency))
      ) {
        await updateLocalisation(
          {
            timezone: timezone ?? local.timezone,
            currency: currency ?? local.currency,
          },
          local.version,
          "First-run business info.",
        );
      }
      return skipFirstRun(skipIntent.key());
    },
    onSuccess: () => {
      businessIntent.end();
      skipIntent.end();
      setSavedNote("Business info saved.");
      void invalidateResources(
        queryClient,
        "settingsFirstRun",
        "settingsBusiness",
        "settingsLocalisation",
        "shopSettings",
        "shopIdentity",
      );
    },
  });
  const skip = useMutation({
    mutationFn: () => skipFirstRun(skipIntent.key()),
    onSuccess: () => {
      skipIntent.end();
      void invalidateResources(queryClient, "settingsFirstRun");
    },
  });
  const presented = save.error
    ? presentApiError(save.error)
    : skip.error
      ? presentApiError(skip.error)
      : null;

  const due = firstRun.data?.card_due === true;
  if (!due) {
    return null;
  }

  const record = business.data;
  if (record === undefined) {
    return business.isLoading ? null : <ErrorPanel error={business.error} />;
  }

  const admin = role === "ADMIN";
  const local = localisation.data;
  const zoneLabel =
    options.data?.timezones.find((zone) => zone.id === (timezone ?? local?.timezone))?.label ??
    timezone ??
    local?.timezone ??
    "";
  const currencyCode = currency ?? local?.currency ?? "";
  const localisationFrozen = local?.frozen === true;

  return (
    <Paper sx={{ p: 2 }} data-testid="settings-first-run-card">
      <Stack spacing={2}>
        <Stack spacing={0.5}>
          <Typography variant="h6" component="h2">
            Business info
          </Typography>
          <Typography variant="body2" color="text.secondary">
            One card, one save. The name and phone are required; the timezone and currency are the
            shop&apos;s localisation and freeze after the first session is posted.
          </Typography>
        </Stack>

        {presented !== null && presented.surface !== "login" ? (
          <ErrorPanel error={save.error ?? skip.error} />
        ) : null}
        {savedNote !== null ? (
          <Alert severity="success" role="status" data-testid="settings-first-run-saved">
            {savedNote}
          </Alert>
        ) : null}

        <UppercaseTextField
          name="business_name"
          label="Business name"
          value={name ?? record.business_name}
          onValueChange={setName}
          data-testid="settings-first-run-name"
        />
        <UppercaseTextField
          name="phone"
          label="Phone"
          value={phone ?? phoneForForm(record.phone)}
          onValueChange={setPhone}
          {...(presented === null ? { error: false } : inputErrorProps(presented, "phone"))}
          data-testid="settings-first-run-phone"
        />
        {admin && local !== undefined && !localisationFrozen ? (
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <TextField
              select
              label="Timezone"
              value={timezone ?? local.timezone}
              onChange={(event) => setTimezone(event.target.value)}
              helperText="The zone every date bucket uses."
              sx={{ flex: 1 }}
              data-testid="settings-first-run-timezone"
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
              value={currencyCode}
              onChange={(event) => setCurrency(event.target.value)}
              helperText="One currency per install."
              sx={{ flex: 1 }}
              data-testid="settings-first-run-currency"
            >
              {(options.data?.currencies ?? []).map((row) => (
                <MenuItem key={row.code} value={row.code}>
                  {row.code} — {row.symbol}
                </MenuItem>
              ))}
            </TextField>
          </Stack>
        ) : (
          <Stack spacing={0.5} data-testid="settings-first-run-localisation-text">
            <Typography variant="body2">Timezone: {zoneLabel}</Typography>
            <Typography variant="body2">Currency: {currencyCode}</Typography>
            {localisationFrozen ? (
              <Typography variant="body2" color="text.secondary">
                Localisation is locked: a session has been posted, so these are text.
              </Typography>
            ) : null}
          </Stack>
        )}

        <Stack direction="row" spacing={1}>
          <Button
            variant="contained"
            onClick={() => save.mutate()}
            disabled={save.isPending || skip.isPending}
            data-testid="settings-first-run-save"
          >
            Save business info
          </Button>
          <Button
            onClick={() => skip.mutate()}
            disabled={skip.isPending || save.isPending}
            data-testid="settings-first-run-skip"
          >
            Skip for now
          </Button>
        </Stack>
      </Stack>
    </Paper>
  );
}
