/**
 * Fixtures for the App Settings screens, shaped exactly as `app_settings.serializers` and the
 * close app's backup read emit them: money and percentages are 2dp strings, timestamps carry an
 * offset (or `Z`, which `formatShopDateTime` accepts), and every tab carries its `version`.
 */

import type { Page } from "../api/page";
import type {
  BackupDestination,
  BackupFile,
  BackupRun,
  BusinessSettings,
  Defaults,
  DenominationRow,
  FirstRun,
  InterfaceSettings,
  LocalisationOptions,
  LocalisationSettings,
  RestoreStatus,
  SecuritySettings,
  TaxCategoryRow,
} from "../settings/api";

export function page<T>(rows: T[], overrides: Partial<Page<T>> = {}): Page<T> {
  const count = overrides.count ?? rows.length;
  const pageSize = overrides.page_size ?? 25;
  return {
    count,
    page: overrides.page ?? 1,
    page_size: pageSize,
    pages: overrides.pages ?? Math.max(Math.ceil(count / pageSize), 1),
    results: rows,
  };
}

export const BUSINESS: BusinessSettings = {
  business_name: "MY STORE",
  phone: "—",
  email: null,
  website: null,
  logo_url: null,
  version: 3,
};

export const LOCALISATION: LocalisationSettings = {
  timezone: "Pacific/Pohnpei",
  currency: "USD",
  frozen: false,
  frozen_at: null,
  frozen_reference: null,
  version: 4,
};

/** The PRD's own sentence, as `freeze_reference()` builds it. */
export const FROZEN_REFERENCE =
  "Localisation is locked: session S-000001 was closed on 6 Dec. Changing the timezone or " +
  "currency now would reinterpret every past report.";

export const FROZEN_LOCALISATION: LocalisationSettings = {
  ...LOCALISATION,
  frozen: true,
  frozen_at: "2026-12-06T18:00:00+11:00",
  frozen_reference: FROZEN_REFERENCE,
  version: 9,
};

export const LOCALISATION_OPTIONS: LocalisationOptions = {
  timezones: [
    { id: "Pacific/Pohnpei", label: "Pohnpei — Pacific/Pohnpei" },
    { id: "Pacific/Guam", label: "Guam — Pacific/Guam" },
  ],
  currencies: [
    { code: "USD", symbol: "$" },
    { code: "EUR", symbol: "€" },
  ],
};

export const TAX_CATEGORIES: TaxCategoryRow[] = [
  {
    id: 1,
    name: "STANDARD",
    is_archived: false,
    current_rate: "0.00",
    effective_from: "2025-12-01",
    rates: [
      {
        id: 11,
        rate: "0.00",
        effective_from: "2025-12-01",
        reason: "Seeded with the install.",
        created_by: null,
      },
    ],
  },
  {
    id: 2,
    name: "EXEMPT",
    is_archived: false,
    current_rate: "0.00",
    effective_from: "2025-12-01",
    rates: [
      {
        id: 12,
        rate: "0.00",
        effective_from: "2025-12-01",
        reason: "Seeded with the install.",
        created_by: null,
      },
    ],
  },
];

export const DEFAULTS: Defaults = {
  default_margin: "30.00",
  default_credit_limit: "100.00",
  version: 2,
};

export const INTERFACE: InterfaceSettings = {
  theme_default: "LIGHT",
  shortcuts: [
    {
      action: "focus_product_search",
      label: "Focus product search",
      combo: "F1",
      default: "F1",
      is_default: true,
    },
    {
      action: "complete_sale",
      label: "Complete sale",
      combo: "Ctrl+Enter",
      default: "Ctrl+Enter",
      is_default: true,
    },
  ],
  version: 6,
};

export const SECURITY: SecuritySettings = { idle_timeout_minutes: 15, version: 7 };

export const FIRST_RUN_DUE: FirstRun = {
  card_due: true,
  banner: true,
  completed_at: null,
  business_name: "MY STORE",
};

export const FIRST_RUN_DONE: FirstRun = {
  card_due: false,
  banner: false,
  completed_at: "2026-12-13T09:00:00+11:00",
  business_name: "ACME STORE",
};

/** One succeeded run, one fresh `RUNNING`, and one that was abandoned twenty minutes ago. */
export function backupRuns(): BackupRun[] {
  const now = Date.now();
  return [
    {
      id: 30,
      started_at: new Date(now - 20 * 60 * 1000).toISOString(),
      finished_at: null,
      status: "RUNNING",
      size_bytes: null,
      filename: "eixnpos-abandoned.dump",
      trigger_source: "SETTINGS",
      triggered_by_id: 2,
      triggered_by: "MARY MANAGER",
      error: null,
    },
    {
      id: 29,
      started_at: new Date(now - 60 * 1000).toISOString(),
      finished_at: null,
      status: "RUNNING",
      size_bytes: null,
      filename: "eixnpos-running.dump",
      trigger_source: "SETTINGS",
      triggered_by_id: 1,
      triggered_by: "ADA ADMIN",
      error: null,
    },
    {
      id: 28,
      started_at: "2026-12-13T08:00:00+11:00",
      finished_at: "2026-12-13T08:01:00+11:00",
      status: "SUCCEEDED",
      size_bytes: 2097152,
      filename: "eixnpos-20261213-080000.dump",
      trigger_source: "DASHBOARD",
      triggered_by_id: null,
      triggered_by: null,
      error: null,
    },
  ];
}

/** The export directory in force on a fresh install: the deployment's default, no stored row. */
export const BACKUP_DESTINATION: BackupDestination = {
  path: "/export",
  source: "DEFAULT",
  updated_at: null,
  updated_by: null,
};

/** The dumps the restore picks from, newest first — `close.services.backups.files()`. */
export const BACKUP_FILES: BackupFile[] = [
  {
    name: "eixnpos-20261214-220000.sql",
    size_bytes: 2_097_152,
    modified_at: "2026-12-14T22:00:00+11:00",
    sha256: "a".repeat(64),
  },
  {
    name: "eixnpos-20261213-220000.sql",
    size_bytes: 1_048_576,
    modified_at: "2026-12-13T22:00:00+11:00",
    sha256: "b".repeat(64),
  },
];

/** No restore has run on this install: the panel's empty outcome (`close.restore.status`). */
export const RESTORE_IDLE: RestoreStatus = {
  state: "IDLE",
  maintenance: false,
  filename: null,
  started_at: null,
  finished_at: null,
  safety_dump: null,
  sha256: null,
  size_bytes: null,
  actor: null,
  error: null,
  sale_count: null,
  last_sale_number: null,
};

export const DENOMINATIONS: DenominationRow[] = [
  {
    id: 1,
    value: "0.01",
    label: "1¢",
    kind: "COIN",
    display_order: 10,
    is_active: true,
    version: 1,
  },
  {
    id: 6,
    value: "1.00",
    label: "$1 coin",
    kind: "COIN",
    display_order: 60,
    is_active: true,
    version: 1,
  },
  {
    id: 7,
    value: "1.00",
    label: "$1",
    kind: "BILL",
    display_order: 110,
    is_active: true,
    version: 1,
  },
  {
    id: 100,
    value: "2.00",
    label: "$2",
    kind: "BILL",
    display_order: 120,
    is_active: false,
    version: 2,
  },
];
