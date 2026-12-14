/**
 * The receive form's rules, pure and testable (inventory PRD §2.3-§2.8, spec §4, §8).
 *
 * Rows live in the screen's local state keyed by a **client id**, and the server treats those ids
 * as untrusted: a refusal comes back addressed at the row's *position* in the submitted array
 * (`lines[2].qty`), so `lineIssues` maps a position back to the client id it was sent from. That
 * mapping is what lets a failed post rehydrate the submitted rows with their field errors instead
 * of resetting the form (PRD §2.8).
 *
 * Nothing here decides a business rule: the supplier's activity, `qty > 0`, a cost of zero or
 * more, and the owner contribution's cap are the server's (spec §4). The two things computed
 * locally are the display-only total cost (a hint, never submitted, frontend.md §5) and the
 * blank-line skip the PRD asks for ("fully blank lines are ignored at post").
 */

import Big from "big.js";

import { isMoneyString, parseMoney } from "../money/money";
import { isQuantityString, toQuantitySubmission } from "../quantity/quantity";
import type { Product } from "./api";
import type { ReceivingLinePayload, ReceivingPayload } from "./stockApi";

/** Which half of a row's product cell is showing (PRD §2.4). */
export type LineMode = "existing" | "new";

/** One row of Card C, before it is a request: strings exactly as typed. */
export type ReceiveLine = {
  /** The client id. Stable across a failed post, so a row keeps its error and its values. */
  key: string;
  mode: LineMode;
  /** The chosen catalogue product in existing mode. */
  product: Product | null;
  /** A new-product line's name; null-product lines only. */
  name: string;
  /** A new-product line's category id, as a string for the select. */
  category: string;
  qty: string;
  unit_cost: string;
  retail_price: string;
  min_stock_level: string;
  update_master: boolean;
};

/** Card A: who the delivery came from and what the owner funded (PRD §2.3). */
export type ReceiveHeader = {
  supplier: number | null;
  supplier_ref: string;
  owner_funded: boolean;
  owner_amount: string;
};

let nextKey = 0;

/** A fresh client id. Minted where a row is created, never during render. */
export function newLineKey(): string {
  nextKey += 1;
  return `line-${nextKey}`;
}

/** Card A's initial state. */
export function emptyHeader(): ReceiveHeader {
  return { supplier: null, supplier_ref: "", owner_funded: false, owner_amount: "" };
}

/**
 * A row. A product makes it an existing-product line (what a search hit appends); nothing makes
 * an empty row the operator fills in. Quantity is deliberately empty either way — filling from
 * search leaves it blank on purpose (PRD §2.6).
 */
export function newLine(product: Product | null = null): ReceiveLine {
  return {
    key: newLineKey(),
    mode: "existing",
    product,
    name: "",
    category: "",
    qty: "",
    unit_cost: "",
    retail_price: "",
    min_stock_level: "",
    update_master: true,
  };
}

/** A row the operator never touched: no product, no name and no number. Dropped at post. */
export function isBlankLine(line: ReceiveLine): boolean {
  return (
    line.product === null &&
    line.name.trim() === "" &&
    line.qty.trim() === "" &&
    line.unit_cost.trim() === "" &&
    line.retail_price.trim() === "" &&
    line.min_stock_level.trim() === ""
  );
}

/** A quantity as the wire wants it: 3dp when it is one, otherwise as typed (the server judges). */
function wireQuantity(value: string): string {
  const trimmed = value.trim();
  return isQuantityString(trimmed) ? toQuantitySubmission(trimmed) : trimmed;
}

/**
 * A line amount as the wire wants it: its 2dp form when it is one, otherwise as typed (the server
 * judges). `.10` and `1.2` are amounts, so they leave as `0.10` and `1.20` (base.md "Money
 * conventions"); junk is left as typed for the server to refuse.
 */
function wireMoney(value: string): string {
  const trimmed = value.trim();
  return isMoneyString(trimmed) ? parseMoney(trimmed).toFixed(2) : trimmed;
}

/**
 * One row as the server's `_clean_line` reads it: an existing product OR a new one's fields.
 *
 * The two modes are exclusive on the wire as well — an existing-product line sends no `category`
 * and a new-product line sends no `product` (spec §4 refuses "both"). `update_master` is always
 * sent so the operator's tick is visible in the payload (PRD §2.7); a new-product line always
 * establishes its master, which the server enforces.
 */
export function linePayload(line: ReceiveLine): ReceivingLinePayload {
  const shared = {
    qty: wireQuantity(line.qty),
    unit_cost: wireMoney(line.unit_cost),
    retail_price: wireMoney(line.retail_price),
    update_master: line.update_master,
    ...(line.min_stock_level.trim() === "" ? {} : { min_stock_level: line.min_stock_level.trim() }),
  };
  if (line.mode === "new") {
    return {
      ...shared,
      name: line.name.trim(),
      ...(line.category === "" ? {} : { category: Number(line.category) }),
    };
  }
  return { ...shared, ...(line.product === null ? {} : { product: line.product.id }) };
}

/** The post body plus the client ids in submission order — the index a refusal is addressed at. */
export type ReceivingSubmission = { payload: ReceivingPayload; submitted: string[] };

/**
 * Card A + Card C as `POST /api/receivings` takes them, or `null` when every row is blank.
 *
 * Blank rows are dropped before submission (PRD §2.6), so `submitted` records the rows that went
 * to the server **in the order they went**; a `lines[i].qty` error is addressed to
 * `submitted[i]`, not to the row's position on screen.
 */
export function buildReceiving(
  header: ReceiveHeader,
  lines: readonly ReceiveLine[],
): ReceivingSubmission | null {
  const kept = lines.filter((line) => !isBlankLine(line));
  if (kept.length === 0) {
    return null;
  }
  const payload: ReceivingPayload = {
    supplier: header.supplier,
    lines: kept.map((line) => linePayload(line)),
  };
  const reference = header.supplier_ref.trim();
  if (reference !== "") {
    payload.supplier_ref = reference;
  }
  // The amount is sent exactly as typed: the server caps it at the delivery total (PRD §6.3), and
  // the input must not pre-empt that rule by refusing a figure it cannot check.
  if (header.owner_funded && header.owner_amount.trim() !== "") {
    payload.owner_contribution_amount = header.owner_amount.trim();
  }
  return { payload, submitted: kept.map((line) => line.key) };
}

/** One refusal, addressed at a row that was submitted. `field` is `""` for a row-level error. */
export type LineIssue = { key: string; field: string; message: string };

/**
 * The `lines[i].<field>` refusals, bound to the client ids that were sent (spec §4, PRD §2.8).
 *
 * A position the client did not submit is ignored rather than guessed at — the server never sees
 * client keys, so an index is all it can speak, and one based on a different array is not ours.
 */
export function lineIssues(
  fields: Readonly<Record<string, string>>,
  submitted: readonly string[],
): LineIssue[] {
  const issues: LineIssue[] = [];
  for (const [name, message] of Object.entries(fields)) {
    const match = /^lines\[(\d+)\](?:\.(\w+))?$/.exec(name);
    if (!match) {
      continue;
    }
    const index = Number(match[1]);
    const key = submitted[index];
    if (key === undefined) {
      continue;
    }
    issues.push({ key, field: match[2] ?? "", message });
  }
  return issues;
}

/** The refusals that belong to Card A, plus a form-level `lines` refusal. */
export function headerIssues(fields: Readonly<Record<string, string>>): {
  header: Record<string, string>;
  form: string | null;
} {
  const header: Record<string, string> = {};
  for (const name of ["supplier", "supplier_ref", "owner_contribution_amount"]) {
    const message = fields[name];
    if (message) {
      header[name] = message;
    }
  }
  return { header, form: fields.lines ?? null };
}

/**
 * The display-only footer total: quantity × cost across the rows, 2dp (PRD §2.6).
 *
 * A hint, never submitted — the server recomputes the delivery's total from its own lines
 * (frontend.md §5). A row whose numbers are not yet numbers is skipped rather than guessed at.
 */
export function totalCostHint(lines: readonly ReceiveLine[]): string {
  let total = new Big(0);
  for (const line of lines) {
    const qty = line.qty.trim();
    const cost = line.unit_cost.trim();
    if (!isQuantityString(qty) || !isMoneyString(cost)) {
      continue;
    }
    total = total.plus(new Big(qty).times(new Big(cost)));
  }
  return total.toFixed(2);
}
