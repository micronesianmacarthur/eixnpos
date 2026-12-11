import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { UppercaseTextField } from "./UppercaseTextField";
import { CASE_PRESERVING_FIELDS, preservesCase, toUppercase } from "./uppercase";

/** base.md "Input conventions": uppercase as typed, except the four documented fields. */
function ControlledField({ field }: { field: string }) {
  const [value, setValue] = useState("");
  return <UppercaseTextField name={field} label={field} value={value} onValueChange={setValue} />;
}

describe("the uppercase-as-typed rule (frontend.md §7)", () => {
  it("uppercases an ordinary text field on every keystroke", async () => {
    render(<ControlledField field="product_name" />);

    await userEvent.type(screen.getByLabelText("product_name"), "oil 5l");

    expect(screen.getByLabelText("product_name")).toHaveValue("OIL 5L");
  });

  it.each([...CASE_PRESERVING_FIELDS])("leaves %s exactly as typed", async (field) => {
    const typed = "Mary.Jane+Tag@Example.COM";
    render(<ControlledField field={field} />);

    await userEvent.type(screen.getByLabelText(field), typed);

    expect(screen.getByLabelText(field)).toHaveValue(typed);
  });

  it("is one pure rule, so a new screen cannot add a fifth exception quietly", () => {
    expect(toUppercase("abc", "customer_name")).toBe("ABC");
    expect(toUppercase("abc", "username")).toBe("abc");
    expect(toUppercase("abc", "password")).toBe("abc");
    expect(toUppercase("abc", "email")).toBe("abc");
    expect(toUppercase("abc", "website")).toBe("abc");
    expect(preservesCase("notes")).toBe(false);
  });
});
