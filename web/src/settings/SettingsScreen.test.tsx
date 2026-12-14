import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiUrl, server } from "../test/msw";
import { manager, renderApp } from "../test/render";
import {
  BUSINESS,
  BACKUP_DESTINATION,
  DENOMINATIONS,
  FROZEN_LOCALISATION,
  FROZEN_REFERENCE,
  FIRST_RUN_DONE,
  FIRST_RUN_DUE,
  INTERFACE,
  LOCALISATION,
  LOCALISATION_OPTIONS,
  DEFAULTS,
  SECURITY,
  TAX_CATEGORIES,
  backupRuns,
  page,
} from "../test/settings";
import type { BackupDestination, BackupRun, TaxCategoryRow } from "./api";

/**
 * `/settings` — the tab matrix, the frozen localisation tab, the first-run card, the tax archive
 * warning's real count and the backups list (app-settings PRD §2.3, §3, §4, §6, §8; spec §5, §7).
 */

let requests: URL[] = [];
let posted: { path: string; body: unknown }[] = [];
let firstRun = FIRST_RUN_DUE;
let destination = BACKUP_DESTINATION;

/** The sentence a refused save answers with — the dump's own words (PRD §6.3). */
const DESTINATION_REFUSAL = "the export directory /nope does not exist";

function serveSettings(overrides: {
  tax?: TaxCategoryRow[];
  productCount?: number;
  runs?: BackupRun[];
  destinationRefused?: boolean;
} = {}): void {
  server.use(http.get(apiUrl("/settings/first-run"), () => HttpResponse.json(firstRun)));
  server.use(http.get(apiUrl("/settings/business"), () => HttpResponse.json(BUSINESS)));
  server.use(
    http.patch(apiUrl("/settings/business"), async ({ request }) => {
      posted.push({ path: "business", body: await request.json() });
      return HttpResponse.json({ ...BUSINESS, business_name: "ACME STORE", version: 4 });
    }),
  );
  server.use(http.get(apiUrl("/settings/localisation"), () => HttpResponse.json(LOCALISATION)));
  server.use(
    http.get(apiUrl("/settings/localisation/options"), () =>
      HttpResponse.json(LOCALISATION_OPTIONS),
    ),
  );
  server.use(
    http.get(apiUrl("/settings/tax/categories"), () => {
      const rows = overrides.tax ?? TAX_CATEGORIES;
      return HttpResponse.json(page(rows, { count: rows.length }));
    }),
  );
  server.use(
    http.get(apiUrl("/products"), ({ request }) => {
      requests.push(new URL(request.url));
      return HttpResponse.json(
        page([], { count: overrides.productCount ?? 0, pages: 1 }),
      );
    }),
  );
  server.use(http.get(apiUrl("/settings/defaults"), () => HttpResponse.json(DEFAULTS)));
  server.use(http.get(apiUrl("/settings/interface"), () => HttpResponse.json(INTERFACE)));
  server.use(http.get(apiUrl("/settings/security"), () => HttpResponse.json(SECURITY)));
  server.use(
    http.get(apiUrl("/backups"), () => {
      const runs = overrides.runs ?? backupRuns();
      return HttpResponse.json(page(runs, { count: runs.length }));
    }),
  );
  server.use(http.get(apiUrl("/backups/destination"), () => HttpResponse.json(destination)));
  server.use(
    http.patch(apiUrl("/backups/destination"), async ({ request }) => {
      const body = (await request.json()) as { path: string };
      posted.push({ path: "backup-destination", body });
      if (overrides.destinationRefused) {
        return HttpResponse.json(
          {
            error: {
              code: "backup_destination_invalid",
              message: DESTINATION_REFUSAL,
              fields: { path: DESTINATION_REFUSAL },
            },
          },
          { status: 422 },
        );
      }
      destination = {
        path: body.path,
        source: "STORED",
        updated_at: "2026-12-14T19:30:00+11:00",
        updated_by: "ADA ADMIN",
      } satisfies BackupDestination;
      return HttpResponse.json(destination);
    }),
  );
  server.use(http.get(apiUrl("/settings/denominations"), () => HttpResponse.json(DENOMINATIONS)));
  server.use(
    http.post(apiUrl("/settings/tax/categories/1/archive"), async ({ request }) => {
      posted.push({ path: "tax-archive", body: await request.json() });
      return HttpResponse.json({ ...TAX_CATEGORIES[0], is_archived: true });
    }),
  );
  server.use(
    http.post(apiUrl("/settings/first-run/skip"), async ({ request }) => {
      posted.push({ path: "first-run-skip", body: await request.json() });
      firstRun = FIRST_RUN_DONE;
      return HttpResponse.json(FIRST_RUN_DONE);
    }),
  );
}

beforeEach(() => {
  requests = [];
  posted = [];
  firstRun = FIRST_RUN_DUE;
  destination = BACKUP_DESTINATION;
});

const asManager = (id = 99) => ({ status: "authenticated" as const, user: manager({ id }) });

describe("the settings page and its tabs", () => {
  it("shows a manager seven tabs and no Denominations, and an admin eight plus the admin link", async () => {
    serveSettings();
    const { unmount } = renderApp({ route: "/settings", session: asManager() });

    await screen.findByTestId("settings-tabs");
    const labels = screen
      .getAllByRole("tab")
      .map((tab) => tab.textContent);
    expect(labels).toEqual([
      "Business",
      "Localisation",
      "Tax",
      "Defaults",
      "Interface",
      "Security",
      "Backups",
    ]);
    expect(screen.queryByTestId("settings-tab-button-denominations")).not.toBeInTheDocument();
    expect(screen.queryByTestId("settings-admin-link")).not.toBeInTheDocument();
    unmount();

    const admin = manager({ id: 99, role: "ADMIN", display_name: "ADA ADMIN" });
    renderApp({ route: "/settings", session: { status: "authenticated", user: admin } });
    expect(await screen.findByTestId("settings-tab-button-denominations")).toBeInTheDocument();
    expect(screen.getByTestId("settings-admin-link")).toHaveAttribute("href", "/admin/");
    expect(screen.getByTestId("settings-admin-link")).toHaveAttribute("rel", "noopener");
  });

  it("renders a frozen Localisation as text with the lock and the PRD's explanation, no input", async () => {
    serveSettings();
    server.use(
      http.get(apiUrl("/settings/localisation"), () => HttpResponse.json(FROZEN_LOCALISATION)),
    );
    renderApp({ route: "/settings#localisation", session: asManager() });

    const frozen = await screen.findByTestId("settings-localisation-frozen");
    expect(frozen).toHaveTextContent(FROZEN_REFERENCE);
    expect(within(frozen).getByTestId("settings-localisation-lock")).toBeInTheDocument();
    expect(within(frozen).getByTestId("settings-localisation-values")).toHaveTextContent(
      "Pacific/Pohnpei",
    );
    // Frozen values are text with a lock, never disabled fields that look editable.
    expect(within(frozen).queryByRole("combobox")).not.toBeInTheDocument();
    expect(within(frozen).queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByTestId("settings-localisation-save")).not.toBeInTheDocument();
  });

  it("gives a manager a read-only Localisation while it is unfrozen", async () => {
    serveSettings();
    renderApp({ route: "/settings#localisation", session: asManager() });

    expect(await screen.findByTestId("settings-localisation-read-only")).toHaveTextContent(
      "only an admin changes them",
    );
    expect(screen.queryByRole("combobox", { name: "Timezone" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("settings-localisation-save")).not.toBeInTheDocument();
  });

  it("gives a manager a read-only Tax tab with no write controls", async () => {
    serveSettings();
    renderApp({ route: "/settings#tax", session: asManager() });

    expect(await screen.findByTestId("settings-tax-read-only")).toBeInTheDocument();
    expect(screen.queryByTestId("settings-tax-new-category")).not.toBeInTheDocument();
    expect(screen.queryByTestId("settings-tax-add-rate-1")).not.toBeInTheDocument();
    expect(screen.queryByTestId("settings-tax-archive-1")).not.toBeInTheDocument();
    // The rate history by effective-from still renders: reading the bands is the point.
    expect(await screen.findByTestId("settings-tax-history-1")).toHaveTextContent(
      "0.00% from 2025-12-01",
    );
  });
});

describe("the first-run card", () => {
  it("appears while the first run is due, and saving stamps it complete", async () => {
    const user = userEvent.setup();
    serveSettings();
    renderApp({ route: "/settings", session: asManager() });

    const card = await screen.findByTestId("settings-first-run-card");
    expect(within(card).getByTestId("settings-first-run-name")).toBeInTheDocument();
    // A manager may not write localisation, so the card shows it as text (PRD §4).
    expect(within(card).getByTestId("settings-first-run-localisation-text")).toBeInTheDocument();

    await user.clear(within(card).getByLabelText("Business name"));
    await user.type(within(card).getByLabelText("Business name"), "ACME STORE");
    await user.click(screen.getByTestId("settings-first-run-save"));

    await waitFor(() => expect(posted.map((row) => row.path)).toContain("first-run-skip"));
    expect(posted[0]).toEqual({
      path: "business",
      body: {
        business_name: "ACME STORE",
        phone: BUSINESS.phone,
        email: "",
        website: "",
        version: BUSINESS.version,
      },
    });
    await waitFor(() =>
      expect(screen.queryByTestId("settings-first-run-card")).not.toBeInTheDocument(),
    );
  });

  it("is absent once the first run is complete, and the banner is gone too", async () => {
    firstRun = FIRST_RUN_DONE;
    serveSettings();
    renderApp({ route: "/settings", session: asManager() });

    await screen.findByTestId("settings-tabs");
    expect(screen.queryByTestId("settings-first-run-card")).not.toBeInTheDocument();
    expect(screen.queryByTestId("settings-banner")).not.toBeInTheDocument();
  });
});

describe("the tax archive warning", () => {
  it("asks Inventory for the count and prints it in the warning", async () => {
    const user = userEvent.setup();
    serveSettings({ productCount: 3 });
    const admin = manager({ id: 99, role: "ADMIN", display_name: "ADA ADMIN" });
    renderApp({ route: "/settings#tax", session: { status: "authenticated", user: admin } });
    await screen.findByTestId("settings-tax-categories");

    await user.click(screen.getByTestId("settings-tax-archive-1"));
    const dialog = await screen.findByTestId("settings-tax-archive-dialog");

    expect(
      await within(dialog).findByText(/3 active products use this category\./),
    ).toBeInTheDocument();
    const countRequest = requests.at(-1);
    expect(countRequest?.pathname).toBe("/api/products");
    expect(countRequest?.searchParams.get("tax_category")).toBe("1");
    expect(countRequest?.searchParams.get("status")).toBe("active");

    await user.type(within(dialog).getByLabelText("Reason"), "No longer sold.");
    await user.click(screen.getByTestId("settings-tax-confirm"));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toEqual({ path: "tax-archive", body: { reason: "No longer sold." } });
  });
});

describe("the backups tab", () => {
  it("marks a stale RUNNING row as did not finish, and hides copies from a manager", async () => {
    serveSettings();
    renderApp({ route: "/settings#backups", session: asManager() });

    expect(await screen.findByTestId("settings-backup-status-30")).toHaveTextContent(
      "Did not finish",
    );
    expect(screen.getByTestId("settings-backup-status-29")).toHaveTextContent("Running");
    expect(screen.getByTestId("settings-backup-status-28")).toHaveTextContent("Succeeded");
    expect(screen.getByText("2.0 MB")).toBeInTheDocument();
    expect(screen.getByTestId("settings-backups-manager-note")).toBeInTheDocument();
    expect(screen.queryByTestId("settings-backup-export-28")).not.toBeInTheDocument();
    expect(screen.queryByTestId("settings-backup-download-28")).not.toBeInTheDocument();
  });

  it("gives an admin the verified export and a download link", async () => {
    serveSettings();
    const admin = manager({ id: 99, role: "ADMIN", display_name: "ADA ADMIN" });
    renderApp({ route: "/settings#backups", session: { status: "authenticated", user: admin } });

    const download = await screen.findByTestId("settings-backup-download-28");
    expect(download).toHaveAttribute("href", "/api/backups/28/download");
    expect(screen.getByTestId("settings-backup-export-28")).toBeInTheDocument();
  });

  it("shows a manager the export directory in force, read-only, and where it came from", async () => {
    serveSettings();
    renderApp({ route: "/settings#backups", session: asManager() });

    expect(await screen.findByTestId("settings-backup-destination-path")).toHaveTextContent(
      "/export",
    );
    expect(screen.getByTestId("settings-backup-destination-source")).toHaveTextContent(
      "The deployment default (BACKUP_EXPORT_DIR).",
    );
    expect(screen.getByTestId("settings-backup-destination-read-only")).toBeInTheDocument();
    expect(screen.queryByTestId("settings-backup-destination-edit")).not.toBeInTheDocument();
  });

  it("lets an admin test and save a new export directory", async () => {
    const user = userEvent.setup();
    serveSettings();
    const admin = manager({ id: 99, role: "ADMIN", display_name: "ADA ADMIN" });
    renderApp({ route: "/settings#backups", session: { status: "authenticated", user: admin } });

    await user.click(await screen.findByTestId("settings-backup-destination-edit"));
    const input = screen.getByLabelText("Export directory");
    await user.clear(input);
    await user.type(input, "/mnt/backups");
    await user.click(screen.getByTestId("settings-backup-destination-save"));

    await waitFor(() => expect(posted.map((row) => row.path)).toContain("backup-destination"));
    expect(posted[0]).toEqual({
      path: "backup-destination",
      body: { path: "/mnt/backups" },
    });
    expect(await screen.findByTestId("settings-backup-destination-saved")).toHaveTextContent(
      "The export directory is now /mnt/backups.",
    );
    // The panel re-reads the path in force, so the note now says it was set here.
    await waitFor(() =>
      expect(screen.getByTestId("settings-backup-destination-source")).toHaveTextContent(
        "Set here by ADA ADMIN",
      ),
    );
  });

  it("shows a refused path's sentence inline and saves nothing", async () => {
    const user = userEvent.setup();
    serveSettings({ destinationRefused: true });
    const admin = manager({ id: 99, role: "ADMIN", display_name: "ADA ADMIN" });
    renderApp({ route: "/settings#backups", session: { status: "authenticated", user: admin } });

    await user.click(await screen.findByTestId("settings-backup-destination-edit"));
    const input = screen.getByLabelText("Export directory");
    await user.clear(input);
    await user.type(input, "/nope");
    await user.click(screen.getByTestId("settings-backup-destination-save"));

    const block = screen.getByTestId("settings-backup-destination");
    const alert = await within(block).findByRole("alert");
    expect(alert).toHaveTextContent(DESTINATION_REFUSAL);
    expect(screen.queryByTestId("settings-backup-destination-saved")).not.toBeInTheDocument();
    // Still editing: the refusal is shown beside the field the admin must correct.
    expect(screen.getByLabelText("Export directory")).toBeInTheDocument();
  });
});

describe("the denominations tab", () => {
  it("lists the set, including a retired row, for an admin", async () => {
    serveSettings();
    const admin = manager({ id: 99, role: "ADMIN", display_name: "ADA ADMIN" });
    renderApp({ route: "/settings#denominations", session: { status: "authenticated", user: admin } });

    expect(await screen.findByTestId("settings-tab-denominations")).toBeInTheDocument();
    expect(screen.getByTestId("settings-denomination-row-7")).toHaveTextContent("$1");
    expect(screen.getByTestId("settings-denomination-row-100")).toHaveTextContent("Retired");
  });
});
