/**
 * Return mode's arithmetic and payload (PRD §10.2-§10.4; sales spec §5).
 *
 * The screen lets the operator type a quantity per sale line and an amount per refund method. The
 * figures it shows while doing that are **hints** — the server re-reads every quantity under its
 * locks, telescopes each line's value across instalments and re-splits the refunds before it
 * writes anything (spec §5, decision S9-S10). So this module parses and displays; it never claims
 * a total the server will honour, and the caller omits `refunds` unless the operator re-allocated,
 * which leaves the suggested split the server's to compute (frontend.md §5).
 *
 * Money stays a 2dp string parsed with big.js — no amount is ever a JS `number` (ADR 0013).
 */

import Big from "big.js";

import { isMoneyString, parseMoney } from "../money/money";
import { isQuantityString, parseQuantity, toQuantitySubmission } from "../quantity/quantity";
import type {
  RefundSuggestion,
  ReturnLinePreview,
  ReturnLineSelection,
  ReturnPreview,
  ReturnRefund,
  ReturnRequest,
} from "./api";

const ZERO = new Big(0);
const ROUND_HALF_UP = Big.roundHalfUp;

/** What the operator has typed per line, keyed by `line_id`. A blank field reads as 0. */
export type ReturnQuantities = Readonly<Record<number, string>>;

/** The Return to stock toggle per line, keyed by `line_id`. A missing entry means "on". */
export type ReturnRestock = Readonly<Record<number, boolean>>;

/** Every line's quantity starts at 0 — nothing comes back until the operator says so (§10.3). */
export function defaultQuantities(lines: readonly ReturnLinePreview[]): Record<number, string> {
  return Object.fromEntries(lines.map((line) => [line.line_id, "0"]));
}

/** Every line restocks by default (§10.3). */
export function defaultRestock(lines: readonly ReturnLinePreview[]): Record<number, boolean> {
  return Object.fromEntries(lines.map((line) => [line.line_id, true]));
}

/** A typed quantity as a decimal, or zero when the field is empty or not a quantity yet. */
function typedQuantity(text: string): Big {
  return isQuantityString(text) ? parseQuantity(text) : ZERO;
}

/** Why a typed quantity cannot be sent, or `null` when it can (§12's inline cases). */
export function quantityIssue(line: ReturnLinePreview, text: string): string | null {
  if (!isQuantityString(text)) {
    return "Enter a quantity like 2 or 2.5.";
  }
  const quantity = parseQuantity(text);
  if (quantity.lt(ZERO)) {
    return "Enter a quantity of zero or more.";
  }
  if (quantity.gt(parseQuantity(line.qty_remaining))) {
    return `Only ${line.qty_remaining} remains on this line.`;
  }
  return null;
}

/**
 * What `qty` of a line is worth, as a display hint.
 *
 * The server telescopes — `round(line_total x (already + qty) / sold) - round(line_total x already / sold)`
 * — and the preview carries only what is *left* (`remaining_value`), so a partial quantity is
 * pro-rated from that: close enough for the panel's running figure, and exact when the whole line
 * comes back, which is the common case. A cent of disagreement is the server's to settle with
 * `refund_mismatch` (spec §5, decision S9).
 */
export function lineValue(line: ReturnLinePreview, text: string): string {
  const remaining = parseQuantity(line.qty_remaining);
  const quantity = typedQuantity(text);
  if (!remaining.gt(ZERO) || !quantity.gt(ZERO)) {
    return "0.00";
  }
  const value = parseMoney(line.remaining_value);
  if (quantity.gte(remaining)) {
    return value.toFixed(2);
  }
  return value.times(quantity).div(remaining).round(2, ROUND_HALF_UP).toFixed(2);
}

/** The returned lines' value: the running figure beside the refund panel (§10.3). */
export function returnedValue(
  lines: readonly ReturnLinePreview[],
  quantities: ReturnQuantities,
): string {
  return lines
    .reduce((sum, line) => sum.plus(lineValue(line, quantities[line.line_id] ?? "0")), ZERO)
    .round(2, ROUND_HALF_UP)
    .toFixed(2);
}

/** True when at least one line carries a quantity to return. */
export function hasSelection(
  lines: readonly ReturnLinePreview[],
  quantities: ReturnQuantities,
): boolean {
  return lines.some((line) => typedQuantity(quantities[line.line_id] ?? "0").gt(ZERO));
}

/**
 * The suggested split scaled to the selected value: each share `round_half_up(value x share /
 * suggested total)`, the residual cent given to the largest share, and zero shares dropped — the
 * same rule the server applies (spec §5, decision S10), so the panel and the document agree to the
 * cent when nothing is re-allocated.
 */
export function splitRefund(
  suggestions: readonly RefundSuggestion[],
  value: string,
): RefundSuggestion[] {
  const total = suggestions.reduce((sum, entry) => sum.plus(parseMoney(entry.amount)), ZERO);
  const amount = parseMoney(value);
  if (suggestions.length === 0 || !total.gt(ZERO) || !amount.gt(ZERO)) {
    return [];
  }

  const parts = suggestions.map((entry) => parseMoney(entry.amount).times(amount).div(total).round(2, ROUND_HALF_UP));
  const residual = amount.minus(parts.reduce((sum, part) => sum.plus(part), ZERO));
  if (!residual.eq(ZERO)) {
    // The largest share takes the rounding residual; the first suggestion wins a tie (S10).
    let largest = 0;
    suggestions.forEach((entry, index) => {
      if (parseMoney(entry.amount).gt(parseMoney(suggestions[largest]?.amount ?? "0"))) {
        largest = index;
      }
    });
    parts[largest] = (parts[largest] ?? ZERO).plus(residual).round(2, ROUND_HALF_UP);
  }

  return parts
    .map((part, index) => ({ method: suggestions[index]!.method, amount: part }))
    .filter((entry) => entry.amount.gt(ZERO))
    .map((entry) => ({ method: entry.method, amount: entry.amount.toFixed(2) }));
}

/** The refund panel's state as the operator holds it: a string per method, blank when unused. */
export type RefundInputs = Readonly<Record<string, string>>;

/** The suggested split as the panel's inputs. */
export function refundInputsOf(refunds: readonly RefundSuggestion[]): Record<string, string> {
  return Object.fromEntries(refunds.map((refund) => [refund.method, refund.amount]));
}

/** One typed refund amount as a decimal, or zero when blank, not money yet, or negative. */
function typedAmount(text: string | undefined): Big {
  const trimmed = (text ?? "").trim();
  if (trimmed === "" || !isMoneyString(trimmed)) {
    return ZERO;
  }
  const amount = parseMoney(trimmed);
  return amount.gt(ZERO) ? amount : ZERO;
}

/** What the refund rows add up to, as the panel shows it. */
export function refundTotal(inputs: RefundInputs): string {
  return Object.values(inputs)
    .reduce((sum, text) => sum.plus(typedAmount(text)), ZERO)
    .round(2, ROUND_HALF_UP)
    .toFixed(2);
}

/**
 * The refunds to post, or `null` when the panel still holds the suggestion.
 *
 * `null` is the important case: the caller omits `refunds` and the server applies its own split,
 * which is the only split that can be guaranteed to equal the telescoped value to the cent. Once
 * the operator edits a row the panel's numbers are theirs, and a total that no longer matches is
 * the server's `422 refund_mismatch` to refuse (decision S4).
 */
export function refundsToPost(inputs: RefundInputs, edited: boolean): ReturnRefund[] | null {
  if (!edited) {
    return null;
  }
  return Object.entries(inputs)
    .map(([method, text]) => ({ method: method as ReturnRefund["method"], amount: typedAmount(text) }))
    .filter((entry) => entry.amount.gt(ZERO))
    .map((entry) => ({ method: entry.method, amount: entry.amount.toFixed(2) }));
}

/**
 * The return body: every line with its quantity (0 for the untouched ones) and its restock
 * toggle, the operator's refunds when they re-allocated, and the reason (§5; PRD §10.5).
 */
export function returnPayload(
  preview: ReturnPreview,
  quantities: ReturnQuantities,
  restock: ReturnRestock,
  refunds: readonly ReturnRefund[] | null,
  reason: string,
): ReturnRequest {
  const lines: ReturnLineSelection[] = preview.lines.map((line) => ({
    line_id: line.line_id,
    qty: toQuantitySubmission(quantities[line.line_id] ?? "0"),
    restock: restock[line.line_id] ?? true,
  }));
  return {
    lines,
    ...(refunds === null ? {} : { refunds: refunds.map((entry) => ({ ...entry })) }),
    reason,
  };
}
