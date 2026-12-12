/**
 * The count sheet's arithmetic, as the screen holds it (PRD §2-§3; frontend.md §5).
 *
 * Everything here is a **display hint**: the running counted total, each row's subtotal, the
 * removal target and the largest-first proposal. None of it is authoritative — the server recomputes
 * every figure from the stored quantities and refuses a removal that does not add up (PRD §3).
 * Amounts stay strings parsed with big.js; no amount is ever a JS `number` (ADR 0013), and no
 * expected figure is derived here because the blind count does not have one to derive.
 *
 * The one rule this module exists to keep: steps 1 and 2 know the counted total and nothing else.
 */

import Big from "big.js";

import { formatMoney, isMoneyString, parseMoney } from "../money/money";
import type { Attempt, SheetDenomination } from "./api";

/** `1¢`, 5¢, 10¢ and 25¢ before the notes: coins first, then bills, each in display order (PRD §2). */
export function coinsFirst(rows: SheetDenomination[]): SheetDenomination[] {
  return [...rows].sort((left, right) => {
    if (left.kind !== right.kind) {
      return left.kind === "COIN" ? -1 : 1;
    }
    return left.display_order - right.display_order;
  });
}

/** The attempt's `{denomination_id: qty}` (JSON keys are strings) as the sheet's text map. */
export function quantitiesFrom(counts: Readonly<Record<string, number>> | undefined): Record<number, string> {
  const quantities: Record<number, string> = {};
  for (const [id, quantity] of Object.entries(counts ?? {})) {
    if (quantity > 0) {
      quantities[Number(id)] = String(quantity);
    }
  }
  return quantities;
}

/** What a quantity field shows: the operator's digits, or `0` for a denomination with none. */
export function quantityText(quantities: Readonly<Record<number, string>>, id: number): string {
  return quantities[id] ?? "0";
}

/**
 * A whole-number quantity, or `null` when the text is not one.
 *
 * An empty field is zero — the PRD's rule, not a convenience (PRD §2) — and nothing else is
 * accepted: no negative, no fractional note.
 */
export function parseCount(text: string): number | null {
  const trimmed = text.trim();
  if (trimmed === "") {
    return 0;
  }
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  return Number(trimmed);
}

/** The quantity a field contributes to the arithmetic; junk counts as zero rather than throwing. */
function quantityOf(quantities: Readonly<Record<number, string>>, id: number): number {
  return parseCount(quantityText(quantities, id)) ?? 0;
}

/** What goes to the API: the non-zero lines only, as whole numbers (spec §3). */
export function submitQuantities(
  rows: SheetDenomination[],
  quantities: Readonly<Record<number, string>>,
): Record<number, number> {
  const payload: Record<number, number> = {};
  for (const row of rows) {
    const quantity = quantityOf(quantities, row.id);
    if (quantity > 0) {
      payload[row.id] = quantity;
    }
  }
  return payload;
}

/** One denomination's row subtotal: `value × quantity`, 2dp. */
export function rowAmount(row: SheetDenomination, quantity: string): string {
  const count = parseCount(quantity) ?? 0;
  return parseMoney(row.value).times(count).toFixed(2);
}

/** The running counted total — local arithmetic only, never submitted (PRD §2, frontend.md §5). */
export function countedTotal(
  rows: SheetDenomination[],
  quantities: Readonly<Record<number, string>>,
): string {
  return rows
    .reduce((total, row) => total.plus(rowAmount(row, quantityText(quantities, row.id))), new Big(0))
    .toFixed(2);
}

/** True when every quantity on the sheet is a whole number (or an empty field). */
export function quantitiesValid(
  rows: SheetDenomination[],
  quantities: Readonly<Record<number, string>>,
): boolean {
  return rows.every((row) => parseCount(quantityText(quantities, row.id)) !== null);
}

/** The removal target, `counted - kept float` (PRD §3). Display only; the server decides. */
export function removalTarget(counted: string, keepFloat: string): string {
  return parseMoney(counted).minus(parseMoney(keepFloat)).toFixed(2);
}

/** Why the kept float cannot be used yet, or `null` when it is a money string (PRD §3, §7). */
export function keepFloatIssue(text: string): string | null {
  const trimmed = text.trim();
  if (trimmed === "") {
    return "Enter the amount of cash to keep.";
  }
  return isMoneyString(trimmed) ? null : "Enter an amount like 200.00.";
}

/**
 * The largest-denomination-first breakdown reaching `target` (PRD §3).
 *
 * Mirrors the server's proposal: walk the denominations from the largest down, take as many as the
 * counted drawer holds and the remaining target needs. It is a suggestion the operator may adjust
 * line by line, and the server's `removal_mismatch` is what decides whether the result totals.
 */
export function proposeRemoval(
  rows: SheetDenomination[],
  counted: Readonly<Record<number, string>>,
  target: string,
): Record<number, string> {
  const proposal: Record<number, string> = {};
  if (!isMoneyString(target)) {
    return proposal;
  }
  let remaining = parseMoney(target);
  const descending = [...rows].sort((left, right) => parseMoney(right.value).cmp(parseMoney(left.value)));
  for (const row of descending) {
    if (remaining.lte(0)) {
      break;
    }
    const held = quantityOf(counted, row.id);
    if (held === 0) {
      continue;
    }
    const value = parseMoney(row.value);
    const affordable = remaining.div(value).round(0, Big.roundDown).toNumber();
    const quantity = Math.min(held, affordable);
    if (quantity > 0) {
      proposal[row.id] = String(quantity);
      remaining = remaining.minus(value.times(quantity));
    }
  }
  return proposal;
}

/** What the removal lines total, 2dp. */
export function removedTotal(
  rows: SheetDenomination[],
  removed: Readonly<Record<number, string>>,
): string {
  return rows
    .reduce(
      (total, row) =>
        total.plus(parseMoney(row.value).times(quantityOf(removed, row.id)).toFixed(2)),
      new Big(0),
    )
    .toFixed(2);
}

/** `counted - removed`: tomorrow's opening float (PRD §3, §Definition "Kept float"). */
export function keptTotal(counted: string, removed: string): string {
  return parseMoney(counted).minus(parseMoney(removed)).toFixed(2);
}

/**
 * The server's largest-first proposal as the sheet's text map: zeros and rows the sheet does not
 * know about are dropped (PRD §3).
 */
export function proposalPrefill(
  attempt: Attempt,
  rows: SheetDenomination[],
): Record<number, string> {
  const proposal: Record<number, string> = {};
  for (const line of attempt.proposal) {
    if (line.qty > 0 && rows.some((row) => row.id === line.denomination_id)) {
      proposal[line.denomination_id] = String(line.qty);
    }
  }
  return proposal;
}

/**
 * Resuming step 2: the operator's own saved removal when the attempt has one, otherwise the
 * server's proposal for the effective kept float (PRD §3, §8).
 *
 * A saved removal is shown as it was entered, because it is what the operator left behind. A count
 * saved after a recount is a different case and uses `proposalPrefill` instead: the stored removal
 * was measured against the *previous* count, so carrying it forward would start the step with a
 * breakdown that no longer adds up (close/services `recount`).
 */
export function removalPrefill(
  attempt: Attempt,
  rows: SheetDenomination[],
): Record<number, string> {
  const stored = quantitiesFrom(attempt.removed);
  if (Object.keys(stored).length > 0) {
    return stored;
  }
  return proposalPrefill(attempt, rows);
}

/** A signed difference rendered without its sign, for `SHORT $3.45` beside the direction. */
export function absoluteMoney(amount: string): string {
  return amount.trim().startsWith("-") ? amount.trim().slice(1) : amount.trim();
}

/** The difference with its direction, the way step 3 states it (PRD §4.1, §UI). */
export function differenceText(direction: string, difference: string, currency: string): string {
  if (direction === "BALANCED") {
    return "BALANCED";
  }
  return `${direction} ${formatMoney(absoluteMoney(difference), currency)}`;
}
