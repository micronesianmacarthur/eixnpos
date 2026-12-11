/**
 * The shop's own settings, as the shell needs them (frontend.md §5, §6).
 *
 * The currency code and the shop timezone are server-authoritative (app-settings PRD §6: "the
 * frontend reads them per page load, caches nothing across loads, and never derives a value
 * locally"). `GET /api/shop` is that read — the public shell read of ADR 0032, open to anonymous
 * and to every role, carrying the business name and logo the sign-in card also needs.
 *
 * `/api/settings/localisation` is deliberately not used here: it is Manager/Admin and answers 403
 * to a cashier and to the sign-in card's anonymous caller. The shell asks for this once per page
 * load through Query and every money cell formats with the answer.
 */

import { apiFetch } from "../api/client";
import { useResourceQuery } from "../api/query";

/** The public shell read's payload (ADR 0032; app-settings spec §5). */
export type ShopSettings = {
  /** The business name the sign-in card renders. */
  business_name: string;
  /** The logo's URL, or `null` when the shop has none configured. */
  logo_url: string | null;
  /** ISO 4217, e.g. `"USD"`. */
  currency: string;
  /** IANA name, e.g. `"Pacific/Pohnpei"`. */
  timezone: string;
};

/**
 * `GET /api/shop` (ADR 0032). `apiFetch`'s base path is `/api`, so the path here is `/shop`.
 * The payload is returned as-is: the endpoint answers exactly these four fields, no envelope.
 */
export async function fetchShopSettings(): Promise<ShopSettings> {
  return apiFetch<ShopSettings>("/shop");
}

/** The settings query. `shopSettings`'s policy holds it for the page load (§6). */
export function useShopSettings() {
  return useResourceQuery("shopSettings", fetchShopSettings);
}

/** The currency code, or `null` until the settings have arrived. */
export function useShopCurrency(): string | null {
  return useShopSettings().data?.currency ?? null;
}
