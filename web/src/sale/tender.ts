/**
 * The tender split, as the till holds it (PRD §6; frontend.md §5).
 *
 * Four methods, at most one line each (`validation.clean_tenders` refuses a duplicate): cash,
 * card, cheque and on account. Only cash may over-tender, and the change it produces is what makes
 * `sum(amount) - sum(change_due)` settle the sale exactly — so `change_due` is only ever produced
 * for the cash line (§6.1, §6.2).
 *
 * Everything here is a **display and submission helper**, not an authority: the figures the
 * operator sees while typing are hints (frontend.md §5), and the server's `422 tender_mismatch` is
 * what decides whether the sale was paid. Amounts stay strings, parsed with big.js — no amount is
 * ever a JS `number` (ADR 0013).
 */

import Big from "big.js";

import { isMoneyString, parseMoney } from "../money/money";
import type { CompletionTender, CustomerHit, TenderMethod } from "./api";

/** The order the panel lists them in: cash first, credit last. */
export const TENDER_METHODS = ["CASH", "CARD", "CHEQUE", "ON_ACCOUNT"] as const;

export const TENDER_LABELS: Record<TenderMethod, string> = {
  CASH: "Cash",
  CARD: "Card",
  CHEQUE: "Cheque",
  ON_ACCOUNT: "On account",
};

/** What the operator has typed, per method. An empty string is "this method is not used". */
export type TenderInputs = Record<TenderMethod, string>;

export const EMPTY_TENDERS: TenderInputs = {
  CASH: "",
  CARD: "",
  CHEQUE: "",
  ON_ACCOUNT: "",
};

/** Every method but cash tenders the exact amount: only cash can carry change (PRD §6.1). */
const NON_CASH = ["CARD", "CHEQUE", "ON_ACCOUNT"] as const;

const ZERO = new Big(0);
const ROUND_HALF_UP = Big.roundHalfUp;

export type TenderSettlement = {
  /** What the tenders still owe after every line in, 2dp, never negative. */
  amountDue: string;
  /** Cash tendered over what the sale still needed: the change to hand back, 2dp. */
  changeDue: string;
  /** The non-cash lines' sum — they cannot over-tender, so this is also what cash must cover. */
  nonCash: string;
  /** What cash would have to be to settle the sale, 2dp (`total - nonCash`, floored at zero). */
  cashTarget: string;
  /** Methods whose text is neither empty nor a money string. */
  invalid: TenderMethod[];
  /** True once the non-cash lines alone are worth more than the sale. */
  nonCashExceeds: boolean;
  /** The split settles the sale to the cent and nothing needs fixing. */
  complete: boolean;
};

function typedAmount(text: string): Big | null {
  const trimmed = text.trim();
  if (trimmed === "") {
    return null;
  }
  return isMoneyString(trimmed) ? parseMoney(trimmed) : null;
}

/**
 * What the split still owes and what change it produces.
 *
 * An empty cash field means "the rest is cash at the counter": it submits the remainder rather
 * than nothing, which is the till's default and why a blank cash field still settles a cash sale.
 * The **amount due** is what has actually been tendered so far, so a card line typed on its own
 * leaves the cash portion visibly due; a non-empty cash field is the note the operator was handed,
 * so over-tendering it produces change. Every other method is capped by the sale, because only
 * cash may over-tender (PRD §6.1).
 */
export function settleTenders(total: string, inputs: TenderInputs): TenderSettlement {
  const totalValue = parseMoney(total);
  const invalid: TenderMethod[] = [];

  let nonCash = ZERO;
  for (const method of NON_CASH) {
    const value = typedAmount(inputs[method]);
    if (value === null && inputs[method].trim() !== "") {
      invalid.push(method);
      continue;
    }
    nonCash = nonCash.plus(value ?? ZERO);
  }

  const cash = typedAmount(inputs.CASH);
  if (cash === null && inputs.CASH.trim() !== "") {
    invalid.push("CASH");
  }

  const nonCashExceeds = nonCash.gt(totalValue);
  const cashTarget = nonCashExceeds ? ZERO : totalValue.minus(nonCash);
  const enteredCash = cash ?? ZERO;
  const applied = nonCash.plus(enteredCash.gt(cashTarget) ? cashTarget : enteredCash);
  const due = totalValue.minus(applied);
  const change = cash !== null && cash.gt(cashTarget) ? cash.minus(cashTarget) : ZERO;
  // A blank cash field is the promise to take the rest in cash, so it settles the sale; the
  // non-cash over-tender check above is what stops a blank field hiding a split that is too large.
  const settled = cash === null ? true : applied.gte(totalValue);

  return {
    amountDue: (due.gt(ZERO) ? due : ZERO).round(2, ROUND_HALF_UP).toFixed(2),
    changeDue: change.round(2, ROUND_HALF_UP).toFixed(2),
    nonCash: nonCash.round(2, ROUND_HALF_UP).toFixed(2),
    cashTarget: cashTarget.round(2, ROUND_HALF_UP).toFixed(2),
    invalid,
    nonCashExceeds,
    complete: invalid.length === 0 && !nonCashExceeds && settled,
  };
}

/**
 * The `tenders` array the completion posts: every method with money in it, in one stable order.
 *
 * The cash line carries `change_due` only when change is due, and no other line ever carries one —
 * the server refuses a field it cannot honour (`_clean_tender`). A blank cash field still produces
 * the exact amount (when there is anything left for cash to settle), which is how a card-only sale
 * posts one line.
 */
export function tenderLines(
  inputs: TenderInputs,
  settlement: TenderSettlement,
): CompletionTender[] {
  const lines: CompletionTender[] = [];
  const cash = typedAmount(inputs.CASH) ?? new Big(settlement.cashTarget);
  if (cash.gt(ZERO)) {
    const change = new Big(settlement.changeDue);
    lines.push({
      method: "CASH",
      amount: cash.toFixed(2),
      ...(change.gt(ZERO) ? { change_due: change.toFixed(2) } : {}),
    });
  }
  for (const method of NON_CASH) {
    const value = typedAmount(inputs[method]);
    if (value !== null && value.gt(ZERO)) {
      lines.push({ method, amount: value.toFixed(2) });
    }
  }
  return lines;
}

/** Why an On Account tender cannot be taken, or `null` when it can (PRD §5, §6.1). */
export type CreditIssue = "no_customer" | "no_credit" | "over_credit";

export function onAccountIssue(
  inputs: TenderInputs,
  customer: CustomerHit | null,
): CreditIssue | null {
  const value = typedAmount(inputs.ON_ACCOUNT);
  if (value === null || !value.gt(ZERO)) {
    return null;
  }
  if (customer === null) {
    return "no_customer";
  }
  if (!customer.credit_enabled) {
    return "no_credit";
  }
  if (value.gt(new Big(customer.available_credit))) {
    return "over_credit";
  }
  return null;
}
