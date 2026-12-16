/**
 * TanStack Query v5, wired once (frontend.md §6).
 *
 * Three things live here and nowhere else:
 *
 * 1. **The cache policy per resource.** §6 fixes `staleTime: 0` for anything a session or a stock
 *    change moves, settings fetched per page load, and refetch-on-focus for the dashboard. Screens
 *    ask for a resource; they never pass `staleTime`, so a new screen cannot invent a different
 *    freshness rule than the one beside it.
 * 2. **One query key per resource.** A key is `[resource]`, plus the parameters object when a read
 *    is filtered — so two filtered stock reads never share an entry, and an invalidation of
 *    `["stock"]` reaches both.
 * 3. **What one failure means for the app.** A `401` from any query or mutation ends the session
 *    once (§4, §3): the cache is dropped and the session is re-read, which is what turns the shell
 *    anonymous and sends the caller to `/login?returnTo=`. Every other status belongs to the
 *    screen, through `presentApiError` in `errors.ts`.
 *
 * No global store: server state is Query's, the cart is the Sale screen's context, form state is
 * local (§6, F3).
 */

import {
  MutationCache,
  QueryCache,
  QueryClient,
  useQuery,
  type QueryKey,
  type UseQueryResult,
} from "@tanstack/react-query";

import { ApiError } from "./client";

/** Every server resource the app reads. A new screen adds its resource here, not a private key. */
export type Resource =
  | "session"
  | "shopIdentity"
  | "shopSettings"
  | "dashboard"
  | "stock"
  | "tradingSession"
  | "suggestedFloat"
  | "productSearch"
  | "categories"
  | "products"
  // The catalogue's deeper reads: one product, its movement ledger, its FIFO value and the
  // supplier selector the list, the create form and the filter bar share.
  | "product"
  | "productMovements"
  | "valuation"
  | "suppliers"
  | "supplier"
  | "supplierAudit"
  | "customers"
  // The customer detail's own reads: the record, the two ledgers, the receipts, the owner panel,
  // the audit trail and the purchase history the sales manager serves (customers spec §4).
  | "customer"
  | "customerActivity"
  | "customerPayments"
  | "customerOwner"
  | "customerAudit"
  | "customerPurchases"
  // The App Settings Defaults tab's credit limit, read by the New customer form to prefill a
  // profile's limit (customers PRD §2.2). Manager/admin only, like the form itself.
  | "settingsDefaults"
  // The staff screens' reads (users spec §4): the list, one account's detail and its trail.
  | "users"
  | "user"
  | "userAudit"
  // App Settings, one read per tab (app-settings spec §5). Each tab saves independently, so
  // each has its own key and its own invalidation.
  | "settingsBusiness"
  | "settingsLocalisation"
  | "settingsLocalisationOptions"
  | "settingsTax"
  | "settingsInterface"
  | "settingsSecurity"
  | "settingsFirstRun"
  | "settingsBackups"
  | "settingsBackupDestination"
  // The restore's two reads (close spec §6, ADR 0033): the dumps on disk and the progress the
  // panel polls. The status is live even while the shop is closed, so it is never remembered.
  | "settingsBackupFiles"
  | "settingsRestore"
  | "settingsDenominations"
  | "receipt"
  | "handoff"
  | "returnPreview"
  // The stock flows' reads (inventory spec §8): the receive header's supplier options and the
  // retail hint beside a receive line, then the repack mapping and the server-computed preview.
  | "supplierOptions"
  | "retailPrefill"
  | "repackMappings"
  | "repackPreview"
  // The stock counts (inventory-adjustments spec §8): the document list, one sheet or document,
  // the manager's posting confirmation (a read-shaped POST that reveals the blind figures), and
  // the variance report.
  | "adjustments"
  | "adjustment"
  | "adjustmentPreview"
  | "adjustmentReport"
  // The Sales manager's read-only ledger: the page with its footer, the two detail documents, and
  // the two option reads its filter bar offers (the sessions and, for a manager, the staff).
  | "ledger"
  | "ledgerSale"
  | "ledgerReturn"
  | "sessionOptions"
  | "staffOptions"
  // The close register's four reads: the entry state, one session's detail, the attempt's two
  // steps and the summary. Each is live money, so none of them is remembered.
  | "closeRegister"
  | "closeSession"
  | "closeAttempt"
  | "closeSummary";

type ResourcePolicy = {
  staleTime?: number;
  refetchOnWindowFocus?: boolean;
  /** While the tab is visible (Query pauses intervals in a hidden tab), per PRD dashboard §8. */
  refetchInterval?: number;
  retry?: boolean;
};

/**
 * frontend.md §6, resource by resource.
 *
 * - `session` and `stock` are `staleTime: 0`: another till or a manager's adjustment changes them
 *   under this screen, and a stale figure at the counter is a wrong figure.
 * - `shopSettings` is fetched once per page load and held; the currency and the shop timezone do
 *   not change mid-shift, and every money cell would otherwise refetch them (§6: "settings are
 *   fetched per page load and cached by Query").
 * - `shopIdentity` is the sign-in card's business name and logo. It is read before there is a
 *   session, so it is held for the page load like the other settings.
 * - `dashboard` refetches on window focus: it is the screen a manager returns to after a sale.
 *   It also polls every 60 s while the tab is visible, because the open session's figures move
 *   under it (PRD dashboard §8: auto-refresh, a manual Refresh, and a stale mark on failure).
 * - A `401` is an answer, not a transient failure, so the session query never retries it.
 */
export const RESOURCE_POLICY = {
  session: { staleTime: 0, refetchOnWindowFocus: false, retry: false },
  shopIdentity: { staleTime: Number.POSITIVE_INFINITY, refetchOnWindowFocus: false },
  shopSettings: { staleTime: Number.POSITIVE_INFINITY, refetchOnWindowFocus: false },
  dashboard: { staleTime: 0, refetchOnWindowFocus: true, refetchInterval: 60_000 },
  stock: { staleTime: 0, refetchOnWindowFocus: false },
  // The trading session is shared by every device and the close register can post it under a
  // cart, so the bar never serves a remembered answer (PRD §1.4, §1.5).
  tradingSession: { staleTime: 0, refetchOnWindowFocus: false, retry: false },
  // The open-session dialog's prefill: the last close's kept float, read when the dialog opens.
  suggestedFloat: { staleTime: 0, refetchOnWindowFocus: false },
  // A search term's hits move with stock, and the recents/category panels are the same data the
  // catalogue screens show — none of it is cached long enough to become a stale price.
  productSearch: { staleTime: 0, refetchOnWindowFocus: false },
  categories: { staleTime: 0, refetchOnWindowFocus: false },
  products: { staleTime: 0, refetchOnWindowFocus: false },
  // Stock, prices and the archive state move under the catalogue, and a product's ledger is the
  // evidence for its on-hand figure; none of these may serve a remembered answer.
  product: { staleTime: 0, refetchOnWindowFocus: false },
  productMovements: { staleTime: 0, refetchOnWindowFocus: false },
  valuation: { staleTime: 0, refetchOnWindowFocus: false },
  suppliers: { staleTime: 0, refetchOnWindowFocus: false },
  supplier: { staleTime: 0, refetchOnWindowFocus: false },
  // The audit trail is append-only but grows under the screen, and a rename changes what the
  // detail's identity card shows; neither may serve a remembered answer.
  supplierAudit: { staleTime: 0, refetchOnWindowFocus: false },
  // The customer record and its ledgers are live money: a payment or an On Account charge on
  // another till moves the balance, the activity and the owner panel under this screen.
  customer: { staleTime: 0, refetchOnWindowFocus: false },
  customerActivity: { staleTime: 0, refetchOnWindowFocus: false },
  customerPayments: { staleTime: 0, refetchOnWindowFocus: false },
  customerOwner: { staleTime: 0, refetchOnWindowFocus: false },
  customerAudit: { staleTime: 0, refetchOnWindowFocus: false },
  // A customer's completed sales are a posted-sales read; the till can add one mid-shift.
  customerPurchases: { staleTime: 0, refetchOnWindowFocus: false },
  // The global default is a settings read the create form prefills from; a manager editing the
  // Defaults tab changes it, so it is re-read with the form rather than held for the page load.
  settingsDefaults: { staleTime: 0, refetchOnWindowFocus: false },
  // A staff account's role, status and version change under another manager's screen, and the
  // trail grows with every sign-in; none of these may serve a remembered answer.
  users: { staleTime: 0, refetchOnWindowFocus: false },
  user: { staleTime: 0, refetchOnWindowFocus: false },
  userAudit: { staleTime: 0, refetchOnWindowFocus: false },
  // Settings are server-authoritative and another manager's tab can change them under this one;
  // the options fixture is committed data but read with the tab that needs it.
  settingsBusiness: { staleTime: 0, refetchOnWindowFocus: false },
  settingsLocalisation: { staleTime: 0, refetchOnWindowFocus: false },
  settingsLocalisationOptions: { staleTime: 0, refetchOnWindowFocus: false },
  settingsTax: { staleTime: 0, refetchOnWindowFocus: false },
  settingsInterface: { staleTime: 0, refetchOnWindowFocus: false },
  settingsSecurity: { staleTime: 0, refetchOnWindowFocus: false },
  settingsFirstRun: { staleTime: 0, refetchOnWindowFocus: false },
  // Backup runs move while a dump is writing them, and the list is the screen's only liveness.
  settingsBackups: { staleTime: 0, refetchOnWindowFocus: false },
  // The export directory is re-read with the panel: an admin's save here is what a run reads.
  settingsBackupDestination: { staleTime: 0, refetchOnWindowFocus: false },
  // The dumps on disk: a run adds one and an operator copies one away.
  settingsBackupFiles: { staleTime: 0, refetchOnWindowFocus: false },
  // The restore's progress, polled while the tab is open: the POST that starts a load answers only
  // when it is over, so this interval is what makes the screen alive during the load — and what
  // shows a second device that the shop is closed (ADR 0033 §2, `refetchInterval`).
  settingsRestore: { staleTime: 0, refetchOnWindowFocus: false, refetchInterval: 3_000 },
  settingsDenominations: { staleTime: 0, refetchOnWindowFocus: false },
  // The stock flows read live stock and live prices: the receive header's supplier list (archive
  // invalidates it), the margin's suggestion for a cost, the mapping a repack would run, and the
  // preview itself — which is the server's arithmetic over layers another till can consume.
  supplierOptions: { staleTime: 0, refetchOnWindowFocus: false },
  retailPrefill: { staleTime: 0, refetchOnWindowFocus: false },
  repackMappings: { staleTime: 0, refetchOnWindowFocus: false },
  repackPreview: { staleTime: 0, refetchOnWindowFocus: false },
  // A count sheet is edited by another device and a posted document is a ledger fact: neither may
  // serve a remembered answer. The preview reads on-hand at the moment it runs, and the report's
  // summary is the server's own over the whole filtered period.
  adjustments: { staleTime: 0, refetchOnWindowFocus: false },
  adjustment: { staleTime: 0, refetchOnWindowFocus: false },
  adjustmentPreview: { staleTime: 0, refetchOnWindowFocus: false },
  adjustmentReport: { staleTime: 0, refetchOnWindowFocus: false },
  customers: { staleTime: 0, refetchOnWindowFocus: false },
  receipt: { staleTime: 0, refetchOnWindowFocus: false },
  // The hand-off's eligibility is a session fact that another device's close can change, so it is
  // re-read when a mode is entered rather than remembered.
  handoff: { staleTime: 0, refetchOnWindowFocus: false },
  // A return preview's remaining quantities move with every other till's return of the same sale,
  // so it is never remembered: the screen re-reads it when it mounts and when a refusal says the
  // figures changed (PRD §10.2, §10.5).
  returnPreview: { staleTime: 0, refetchOnWindowFocus: false },
  // The ledger is the open session seen from outside: a sale completed on another till, a void, a
  // return, a close — all of them move a row's badge, the footer and the hand-off. Nothing here may
  // serve a remembered answer (sales-manager spec §8: `Cache-Control: no-store`).
  ledger: { staleTime: 0, refetchOnWindowFocus: false },
  ledgerSale: { staleTime: 0, refetchOnWindowFocus: false },
  ledgerReturn: { staleTime: 0, refetchOnWindowFocus: false },
  // A session's state and a cashier's account change rarely, but "rarely" is not "never": a close
  // posts a session and an archived account leaves the list, so both are re-read with the screen.
  sessionOptions: { staleTime: 0, refetchOnWindowFocus: false },
  staffOptions: { staleTime: 0, refetchOnWindowFocus: false },
  // The register shows the drawer, the session's takings and who holds the draft close: every one
  // of those changes under the screen, and the summary is computed inside the commit's own instant
  // (close spec §3.1, §4), so no close read may serve a remembered figure.
  closeRegister: { staleTime: 0, refetchOnWindowFocus: false },
  closeSession: { staleTime: 0, refetchOnWindowFocus: false },
  closeAttempt: { staleTime: 0, refetchOnWindowFocus: false },
  closeSummary: { staleTime: 0, refetchOnWindowFocus: false },
} satisfies Record<Resource, ResourcePolicy>;

/** The key for a resource, with the read's parameters folded in when it has any. */
export function resourceKey(
  resource: Resource,
  params?: Readonly<Record<string, unknown>>,
): QueryKey {
  return params ? [resource, params] : [resource];
}

/** A query with the resource's policy applied. The only way a screen reads server state. */
export function useResourceQuery<T>(
  resource: Resource,
  queryFn: () => Promise<T>,
  params?: Readonly<Record<string, unknown>>,
  options: { enabled?: boolean } = {},
): UseQueryResult<T, unknown> {
  return useQuery({
    queryKey: resourceKey(resource, params),
    queryFn,
    enabled: options.enabled,
    ...RESOURCE_POLICY[resource],
  });
}

/**
 * Invalidate what a mutation touched (§6: "mutations invalidate the keys they touch").
 *
 * Pass the resources whose figures the mutation changed — a completed sale invalidates the
 * dashboard and stock, not the session — and every cached read of those resources, filtered or
 * not, is refetched on its next observer.
 */
export function invalidateResources(queryClient: QueryClient, ...resources: Resource[]): Promise<void> {
  return Promise.all(
    resources.map((resource) => queryClient.invalidateQueries({ queryKey: resourceKey(resource) })),
  ).then(() => undefined);
}

/**
 * True only for a request that provably never reached the server (`status: 0`). That is the one
 * failure safe to replay without asking; a `5xx` may have committed the write, so it gets the
 * offline banner's Retry instead of a silent second attempt (frontend.md §4, §8).
 */
function neverReachedServer(error: unknown): boolean {
  return error instanceof ApiError && error.status === 0;
}

/**
 * A session ended at the server: drop everything fetched under it and re-read the session.
 *
 * Re-reading is what makes the shell answer `anonymous` with `expired: true` (§3, F7), so the
 * guard redirects with `returnTo` and the sign-in screen can say the session ended. The cached
 * business data goes with it: stale figures from the previous session must not flash after the
 * next sign-in.
 */
export function expireSession(queryClient: QueryClient): void {
  queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== "session" });
  void queryClient.resetQueries({ queryKey: resourceKey("session") });
}

export type SessionExpiredListener = (error: ApiError) => void;

let sessionExpiredListener: SessionExpiredListener | null = null;

/**
 * Registers what happens when any query or mutation is refused with `401`. The shell's
 * `AuthProvider` registers `expireSession`; a test may register its own. Returns the undo.
 */
export function onSessionExpired(listener: SessionExpiredListener | null): () => void {
  sessionExpiredListener = listener;
  return () => {
    if (sessionExpiredListener === listener) {
      sessionExpiredListener = null;
    }
  };
}

function reportFailure(error: unknown): void {
  if (!(error instanceof ApiError) || error.status !== 401) {
    return;
  }
  // `/auth/*` answers 401 as a normal result: nobody is signed in (`/auth/me`) or the credentials
  // were wrong (`/auth/login`). Neither is a session that just ended, so neither fires the expiry
  // path — the shell's own state machine already reads the first, and the sign-in form reads the
  // second through `presentApiError`.
  if (error.path.startsWith("/auth/")) {
    return;
  }
  sessionExpiredListener?.(error);
}

/**
 * The app's one QueryClient. `main.tsx` creates it; `createQueryClient` is exported so a test can
 * assert the policy it installs rather than trusting `main.tsx`.
 */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    queryCache: new QueryCache({ onError: reportFailure }),
    mutationCache: new MutationCache({ onError: reportFailure }),
    defaultOptions: {
      queries: {
        // Unset here means "the resource's policy decides" — §6's freshness rules are per
        // resource, and a screen that forgets one must not silently get an hour-old total.
        refetchOnWindowFocus: false,
        refetchOnReconnect: false,
        retry: (failureCount, error) => failureCount < 1 && neverReachedServer(error),
      },
      mutations: {
        // The UI offers Retry (the offline banner). One automatic retry is safe only because the
        // request provably never reached the server, and the intent's key is replayed with it.
        retry: (failureCount, error) => failureCount < 1 && neverReachedServer(error),
      },
    },
  });
}
