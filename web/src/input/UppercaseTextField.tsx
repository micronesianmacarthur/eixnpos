/**
 * The text field that applies the uppercase-as-typed rule (frontend.md §7, base.md).
 *
 * A screen uses this instead of a bare MUI `TextField` for every text field whose case does not
 * matter; the four case-preserving fields (username, password, email, website) go through the same
 * component with their field name, which is what keeps the exception list in one place.
 *
 * The transform is length-preserving for the characters a product name or a customer name uses, so
 * the caret is put back where the operator left it rather than jumping to the end of the field.
 */

import TextField, { type TextFieldProps } from "@mui/material/TextField";
import { useCallback, useLayoutEffect, useRef } from "react";

import { useUppercaseInput } from "./uppercase";

export type UppercaseTextFieldProps = Omit<TextFieldProps, "value" | "onChange" | "name"> & {
  /** The field's name — the rule's key, and the form field's `name`. */
  name: string;
  value: string;
  onValueChange: (value: string) => void;
};

export function UppercaseTextField({
  name,
  value,
  onValueChange,
  inputRef: externalInputRef,
  ...textFieldProps
}: UppercaseTextFieldProps) {
  const { transform, autoCapitalize } = useUppercaseInput(name);
  const inputRef = useRef<HTMLInputElement | HTMLTextAreaElement>(null);
  const pendingCaret = useRef<number | null>(null);

  // The caret restore needs the real element; a screen that wants the field's focus keeps its own
  // ref (F1), so the two are fed from the one callback rather than fighting over `inputRef`.
  const assignInputRef = useCallback(
    (node: HTMLInputElement | HTMLTextAreaElement | null) => {
      inputRef.current = node;
      if (typeof externalInputRef === "function") {
        externalInputRef(node);
      } else if (externalInputRef) {
        (externalInputRef as { current: HTMLInputElement | HTMLTextAreaElement | null }).current =
          node;
      }
    },
    [externalInputRef],
  );

  useLayoutEffect(() => {
    const input = inputRef.current;
    if (input && pendingCaret.current !== null && document.activeElement === input) {
      input.setSelectionRange(pendingCaret.current, pendingCaret.current);
      pendingCaret.current = null;
    }
  });

  return (
    <TextField
      {...textFieldProps}
      name={name}
      value={value}
      inputRef={assignInputRef}
      slotProps={{ htmlInput: { autoCapitalize } }}
      onChange={(event) => {
        // Keep the caret where it was: uppercasing does not move characters around.
        pendingCaret.current = event.target.selectionStart;
        onValueChange(transform(event.target.value));
      }}
    />
  );
}
