/**
 * The shop's own settings, as the shell needs them (frontend.md §5, §6).
 *
 * The currency code and the shop timezone are server-authoritative (app-settings PRD §6: "the
 * frontend reads them per page load, caches nothing across loads, and never derives a value
 * locally"). `GET /api/settings/localisation` is that read; the shell asks for it once per page
 * load through Query and every money cell formats with the answer.
 */

import { apiFetch } from "../api/client";
import { useResourceQuery } from "../api/query";

/** The two values the shell cannot invent. */
export type ShopSettings = {
  /** ISO 4217, e.g. `"USD"`. */
  currency: string;
  /** IANA name, e.g. `"Pacific/Pohnpei"`. */
  timezone: string;
};

/** The Localisation tab's payload (app-settings spec §3); the rest of the tab is that screen's. */
type LocalisationPayload = {
  currency: string;
  timezone: string;
};

export async function fetchShopSettings(): Promise<ShopSettings> {
  const payload = await apiFetch<LocalisationPayload>("/settings/localisation");
  return { currency: payload.currency, timezone: payload.timezone };
}

/** The settings query. `shopSettings`'s policy holds it for the page load (§6). */
export function useShopSettings() {
  return useResourceQuery("shopSettings", fetchShopSettings);
}

/** The currency code, or `null` until the settings have arrived. */
export function useShopCurrency(): string | null {
  return useShopSettings().data?.currency ?? null;
}
