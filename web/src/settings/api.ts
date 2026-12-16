/**
 * The App Settings network contract, one function per tab (app-settings spec §5; PRD §4–§9).
 *
 * Every shape is what `app_settings.serializers` emits: money and percentages are 2dp **strings**
 * (frontend.md §5), timestamps carry the shop offset, and each tab carries the `version` its
 * form saves against. Nothing here derives a value the server owns — the timezone and currency
 * lists, the shortcut map and the effective rate all come from the API (PRD §Data).
 *
 * Backups are the one tab whose data another app owns: the list, the trigger, the verified export
 * and the download are `/api/backups` (`close` serves them), not `/api/settings/backups`.
 */

import { apiFetch } from "../api/client";
import type { Page } from "../api/page";

// ----------------------------------------------------------------------------------- business

export type BusinessSettings = {
  business_name: string;
  phone: string;
  email: string | null;
  website: string | null;
  logo_url: string | null;
  version: number;
};

export type BusinessDraft = {
  business_name: string;
  phone: string;
  email: string;
  website: string;
};

export function fetchBusiness(): Promise<BusinessSettings> {
  return apiFetch<BusinessSettings>("/settings/business");
}

export function updateBusiness(draft: BusinessDraft, version: number): Promise<BusinessSettings> {
  return apiFetch<BusinessSettings>("/settings/business", {
    method: "PATCH",
    body: { ...draft, version },
  });
}

/** `POST /api/settings/business/logo` — multipart; the service sniffs the bytes (spec §8 A4). */
export function uploadLogo(file: File, idempotencyKey: string): Promise<BusinessSettings> {
  const form = new FormData();
  form.append("logo", file);
  return apiFetch<BusinessSettings>("/settings/business/logo", {
    method: "POST",
    form,
    idempotencyKey,
  });
}

export function removeLogo(idempotencyKey: string): Promise<BusinessSettings> {
  return apiFetch<BusinessSettings>("/settings/business/logo", {
    method: "DELETE",
    idempotencyKey,
  });
}

// ------------------------------------------------------------------------------- localisation

export type LocalisationSettings = {
  timezone: string;
  currency: string;
  /** The first posted session's freeze; once true the tab is text for everyone (PRD §2.3). */
  frozen: boolean;
  frozen_at: string | null;
  /** The PRD's own sentence, naming the session and its close day. */
  frozen_reference: string | null;
  version: number;
};

export type LocalisationDraft = { timezone: string; currency: string };

export type LocalisationOptions = {
  timezones: { id: string; label: string }[];
  currencies: { code: string; symbol: string }[];
};

export function fetchLocalisation(): Promise<LocalisationSettings> {
  return apiFetch<LocalisationSettings>("/settings/localisation");
}

export function updateLocalisation(
  draft: LocalisationDraft,
  version: number,
  reason: string,
): Promise<LocalisationSettings> {
  return apiFetch<LocalisationSettings>("/settings/localisation", {
    method: "PATCH",
    body: { ...draft, version, reason },
  });
}

export function fetchLocalisationOptions(): Promise<LocalisationOptions> {
  return apiFetch<LocalisationOptions>("/settings/localisation/options");
}

// ---------------------------------------------------------------------------------------- tax

export type TaxRateRow = {
  id: number;
  rate: string;
  effective_from: string;
  reason: string | null;
  created_by: { id: number; display_name: string } | null;
};

export type TaxCategoryRow = {
  id: number;
  name: string;
  is_archived: boolean;
  /** `null` for a category created without a first rate version. */
  current_rate: string | null;
  effective_from: string | null;
  /** Newest first: one row per effective-from version (PRD §3). */
  rates: TaxRateRow[];
};

export type TaxDraft = { name: string; rate: string; reason: string };

export function fetchTaxCategories(): Promise<Page<TaxCategoryRow>> {
  return apiFetch<Page<TaxCategoryRow>>("/settings/tax/categories?page_size=100");
}

export function createTaxCategory(
  name: string,
  reason: string,
  idempotencyKey: string,
): Promise<TaxCategoryRow> {
  return apiFetch<TaxCategoryRow>("/settings/tax/categories", {
    method: "POST",
    body: { name, reason },
    idempotencyKey,
  });
}

/** A new rate version effective today; the screen cannot send an effective date (PRD §3). */
export function addTaxRate(
  categoryId: number,
  rate: string,
  reason: string,
  idempotencyKey: string,
): Promise<TaxRateRow> {
  return apiFetch<TaxRateRow>(`/settings/tax/categories/${categoryId}/rates`, {
    method: "POST",
    body: { rate, reason },
    idempotencyKey,
  });
}

export function archiveTaxCategory(
  categoryId: number,
  reason: string,
  idempotencyKey: string,
): Promise<TaxCategoryRow> {
  return apiFetch<TaxCategoryRow>(`/settings/tax/categories/${categoryId}/archive`, {
    method: "POST",
    body: { reason },
    idempotencyKey,
  });
}

/**
 * The archive warning's count, read from the inventory list the manager already has.
 *
 * `count` is the server's pagination total over active products in this category, so the screen
 * counts nothing itself and the number is the same one the catalogue would show (app-settings
 * PRD §3; `app_settings.services` keeps no product aggregate).
 */
export async function fetchTaxCategoryProductCount(categoryId: number): Promise<number> {
  const page = await apiFetch<Page<{ id: number }>>(
    `/products?tax_category=${categoryId}&status=active&page_size=1`,
  );
  return page.count;
}

// ----------------------------------------------------------------------------------- defaults

export type Defaults = {
  default_margin: string;
  default_credit_limit: string;
  version: number;
};

export function fetchDefaults(): Promise<Defaults> {
  return apiFetch<Defaults>("/settings/defaults");
}

export function updateDefaults(
  draft: { default_margin: string; default_credit_limit: string },
  version: number,
  reason: string,
): Promise<Defaults> {
  return apiFetch<Defaults>("/settings/defaults", {
    method: "PATCH",
    body: { ...draft, version, reason },
  });
}

// ---------------------------------------------------------------------------------- interface

export type ShortcutRow = {
  action: string;
  label: string;
  combo: string;
  default: string;
  is_default: boolean;
};

export type InterfaceSettings = {
  theme_default: "LIGHT" | "DARK";
  shortcuts: ShortcutRow[];
  version: number;
};

export function fetchInterface(): Promise<InterfaceSettings> {
  return apiFetch<InterfaceSettings>("/settings/interface");
}

export function updateInterface(
  payload: { theme_default?: "LIGHT" | "DARK"; shortcuts?: { action: string; combo: string }[] },
  version: number,
): Promise<InterfaceSettings> {
  return apiFetch<InterfaceSettings>("/settings/interface", {
    method: "PATCH",
    body: { ...payload, version },
  });
}

/** One action back to its code default, or the whole map when `action` is omitted (PRD §5). */
export function resetShortcuts(action?: string): Promise<InterfaceSettings> {
  return apiFetch<InterfaceSettings>("/settings/interface/reset", {
    method: "POST",
    body: action === undefined ? {} : { action },
  });
}

// ----------------------------------------------------------------------------------- security

export type SecuritySettings = { idle_timeout_minutes: number; version: number };

export function fetchSecurity(): Promise<SecuritySettings> {
  return apiFetch<SecuritySettings>("/settings/security");
}

export function updateSecurity(
  idleTimeoutMinutes: number,
  version: number,
  reason: string,
): Promise<SecuritySettings> {
  return apiFetch<SecuritySettings>("/settings/security", {
    method: "PATCH",
    body: { idle_timeout_minutes: idleTimeoutMinutes, version, reason },
  });
}

// ------------------------------------------------------------------------------------ backups

export type BackupRun = {
  id: number;
  started_at: string;
  finished_at: string | null;
  status: "RUNNING" | "SUCCEEDED" | "FAILED" | string;
  size_bytes: number | null;
  filename: string;
  trigger_source: "CLOSE" | "DASHBOARD" | "SETTINGS" | string;
  triggered_by_id: number | null;
  triggered_by: string | null;
  error: string | null;
};

export type BackupExport = {
  run_id: number;
  filename: string;
  size_bytes: number;
  sha256: string;
};

export function fetchBackups(page = 1): Promise<Page<BackupRun>> {
  return apiFetch<Page<BackupRun>>(`/backups?page=${page}&page_size=50`);
}

/** `POST /api/backups` — open to every role; the tab's own trigger names its surface (PRD §6.2). */
export function triggerBackup(idempotencyKey: string): Promise<BackupRun> {
  return apiFetch<BackupRun>("/backups", {
    method: "POST",
    body: { source: "SETTINGS" },
    idempotencyKey,
  });
}

/** `POST /api/backups/{run}/export` — re-read and hashed before it reports success (PRD §6.3). */
export function exportBackup(runId: number, idempotencyKey: string): Promise<BackupExport> {
  return apiFetch<BackupExport>(`/backups/${runId}/export`, {
    method: "POST",
    body: {},
    idempotencyKey,
  });
}

/** The browser download's URL; the anchor navigates, so no `fetch` is involved (PRD §6.4). */
export function backupDownloadUrl(runId: number): string {
  return `/api/backups/${runId}/download`;
}

// ------------------------------------------------------------ the export directory (close §6)

export type BackupDestination = {
  /** The path in force, absolute, as the server will use it for the next run. */
  path: string;
  /** `DEFAULT` — the deployment's `BACKUP_EXPORT_DIR`; `STORED` — set from this panel. */
  source: "DEFAULT" | "STORED" | string;
  updated_at: string | null;
  updated_by: string | null;
};

export function fetchBackupDestination(): Promise<BackupDestination> {
  return apiFetch<BackupDestination>("/backups/destination");
}

/**
 * `PATCH /api/backups/destination` — admin only; the server tests the path before it saves it
 * (PRD §6.3). A refusal is `422` whose message is the sentence the run would have failed with,
 * so the screen shows the server's words rather than inventing its own.
 */
export function updateBackupDestination(path: string): Promise<BackupDestination> {
  return apiFetch<BackupDestination>("/backups/destination", {
    method: "PATCH",
    body: { path },
  });
}

// ------------------------------------------------------------------- the restore (close §6)

export type BackupFile = {
  /** The dump's plain file name inside the export directory in force. */
  name: string;
  size_bytes: number;
  /** Shop-offset ISO, so the screen never converts (frontend.md §5). */
  modified_at: string;
  /** The SHA-256 of the bytes on disk — what an operator compares with the off-box copy. */
  sha256: string;
};

export type RestoreStatus = {
  /** `IDLE` before the first restore, then `RUNNING`, `SUCCEEDED` or `FAILED`. */
  state: "IDLE" | "RUNNING" | "SUCCEEDED" | "FAILED" | string;
  /** The trading gate: on while a load runs **and after one fails** (ADR 0033 §5). */
  maintenance: boolean;
  filename: string | null;
  started_at: string | null;
  finished_at: string | null;
  /** The dump taken before the load — the way back when a load fails. */
  safety_dump: string | null;
  sha256: string | null;
  size_bytes: number | null;
  actor: string | null;
  error: string | null;
  /** The verified figures: the moment the shop returns to (null until a load succeeds). */
  sale_count: number | null;
  last_sale_number: number | null;
};

/** `GET /api/backups/files` — the dumps the restore may pick from, newest first (PRD §6.6). */
export function fetchBackupFiles(): Promise<{ files: BackupFile[] }> {
  return apiFetch<{ files: BackupFile[] }>("/backups/files");
}

/**
 * `GET /api/backups/restore/status` — the panel's poll (close spec §6).
 *
 * The one route that answers while the shop is in maintenance, and it answers without a session:
 * the restored database may no longer hold this admin's (`close.views`).
 */
export function fetchRestoreStatus(): Promise<RestoreStatus> {
  return apiFetch<RestoreStatus>("/backups/restore/status");
}

/**
 * `POST /api/backups/restore` — one dump, one typed confirmation, one request (ADR 0033).
 *
 * The request runs the restore and answers when the load has finished, so a refusal is the whole
 * outcome: `error.fields.safety_dump` names the way back when the load did not complete. An upload
 * travels as multipart (`confirm` beside the file); a listed dump as JSON.
 */
export function startRestore(input: {
  filename?: string;
  file?: File;
  confirm: string;
}): Promise<RestoreStatus> {
  if (input.file !== undefined) {
    const form = new FormData();
    form.append("upload", input.file);
    form.append("confirm", input.confirm);
    return apiFetch<RestoreStatus>("/backups/restore", { method: "POST", form });
  }
  return apiFetch<RestoreStatus>("/backups/restore", {
    method: "POST",
    body: { filename: input.filename, confirm: input.confirm },
  });
}

// ------------------------------------------------------------------------------- denominations

export type DenominationRow = {
  id: number;
  value: string;
  label: string;
  kind: "COIN" | "BILL";
  display_order: number;
  is_active: boolean;
  version: number;
};

export function fetchDenominations(): Promise<DenominationRow[]> {
  return apiFetch<DenominationRow[]>("/settings/denominations");
}

// ----------------------------------------------------------------------------------- first run

export type FirstRun = {
  card_due: boolean;
  banner: boolean;
  completed_at: string | null;
  business_name: string;
};

export function fetchFirstRun(): Promise<FirstRun> {
  return apiFetch<FirstRun>("/settings/first-run");
}

export function skipFirstRun(idempotencyKey: string): Promise<FirstRun> {
  return apiFetch<FirstRun>("/settings/first-run/skip", {
    method: "POST",
    body: {},
    idempotencyKey,
  });
}
