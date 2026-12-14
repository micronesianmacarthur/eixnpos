/**
 * The repack screen's rules, pure and testable (inventory PRD §4.2-§4.7, spec §5, §8).
 *
 * The screen never computes a repack. Direction, ratio, the layers consumed, the layer created,
 * the resulting unit cost and the resulting on-hand all arrive in `POST /api/repacks/preview`,
 * which runs the same code the execution runs — so the numbers the operator approves are the
 * numbers written (PRD §4.7, spec §8). What lives here is wording and request shaping: the
 * direction's name in words, the quantity's label, the movement's two lines, and the mapping
 * definition's payload.
 */

import { isQuantityString, toQuantitySubmission } from "../quantity/quantity";
import type { NewChildDraft, RepackMapping, RepackMappingPayload, RepackPlan } from "./stockApi";

/** The two directions of one mapping — the only two values the API accepts (spec §5). */
export type Direction = "FORWARD" | "REVERSE";

export const DIRECTIONS: readonly Direction[] = ["FORWARD", "REVERSE"];

/**
 * Which side of one edge the working item is on (PRD §4.2: a mapping is one edge).
 *
 * A product in the middle of a chain is the child of one edge and the parent of another, so the
 * role is a property of the *edge*, never of the item: it is what names the direction in words.
 * `null` only for an edge that does not name the item on either side, which the filtered list
 * cannot produce.
 */
export type EdgeRole = "parent" | "child";

export function edgeRole(mapping: RepackMapping, itemId: number): EdgeRole | null {
  if (mapping.parent.id === itemId) {
    return "parent";
  }
  if (mapping.child.id === itemId) {
    return "child";
  }
  return null;
}

/**
 * The direction an edge starts in, from the item's role in it: the parent's edge is opened
 * forward and the child's is assembled in reverse (PRD §4.7 item 2). The toggle can still be
 * flipped — both labels belong to the same ratio — but the edge decides where it starts.
 */
export function directionForRole(role: EdgeRole | null): Direction {
  return role === "child" ? "REVERSE" : "FORWARD";
}

/** The direction's name in words, above the ratio (PRD §4.7 item 1). */
export function directionLabel(direction: Direction): string {
  return direction === "FORWARD" ? "Open a pack" : "Assemble packs";
}

/**
 * One direction option's text: the words and, once a mapping is known, the ratio in that
 * direction's order — `Open a pack — 1 PACK = 20 PIECES` (PRD §4.7 item 1, §4.6).
 *
 * Both labels are the server's, composed from the one stored ratio, so the two directions can
 * never be rendered from two numbers that disagree.
 */
export function directionOptionText(
  direction: Direction,
  mapping: { forward_label: string; reverse_label: string } | null,
): string {
  const label = directionLabel(direction);
  if (mapping === null) {
    return label;
  }
  return `${label} — ${direction === "FORWARD" ? mapping.forward_label : mapping.reverse_label}`;
}

/** The quantity's label: the `qty` input is always the packs figure (PRD §4.7 item 3). */
export function quantityLabel(direction: Direction): string {
  return direction === "FORWARD" ? "Packs to open" : "Packs to assemble";
}

/**
 * True when the preview's rounding remainder is worth a line: an exact division writes none
 * (`0`), and the movement's note carries it otherwise (PRD §3.3, spec §5).
 */
export function showsRemainder(value: string | null): boolean {
  return value !== null && !/^-?0(?:\.0+)?$/.test(value.trim());
}

/** A quantity the preview may be asked for: a 3dp quantity strictly above zero (spec §5). */
export function positiveQuantity(value: string): boolean {
  const trimmed = value.trim();
  if (!isQuantityString(trimmed)) {
    return false;
  }
  return !new RegExp("^0*(?:\\.0*)?$").test(trimmed);
}

/** The quantity as the wire wants it: 3dp when it is one, otherwise as typed for the server. */
export function quantityForRequest(value: string): string {
  const trimmed = value.trim();
  return isQuantityString(trimmed) ? toQuantitySubmission(trimmed) : trimmed;
}

/** One line of the preview's "the movement" block: a product, a sign and a quantity. */
export type MovementLine = { product: string; sign: "+" | "-"; qty: string };

/**
 * What moves, in the preview's own figures: the source loses `source_qty`, the destination gains
 * `destination_qty` (PRD §4.7 "the movement"). Forward names the parent first, reverse the child.
 * The quantity stays unsigned so it can go through the one quantity formatter (§5).
 */
export function movementLines(plan: RepackPlan): MovementLine[] {
  const parent = plan.parent?.name ?? "Parent";
  const child = plan.child?.name ?? "Child";
  const source = plan.source_qty ?? "0";
  const destination = plan.destination_qty ?? "0";
  if (plan.direction === "FORWARD") {
    return [
      { product: parent, sign: "-", qty: source },
      { product: child, sign: "+", qty: destination },
    ];
  }
  return [
    { product: parent, sign: "+", qty: destination },
    { product: child, sign: "-", qty: source },
  ];
}

/** The inline create's new-child fields as the form holds them: strings exactly as typed. */
export type NewChildForm = {
  name: string;
  category: number | null;
  cost_price: string;
  retail_price: string;
};

/** The inline mapping create's state: a child (existing or new) and the one stored ratio. */
export type MappingDraft = {
  /** An existing, active, unmapped child product. */
  child_id: number | null;
  new_child: NewChildForm;
  /** Child units per 1 parent unit, as typed (PRD §4.6, `clean_ratio`). */
  ratio: string;
};

/** A fresh inline-create state: 1 parent unit, the child not chosen yet. */
export function emptyMappingDraft(): MappingDraft {
  return {
    child_id: null,
    new_child: { name: "", category: null, cost_price: "", retail_price: "" },
    ratio: "",
  };
}

/**
 * The mapping definition's body, or `null` when the form has nothing to send yet.
 *
 * Exactly one of `child_id` and `child` goes out (spec §7): a screen that sent both is a refusal,
 * not a merge. Prices on a new child are optional (PRD §1.3: a child awaiting a mapping may be
 * created without them), so blank ones are omitted rather than sent as empty strings.
 */
export function mappingPayload(
  parentId: number,
  draft: MappingDraft,
): RepackMappingPayload | null {
  const ratio = draft.ratio.trim();
  if (ratio === "") {
    return null;
  }
  if (draft.child_id !== null) {
    return { parent: parentId, ratio, child_id: draft.child_id };
  }
  const name = draft.new_child.name.trim();
  if (name === "") {
    return null;
  }
  const child: NewChildDraft = { name, category: draft.new_child.category };
  if (draft.new_child.cost_price.trim() !== "") {
    child.cost_price = draft.new_child.cost_price.trim();
  }
  if (draft.new_child.retail_price.trim() !== "") {
    child.retail_price = draft.new_child.retail_price.trim();
  }
  return { parent: parentId, ratio, child };
}

/**
 * Both readings of the ratio as it is typed, so an ambiguous ratio cannot be saved (PRD §4.6,
 * §4.7 item 2). `null` until there is a ratio and a child name to put in the sentence.
 */
export function typedDirections(
  parentName: string,
  childName: string,
  ratio: string,
): { forward: string; reverse: string } | null {
  const trimmed = ratio.trim();
  if (trimmed === "" || childName.trim() === "") {
    return null;
  }
  return {
    forward: `1 ${parentName} = ${trimmed} ${childName}`,
    reverse: `${trimmed} ${childName} = 1 ${parentName}`,
  };
}
