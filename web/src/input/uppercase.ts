/**
 * The uppercase-as-typed rule, in one place (frontend.md §7, base.md "Input conventions").
 *
 * Every text input is uppercased on keystroke as the operator types, because the shop's records
 * are read on a receipt and a shelf label, not typed into a form. The four documented exceptions
 * keep whatever case is entered, because their case is data: a **username** and a **password** are
 * credentials, an **email** address and a **website** URL both have case-sensitive parts.
 *
 * The rule lives here as one function plus one hook, so a new screen cannot add a fifth exception
 * by accident: a field not in the list is uppercased, and a field that needs to escape says so.
 */

/** base.md "Input conventions": the only fields whose case is kept. */
export const CASE_PRESERVING_FIELDS = ["username", "password", "email", "website"] as const;

export type CasePreservingField = (typeof CASE_PRESERVING_FIELDS)[number];

/** True for the four exceptions — the field's value is submitted exactly as typed. */
export function preservesCase(field: string): boolean {
  return (CASE_PRESERVING_FIELDS as readonly string[]).includes(field);
}

/**
 * The rule itself: uppercase unless the field is one of the four exceptions. Pure, so it can be
 * tested without a DOM and reused by a textarea, a controlled input or a test.
 */
export function toUppercase(value: string, field: string): string {
  return preservesCase(field) ? value : value.toUpperCase();
}

/**
 * What an input needs to follow the rule: `transform` for the value, and `autoCapitalize` so a
 * touch keyboard does not fight the operator on the fields that keep their case.
 */
export function useUppercaseInput(field: string): {
  transform: (value: string) => string;
  autoCapitalize: "characters" | "none";
} {
  return {
    transform: (value: string) => toUppercase(value, field),
    autoCapitalize: preservesCase(field) ? "none" : "characters",
  };
}
