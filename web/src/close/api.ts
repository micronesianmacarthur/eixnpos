/**
 * The close register's network contract (close spec §3, §3.1 and §5), written once for the screen
 * and its tests.
 *
 * Every shape here is what `close.serializers` emits: money is a 2dp **string**, quantities on the
 * count sheet are whole numbers, and every timestamp already carries the shop offset (README §3-§4).
 * Nothing in this module computes a figure, parses an amount into a JS `number`, or decides whether
 * a session may close — `apiFetch` is the only transport (frontend.md §4) and the server is the
 * only authority (frontend.md §5).
 *
 * The split between `Attempt` and `Summary` is the blind count itself: `Attempt` carries the
 * attempt's own numbers and nothing else (PRD §2, §UI), while `Summary` is the first payload with
 * `expected_cash`, `difference` and the direction on it. The screen must not ask for the second
 * until step 2 has been saved.
 */

import { apiDownload, apiFetch } from "../api/client";

/** One denomination of the sheet (close spec §1, PRD §2, §18): reference data, never code. */
export type SheetDenomination = {
  id: number;
  /** `1¢`, `$5`, `$100` — the row's own label. */
  label: string;
  /** `COIN` or `BILL`; coins are listed first. */
  kind: string;
  /** The denomination's value, 2dp. */
  value: string;
  display_order: number;
};

/** A session as the register lists it — open with its takings, or posted. */
export type SessionRow = {
  id: number;
  /** `S-000012`, the one public reference. */
  ref: string;
  state: string;
  opened_by_id: number;
  opened_by: string;
  opened_at: string;
  /** Minutes since opening; `null` for a posted session (it has a close time instead). */
  age_minutes: number | null;
  opening_float: string;
  sales_count: number | null;
  revenue: string | null;
};

/** One close record — the immutable result a posted session is read from (PRD §5). */
export type RecordRow = {
  id: number;
  session_id: number;
  ref: string;
  opened_at: string;
  opened_by_id: number;
  opened_by: string;
  closed_at: string;
  closed_by_id: number;
  closed_by: string;
  opening_float: string;
  counted_total: string;
  kept_float: string;
  expected_cash: string;
  difference: string;
  /** `OVER`, `SHORT` or `BALANCED`. */
  direction: string;
  reason: string | null;
  recounts: number;
  /** `close-S-000012.pdf`. */
  report_filename: string;
  /**
   * The accountant's JSON file's failure sentence, or `null` when it was written (spec §5.2).
   *
   * The screen shows this — as text, never colour alone — only when it is set: a write that
   * succeeded says nothing anywhere (frontend §7).
   */
  report_file_error: string | null;
};

/** The shared `§6` page shape (README §6). */
export type ClosePage<T> = {
  count: number;
  page: number;
  page_size: number;
  pages: number;
  results: T[];
};

/** `GET /api/close` — PRD §1's entry state in one read. */
export type CloseRegister = {
  /** `null` when the shop is not trading: the blocking state, not an error (PRD §1). */
  open: SessionRow | null;
  denominations: SheetDenomination[];
  closed: ClosePage<RecordRow>;
};

/** A draft close's position, without creating one (PRD §8, spec §3.1). */
export type AttemptStatus = {
  step: number;
  recounts: number;
  started_by_id: number;
  started_by: string;
  started_at: string;
};

/** `GET /api/close/{session}` — the live row and its draft, or the record and `can_close: false`. */
export type SessionDetail = {
  session: SessionRow;
  record: RecordRow | null;
  attempt: AttemptStatus | null;
  can_close: boolean;
};

/** One line of the server's largest-first removal proposal (PRD §3) — a suggestion, never a check. */
export type RemovalProposalLine = {
  denomination_id: number;
  label: string;
  kind: string;
  value: string;
  qty: number;
  amount: string;
};

/**
 * Steps 1 and 2: the attempt's own numbers, and deliberately nothing else (PRD §2, §UI).
 *
 * There is no expected figure, difference or direction on this shape. A client cannot render what
 * the server never sent, and this screen does not infer it from anything else in the payload.
 */
export type Attempt = {
  session_id: number;
  ref: string | null;
  step: number;
  recounts: number;
  started_by_id: number;
  started_by: string;
  started_at: string;
  started_by_another_user: boolean;
  opening_float: string;
  /** `{denomination_id: qty}` — JSON object keys arrive as strings. */
  counted: Record<string, number>;
  counted_total: string;
  keep_float: string;
  removed: Record<string, number>;
  removed_total: string;
  kept_total: string;
  /** `counted_total - keep_float`, the figure the removal must add up to (PRD §3). */
  removal_target: string;
  proposal: RemovalProposalLine[];
};

/** One method's takings in the summary (PRD §4.1); only cash is compared with the drawer. */
export type MethodTakings = {
  method: string;
  tendered: string;
  refunded: string;
  net: string;
  count: number;
  informational: boolean;
};

/** One row of the summary's denomination table: counted, removed and kept (PRD §4.1). */
export type SummaryDenominationLine = {
  denomination_id: number;
  label: string;
  kind: string;
  value: string;
  counted_qty: number;
  removed_qty: number;
  kept_qty: number;
  counted_amount: string;
  removed_amount: string;
  kept_amount: string;
};

/**
 * Step 3's reveal (PRD §4.1): the cash walk, takings by method, the denomination table and the
 * difference — the first payload that carries expected cash.
 */
export type Summary = {
  session_id: number;
  ref: string | null;
  opened_at: string;
  opened_by: string;
  step: number;
  recounts: number;
  opening_float: string;
  cash_tendered: string;
  cash_refunded: string;
  payments_received: string;
  payments_count: number;
  expected_cash: string;
  counted_total: string;
  difference: string;
  direction: string;
  takings: MethodTakings[];
  denominations: SummaryDenominationLine[];
  as_of: string;
};

/** `POST /api/close/{session}/commit` answers the record it wrote. */
export type CommitResult = { record: RecordRow };

/** `GET /api/close` — the open session, the sheet's denominations and one page of history. */
export function fetchRegister(page = 1): Promise<CloseRegister> {
  const query = page > 1 ? `?page=${page}` : "";
  return apiFetch<CloseRegister>(`/close${query}`);
}

/** `GET /api/close/{session}` — the detail read; it starts no attempt (spec §3.1). */
export function fetchSessionDetail(session: number): Promise<SessionDetail> {
  return apiFetch<SessionDetail>(`/close/${session}`);
}

/**
 * `GET /api/close/{session}/attempt` — the resume read (PRD §8).
 *
 * This is also what starts an attempt when none exists, so the screen calls it only when the
 * operator has chosen to count; visiting the register is a read.
 */
export function fetchAttempt(session: number): Promise<Attempt> {
  return apiFetch<Attempt>(`/close/${session}/attempt`);
}

/**
 * `PUT /api/close/{session}/attempt` — step 1 saves the counted quantities (spec §3).
 *
 * Only non-zero lines are sent: an absent denomination is a zero the server already treats as such,
 * and an empty drawer is a valid fact (PRD §2).
 */
export function saveCount(
  session: number,
  counted: Readonly<Record<number, number>>,
): Promise<Attempt> {
  return apiFetch<Attempt>(`/close/${session}/attempt`, {
    method: "PUT",
    body: { counted },
  });
}

/** `PATCH /api/close/{session}/attempt` — step 2 saves the kept float and the removal (spec §3). */
export function saveRemoval(
  session: number,
  keepFloat: string,
  removed: Readonly<Record<number, number>>,
): Promise<Attempt> {
  return apiFetch<Attempt>(`/close/${session}/attempt`, {
    method: "PATCH",
    body: { keep_float: keepFloat, removed },
  });
}

/** `POST /api/close/{session}/attempt/recount` — back to step 1, quantities intact (PRD §4.3). */
export function recountAttempt(session: number): Promise<Attempt> {
  return apiFetch<Attempt>(`/close/${session}/attempt/recount`, { method: "POST" });
}

/** `POST /api/close/{session}/attempt/discard` — let the draft go; the session stays sellable. */
export function discardAttempt(session: number): Promise<void> {
  return apiFetch<void>(`/close/${session}/attempt/discard`, { method: "POST" });
}

/** `GET /api/close/{session}/attempt/summary` — step 3, the first expected-cash read (spec §3). */
export function fetchSummary(session: number): Promise<Summary> {
  return apiFetch<Summary>(`/close/${session}/attempt/summary`);
}

/**
 * `POST /api/close/{session}/commit` — the one path from `OPEN` to `POSTED` (PRD §4.4, ADR 0007).
 *
 * `reason` is sent only for a non-zero difference, and the idempotency key makes a double submit
 * return the record the first one wrote rather than refusing the session it already posted.
 */
export function commitClose(
  session: number,
  reason: string | null,
  idempotencyKey: string,
): Promise<CommitResult> {
  return apiFetch<CommitResult>(`/close/${session}/commit`, {
    method: "POST",
    body: reason === null ? {} : { reason },
    idempotencyKey,
  });
}

/**
 * The viewer: a browser navigation to the PDF, not a JSON read — the link opens the document in a
 * new tab, where the browser displays and prints it (close spec §5.1). Saving the file is
 * `fetchReportFile`'s job, because a download has to go through the app (frontend §7). The route
 * answers `no-store` itself (close spec §5).
 */
export function reportUrl(session: number): string {
  return `/api/close/${session}/report.pdf`;
}

/**
 * `GET /api/close/{session}/report.pdf` — the bytes themselves, fetched by the app (frontend §7).
 *
 * A plain download link of this URL is handed to whatever download manager the browser runs, and a
 * manager that re-requests the URL on its own carries no session cookie and reads a `401`. The
 * caller saves this `Blob` as the record's `report_filename` from a `blob:` URL (close spec §5.1).
 */
export function fetchReportFile(session: number): Promise<Blob> {
  return apiDownload(`/close/${session}/report.pdf`);
}

/**
 * `POST /api/close/{session}/report-file` — write the accountant's JSON again (close spec §5.2).
 *
 * The record is the file's only input, so a retry is a write and never a change to the close. The
 * answer is the record row every record route returns: `report_file_error` is `null` when the file
 * was written and the new sentence when it failed again.
 */
export function writeReportFileAgain(session: number): Promise<RecordRow> {
  return apiFetch<RecordRow>(`/close/${session}/report-file`, { method: "POST" });
}
