/**
 * The Business tab (app-settings PRD §1; spec §5).
 *
 * Name and phone are required, email and website are validated when present, and the logo is
 * PNG/JPEG/WebP up to 5 MB — the service sniffs the bytes, so the screen's file picker hints the
 * three types and the refusal is still the API's sentence. The logo is replaced atomically and
 * can be removed; with none, the business name stands alone (never a broken placeholder).
 *
 * A save sends the version the tab loaded; a 409 is the API naming the manager who saved first.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Divider from "@mui/material/Divider";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { inputErrorProps, presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources, useResourceQuery } from "../api/query";
import type { Role } from "../auth/session";
import { UppercaseTextField } from "../input/UppercaseTextField";
import {
  fetchBusiness,
  removeLogo,
  updateBusiness,
  uploadLogo,
  type BusinessDraft,
  type BusinessSettings,
} from "./api";
import { canWriteTab } from "./settingsRules";
import { useShopSettings } from "./shopSettings";
import { useDirtyReport, useTabEdits } from "./useTabEdits";

/**
 * The seed's mark for a business field nobody has set yet (`app_settings.models.SEED_PHONE`).
 *
 * It is a *display* mark, not a value: a fresh install stores `phone = "—"` and the API returns it
 * as the number. Loading that into the field would let a Save persist it as the shop's phone, so
 * the form starts empty and the required rule asks for the real number (spec §1, §5).
 */
const SEED_NOT_SET = "—";

/**
 * The phone as the form holds it: the seed's "—" becomes empty; anything else is the operator's.
 */
export function phoneForForm(value: string): string {
  return value === SEED_NOT_SET ? "" : value;
}

function toDraft(record: BusinessSettings): BusinessDraft {
  return {
    business_name: record.business_name,
    // Only the phone carries the seed's mark. Email and website are nullable by design and are
    // sent as the operator sees them.
    phone: phoneForForm(record.phone),
    email: record.email ?? "",
    website: record.website ?? "",
  };
}

export function BusinessTab({
  role,
  onDirtyChange,
}: {
  role: Role | undefined;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const business = useResourceQuery("settingsBusiness", fetchBusiness);
  const record = business.data ?? null;
  const { draft, set, dirty, clear } = useTabEdits(record === null ? null : toDraft(record));
  useDirtyReport(dirty, onDirtyChange);

  const writable = canWriteTab(role, "business");
  const shop = useShopSettings();
  const [file, setFile] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement | null>(null);
  const [savedNote, setSavedNote] = useState<string | null>(null);

  const saveIntent = useIntentKey("app_settings.update");
  const logoIntent = useIntentKey("app_settings.set_logo");
  const removeIntent = useIntentKey("app_settings.remove_logo");

  const save = useMutation({
    mutationFn: () => {
      if (record === null || draft === null) {
        throw new Error("no record");
      }
      return updateBusiness(draft, record.version);
    },
    onSuccess: () => {
      saveIntent.end();
      clear();
      setSavedNote("Business info saved.");
      void invalidateResources(
        queryClient,
        "settingsBusiness",
        "shopSettings",
        "shopIdentity",
        "settingsFirstRun",
      );
    },
  });

  const upload = useMutation({
    mutationFn: (chosen: File) => uploadLogo(chosen, logoIntent.key()),
    onSuccess: () => {
      logoIntent.end();
      setFile(null);
      if (fileInput.current) {
        fileInput.current.value = "";
      }
      setSavedNote("Logo uploaded.");
      void invalidateResources(queryClient, "settingsBusiness", "shopSettings", "shopIdentity");
    },
  });

  const remove = useMutation({
    mutationFn: () => removeLogo(removeIntent.key()),
    onSuccess: () => {
      removeIntent.end();
      setSavedNote("Logo removed — the business name is shown on its own.");
      void invalidateResources(queryClient, "settingsBusiness", "shopSettings", "shopIdentity");
    },
  });

  const presented = save.error
    ? presentApiError(save.error)
    : upload.error
      ? presentApiError(upload.error)
      : remove.error
        ? presentApiError(remove.error)
        : null;
  const logoFieldError =
    presented?.surface === "fields" ? presented.fields.logo : undefined;

  if (record === null || draft === null) {
    return business.isPending ? (
      <Paper sx={{ p: 2 }}>
        <Skeleton height={200} />
      </Paper>
    ) : (
      <ErrorPanel error={business.error} onRetry={() => void business.refetch()} />
    );
  }

  return (
    <Paper sx={{ p: 2 }} data-testid="settings-tab-business">
      <Stack spacing={2}>
        <Stack spacing={0.5}>
          <Typography variant="h6" component="h2">
            Business info
          </Typography>
          <Typography variant="body2" color="text.secondary">
            The shop&apos;s own identity: printed on receipts and the close report, and shown on
            the sign-in card. The business name is the only name a document prints.
          </Typography>
        </Stack>

        {presented !== null && presented.surface !== "login" ? (
          <ErrorPanel error={save.error ?? upload.error ?? remove.error} />
        ) : null}
        {savedNote !== null ? (
          <Alert severity="success" role="status" data-testid="settings-business-saved">
            {savedNote}
          </Alert>
        ) : null}

        <UppercaseTextField
          name="business_name"
          label="Business name"
          value={draft.business_name}
          onValueChange={(value) => {
            set("business_name", value);
            setSavedNote(null);
          }}
          disabled={!writable || save.isPending}
          error={inputErrorProps(presented ?? emptyPresentation, "business_name").error}
          helperText={inputErrorProps(presented ?? emptyPresentation, "business_name").helperText}
          data-testid="settings-business-name"
        />
        <UppercaseTextField
          name="phone"
          label="Phone"
          value={draft.phone}
          onValueChange={(value) => {
            set("phone", value);
            setSavedNote(null);
          }}
          disabled={!writable || save.isPending}
          error={inputErrorProps(presented ?? emptyPresentation, "phone").error}
          helperText={inputErrorProps(presented ?? emptyPresentation, "phone").helperText}
          data-testid="settings-business-phone"
        />
        <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
          <UppercaseTextField
            name="email"
            label="Email"
            value={draft.email}
            onValueChange={(value) => {
              set("email", value);
              setSavedNote(null);
            }}
            disabled={!writable || save.isPending}
            error={inputErrorProps(presented ?? emptyPresentation, "email").error}
            helperText={inputErrorProps(presented ?? emptyPresentation, "email").helperText}
            sx={{ flex: 1 }}
            data-testid="settings-business-email"
          />
          <UppercaseTextField
            name="website"
            label="Website"
            value={draft.website}
            onValueChange={(value) => {
              set("website", value);
              setSavedNote(null);
            }}
            disabled={!writable || save.isPending}
            error={inputErrorProps(presented ?? emptyPresentation, "website").error}
            helperText={inputErrorProps(presented ?? emptyPresentation, "website").helperText}
            sx={{ flex: 1 }}
            data-testid="settings-business-website"
          />
        </Stack>
        {record.website !== null && record.website !== "" ? (
          <Typography variant="body2">
            <a href={record.website} target="_blank" rel="noopener noreferrer">
              {record.website}
            </a>
          </Typography>
        ) : null}

        <Typography variant="body2" color="text.secondary" data-testid="settings-business-currency">
          Currency: {shop.data?.currency ?? "…"} — set on the Localisation tab.
        </Typography>

        <Divider />

        <Stack spacing={1} data-testid="settings-business-logo">
          <Typography variant="subtitle2">Logo</Typography>
          <Typography variant="body2" color="text.secondary">
            PNG, JPEG or WebP, 5 MB or smaller. With no logo the business name is shown alone.
          </Typography>
          {record.logo_url !== null ? (
            <Stack direction="row" spacing={2} sx={{ alignItems: "center" }}>
              <img
                src={record.logo_url}
                alt="Business logo"
                style={{ maxHeight: 64, maxWidth: 180, objectFit: "contain" }}
                data-testid="settings-business-logo-image"
              />
              {writable ? (
                <Button
                  size="small"
                  color="error"
                  onClick={() => {
                    setSavedNote(null);
                    remove.mutate();
                  }}
                  disabled={remove.isPending}
                  data-testid="settings-business-logo-remove"
                >
                  Remove logo
                </Button>
              ) : null}
            </Stack>
          ) : (
            <Typography variant="body2" data-testid="settings-business-logo-none">
              No logo uploaded.
            </Typography>
          )}
          {writable ? (
            <Stack direction="row" spacing={2} sx={{ alignItems: "center" }}>
              <Button component="label" size="small" variant="outlined">
                Choose image
                <input
                  ref={fileInput}
                  type="file"
                  hidden
                  accept="image/png,image/jpeg,image/webp"
                  onChange={(event) => {
                    setFile(event.target.files?.[0] ?? null);
                    setSavedNote(null);
                  }}
                  data-testid="settings-business-logo-input"
                />
              </Button>
              <Typography variant="body2" color="text.secondary">
                {file === null ? "No file chosen" : file.name}
              </Typography>
              <Button
                size="small"
                variant="contained"
                disabled={file === null || upload.isPending}
                onClick={() => {
                  if (file !== null) {
                    upload.mutate(file);
                  }
                }}
                data-testid="settings-business-logo-upload"
              >
                Upload
              </Button>
            </Stack>
          ) : null}
          {logoFieldError !== undefined ? (
            <Alert severity="error" role="alert">
              {logoFieldError}
            </Alert>
          ) : null}
        </Stack>

        {writable ? (
          <Stack direction="row" spacing={1}>
            <Button
              variant="contained"
              onClick={() => save.mutate()}
              disabled={!dirty || save.isPending}
              data-testid="settings-business-save"
            >
              Save
            </Button>
            {dirty ? (
              <Button onClick={clear} disabled={save.isPending}>
                Discard
              </Button>
            ) : null}
          </Stack>
        ) : null}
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
