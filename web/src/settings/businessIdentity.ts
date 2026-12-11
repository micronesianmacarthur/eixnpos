/**
 * The shop's identity, as the sign-in card renders it (users.md §6: "the sign-in screen shows the
 * business name and logo from settings and nothing else").
 *
 * The read is `GET /api/shop` — the public identity endpoint of ADR 0032, open to anonymous and to
 * every role, returning `{business_name, logo_url, currency, timezone}` from the same StoreSettings
 * row. `/api/settings/business` cannot be used here: it is Manager/Admin and answers 403 before a
 * session, which is exactly the screen that has none.
 *
 * The card renders whatever the API answers and keeps its own "Sign in" heading when the read is
 * refused or still in flight. A missing logo must never be the reason nobody can sign in.
 *
 * (`t_9d8da861` moves this read into the shared hook in `settings/shopSettings.ts`; until it lands
 * this file is the one reader, and it already calls the fixed endpoint.)
 */

import { apiFetch } from "../api/client";
import { useResourceQuery } from "../api/query";

/** The two values the sign-in card shows; the endpoint's other two are the shell's. */
export type BusinessIdentity = {
  name: string;
  logoUrl: string | null;
};

/** `GET /api/shop` (ADR 0032): the identity plus the localisation the shell also needs. */
type ShopPayload = {
  business_name: string;
  logo_url: string | null;
  currency: string;
  timezone: string;
};

export async function fetchBusinessIdentity(): Promise<BusinessIdentity> {
  const payload = await apiFetch<ShopPayload>("/shop");
  return { name: payload.business_name, logoUrl: payload.logo_url ?? null };
}

/** The identity query; `shopIdentity`'s policy holds it for the page load (§6). */
export function useBusinessIdentity() {
  return useResourceQuery("shopIdentity", fetchBusinessIdentity);
}
