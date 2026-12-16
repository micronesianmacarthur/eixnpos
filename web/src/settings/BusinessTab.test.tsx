import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { manager, renderApp } from "../test/render";
import { BUSINESS, FIRST_RUN_DONE, LOCALISATION, LOCALISATION_OPTIONS } from "../test/settings";
import type { BusinessDraft, BusinessSettings } from "./api";
import { phoneForForm } from "./BusinessTab";

/**
 * The Business tab on a fresh install (app-settings PRD §1; spec §1, §5, §7).
 *
 * `StoreSettings.phone` seeds "—", the panel's *display* mark for "not set". The API returns it as
 * the value, so the tab must open the field empty instead of loading the mark into it: a Save with
 * the phone untouched has to be refused by the required rule, never store "—" as the shop's number.
 */

/** The seed's phone (`app_settings.models.SEED_PHONE`). */
const SEED_PHONE = "—";

/** The refusal an empty phone earns (`app_settings.validation.clean_phone`). */
const PHONE_REQUIRED = "Enter a phone number.";

/** The record the fake server holds, so a test can state what a refused save left behind. */
let record: BusinessSettings = BUSINESS;
/** Every business save the tab sent, in order. */
let saves: (BusinessDraft & { version: number })[] = [];

function serveBusiness(): void {
  record = { ...BUSINESS };
  saves = [];
  server.use(http.get(apiUrl("/settings/first-run"), () => HttpResponse.json(FIRST_RUN_DONE)));
  server.use(http.get(apiUrl("/settings/business"), () => HttpResponse.json(record)));
  server.use(
    http.patch(apiUrl("/settings/business"), async ({ request }) => {
      const body = (await request.json()) as BusinessDraft & { version: number };
      saves.push(body);
      if (body.phone.trim() === "") {
        return apiRefusal(422, "validation_error", "Some values need fixing.", {
          phone: PHONE_REQUIRED,
        });
      }
      record = {
        ...record,
        business_name: body.business_name,
        phone: body.phone,
        email: body.email === "" ? null : body.email,
        website: body.website === "" ? null : body.website,
        version: record.version + 1,
      };
      return HttpResponse.json(record);
    }),
  );
  server.use(http.get(apiUrl("/settings/localisation"), () => HttpResponse.json(LOCALISATION)));
  server.use(
    http.get(apiUrl("/settings/localisation/options"), () =>
      HttpResponse.json(LOCALISATION_OPTIONS),
    ),
  );
}

const asManager = () => ({ status: "authenticated" as const, user: manager({ id: 99 }) });

describe("the seed's not-set phone", () => {
  it("opens the field empty while the read still carries the mark", async () => {
    serveBusiness();
    renderApp({ route: "/settings", session: asManager() });

    const phone = await screen.findByLabelText("Phone");
    // The read is the seed's, untouched: readers and documents still see "not set".
    expect(record.phone).toBe(SEED_PHONE);
    // The form is the operator's, so the mark is not in it.
    expect(phone).toHaveValue("");
    // Nothing edited yet, so Save is inert — opening the tab alone writes nothing.
    expect(screen.getByTestId("settings-business-save")).toBeDisabled();
    expect(saves).toHaveLength(0);
  });

  it("refuses a save with the phone empty, with the required message", async () => {
    const user = userEvent.setup();
    serveBusiness();
    renderApp({ route: "/settings", session: asManager() });

    const name = await screen.findByLabelText("Business name");
    await user.clear(name);
    await user.type(name, "ACME STORE");
    await user.click(screen.getByTestId("settings-business-save"));

    await waitFor(() => expect(saves).toHaveLength(1));
    // The mark is not sent as the number: the empty field goes up as empty.
    expect(saves[0]?.phone).toBe("");
    expect(await screen.findByText(PHONE_REQUIRED)).toBeInTheDocument();
    expect(screen.queryByTestId("settings-business-saved")).not.toBeInTheDocument();
    // Refused, so the store keeps the honest "not set" mark rather than a blank.
    expect(record.phone).toBe(SEED_PHONE);
  });

  it("saves a typed number and shows it after a reload", async () => {
    const user = userEvent.setup();
    serveBusiness();
    const { unmount } = renderApp({ route: "/settings", session: asManager() });

    const phone = await screen.findByLabelText("Phone");
    await user.type(phone, "555-0100");
    await user.click(screen.getByTestId("settings-business-save"));

    await waitFor(() => expect(record.phone).toBe("555-0100"));
    expect(saves[0]?.phone).toBe("555-0100");
    expect(await screen.findByTestId("settings-business-saved")).toHaveTextContent(
      "Business info saved.",
    );
    unmount();

    // A reload reads the record the save wrote, not the seed.
    renderApp({ route: "/settings", session: asManager() });
    expect(await screen.findByLabelText("Phone")).toHaveValue("555-0100");
  });

  it("leaves email and website alone, mark or not", async () => {
    serveBusiness();
    record = {
      ...record,
      email: "SHOP@EXAMPLE.COM",
      website: "HTTPS://EXAMPLE.COM",
    };
    renderApp({ route: "/settings", session: asManager() });

    expect(await screen.findByLabelText("Phone")).toHaveValue("");
    // Those fields are nullable by design, not marked "not set": a value stays a value.
    expect(screen.getByLabelText("Email")).toHaveValue("SHOP@EXAMPLE.COM");
    expect(screen.getByLabelText("Website")).toHaveValue("HTTPS://EXAMPLE.COM");
  });
});

describe("phoneForForm", () => {
  it("empties the seed's mark and leaves every real number as it is", () => {
    expect(phoneForForm(SEED_PHONE)).toBe("");
    expect(phoneForForm("")).toBe("");
    expect(phoneForForm("555-0100")).toBe("555-0100");
    expect(phoneForForm("+691 320 1234")).toBe("+691 320 1234");
  });
});
