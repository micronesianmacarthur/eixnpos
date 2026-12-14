import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiUrl, apiRefusal, errorEnvelope, server } from "../test/msw";
import { CATEGORIES, LOW, STOCKED, page } from "../test/inventory";
import { RECEIVING } from "../test/stock";
import { cashier, manager, renderApp } from "../test/render";

/**
 * `/inventory/receive` — the three cards and the rules the PRD states as requirements
 * (PRD §2.2-§2.8, spec §4, §8).
 *
 * The assertions that matter are on the **requests**: the search term the server is asked for, the
 * order the appended lines appear in the payload, the `update_master` flag per line, and the
 * owner's amount going out as typed so the server can cap it. A failed post is asserted as the
 * form it leaves behind: every row, every value, and the error bound to the field that caused it.
 */

let receipts: { body: any; key: string | null }[] = [];
let quickCreates: unknown[] = [];
let categoryCreates: { body: { name?: string }; key: string | null }[] = [];
let searchRequests: URL[] = [];
let prefillRequests: URL[] = [];
let createdSupplier: { id: number; name: string } | null = null;
let createdCategory: { id: number; name: string; is_archived: boolean } | null = null;

const SUPPLIERS = [
  { id: 4, name: "ACME SUPPLY" },
  { id: 5, name: "ISLAND IMPORTS" },
];

function serveReceiving(
  answer: () => ReturnType<typeof HttpResponse.json> = () =>
    HttpResponse.json(RECEIVING, { status: 201 }),
): void {
  server.use(
    http.post(apiUrl("/receivings"), async ({ request }) => {
      receipts.push({
        body: await request.json(),
        key: request.headers.get("Idempotency-Key"),
      });
      return answer();
    }),
  );
}

function serveSearch(): void {
  server.use(
    http.get(apiUrl("/products/search"), ({ request }) => {
      const url = new URL(request.url);
      searchRequests.push(url);
      const term = (url.searchParams.get("search") ?? "").toUpperCase();
      if (term.startsWith("WATER")) {
        return HttpResponse.json([STOCKED]);
      }
      if (term.startsWith("CRACK")) {
        return HttpResponse.json([LOW]);
      }
      return HttpResponse.json([]);
    }),
  );
}

beforeEach(() => {
  receipts = [];
  quickCreates = [];
  categoryCreates = [];
  searchRequests = [];
  prefillRequests = [];
  createdSupplier = null;
  createdCategory = null;

  server.use(
    http.get(apiUrl("/suppliers/options"), () =>
      HttpResponse.json(createdSupplier ? [...SUPPLIERS, createdSupplier] : SUPPLIERS),
    ),
  );
  server.use(
    http.get(apiUrl("/categories"), ({ request }) => {
      const status = new URL(request.url).searchParams.get("status");
      const all = createdCategory ? [...CATEGORIES, createdCategory] : CATEGORIES;
      return HttpResponse.json(
        status === "active"
          ? page(
              all.filter((category) => !category.is_archived),
              { page_size: 100 },
            )
          : page(all, { page_size: 100 }),
      );
    }),
  );
  server.use(
    http.post(apiUrl("/categories"), async ({ request }) => {
      categoryCreates.push({
        body: (await request.json()) as { name?: string },
        key: request.headers.get("Idempotency-Key"),
      });
      createdCategory = { id: 8, name: "FROZEN", is_archived: false };
      return HttpResponse.json(createdCategory, { status: 201 });
    }),
  );
  server.use(
    http.get(apiUrl("/products/retail-prefill"), ({ request }) => {
      const url = new URL(request.url);
      prefillRequests.push(url);
      return HttpResponse.json({ cost: url.searchParams.get("cost"), retail_price: "3.00" });
    }),
  );
  server.use(
    http.post(apiUrl("/suppliers/quick"), async ({ request }) => {
      quickCreates.push(await request.json());
      createdSupplier = { id: 9, name: "FRESH FARM" };
      return HttpResponse.json(
        { supplier: { id: 9, name: "FRESH FARM", display_name: "FRESH FARM" } },
        { status: 201 },
      );
    }),
  );
  serveSearch();
  serveReceiving();
});

/** Types into the card B search and waits for the server's hit to arrive. */
async function searchFor(user: ReturnType<typeof userEvent.setup>, term: string, sku: string) {
  await user.type(screen.getByLabelText("Search products"), term);
  return screen.findByTestId(`search-hit-${sku}`);
}

/** Reads the posted line at `index` from the last recording. */
function postedLine(index: number): any {
  const [receipt] = receipts.slice(-1);
  return receipt?.body.lines[index];
}

describe("the receive screen", () => {
  it("appends a searched product with the quantity left blank (PRD §2.6)", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/receive", session: { status: "authenticated", user: manager() } });

    const hit = await searchFor(user, "water", "bvr-0042");
    expect(within(hit).getByText("BOTTLED WATER")).toBeInTheDocument();
    // The result carries name, SKU, stock, minimum and both prices — the server's figures.
    expect(within(hit).getByText(/bvr-0042 · 24 · min 6/)).toBeInTheDocument();
    await waitFor(() => expect(within(hit).getByText("$1.20")).toBeInTheDocument());

    // The search is the server's, in upper case as typed, and only after two characters.
    await waitFor(() =>
      expect(searchRequests.at(-1)?.searchParams.get("search")).toBe("WATER"),
    );

    await user.click(hit);

    const row = await screen.findByTestId("receive-line-0");
    expect(within(row).getByTestId("line-product-chip-0")).toHaveTextContent("bvr-0042 BOTTLED WATER");
    expect(within(row).getByLabelText("Quantity")).toHaveValue("");
    expect(screen.getByTestId("item-count")).toHaveTextContent("1 item");
  });

  it("adds the first hit on Enter and returns focus to the search box", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/receive" });

    await searchFor(user, "water", "bvr-0042");
    const box = screen.getByLabelText("Search products");
    box.focus();
    await user.keyboard("{Enter}");

    await screen.findByTestId("receive-line-0");
    expect(box).toHaveFocus();
    expect(box).toHaveValue("");
  });

  it("says no products found on a miss", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/receive" });

    await user.type(screen.getByLabelText("Search products"), "zzz");

    expect(await screen.findByTestId("no-products")).toHaveTextContent("No products found.");
  });

  it("posts each line's Update master tick as the operator left it (PRD §2.7)", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/receive" });

    await user.click(screen.getByLabelText("Supplier"));
    await user.click(await screen.findByRole("option", { name: "ACME SUPPLY" }));
    await user.type(screen.getByLabelText("Supplier reference number"), "inv-77");

    await user.click(await searchFor(user, "water", "bvr-0042"));
    await user.click(await searchFor(user, "crack", "sna-0043"));

    const first = screen.getByTestId("receive-line-0");
    await user.type(within(first).getByLabelText("Quantity"), "12");
    await user.type(within(first).getByLabelText("Cost price"), "1.20");
    await user.type(within(first).getByLabelText("Retail price"), "2.00");

    const second = screen.getByTestId("receive-line-1");
    await user.type(within(second).getByLabelText("Quantity"), "3");
    await user.type(within(second).getByLabelText("Cost price"), "8.00");
    await user.type(within(second).getByLabelText("Retail price"), "10.00");
    // Untick the second row: the master must be left alone for that product only.
    await user.click(within(second).getByLabelText("Update master"));

    // The suggestion is the server's answer, never the browser's multiplication.
    await waitFor(() =>
      expect(within(first).getByTestId("retail-suggestion")).toHaveTextContent("Suggested: $3.00"),
    );

    expect(screen.getByTestId("total-cost")).toHaveTextContent("Total cost: $38.40");

    await user.click(screen.getByTestId("post-receive"));
    const dialog = await screen.findByTestId("confirm-receive");
    await user.click(within(dialog).getByTestId("confirm-receive-post"));

    await waitFor(() => expect(receipts).toHaveLength(1));
    const [receipt] = receipts;
    expect(receipt?.key).toBeTruthy();
    expect(receipt?.body).toEqual({
      supplier: 4,
      supplier_ref: "INV-77",
      lines: [
        {
          product: 42,
          qty: "12.000",
          unit_cost: "1.20",
          retail_price: "2.00",
          update_master: true,
        },
        {
          product: 43,
          qty: "3.000",
          unit_cost: "8.00",
          retail_price: "10.00",
          update_master: false,
        },
      ],
    });
  });

  it("accepts an omitted leading zero on a line, and posts the canonical amount", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/receive" });

    await user.click(screen.getByLabelText("Supplier"));
    await user.click(await screen.findByRole("option", { name: "ACME SUPPLY" }));

    await user.click(await searchFor(user, "water", "bvr-0042"));
    const row = screen.getByTestId("receive-line-0");
    await user.type(within(row).getByLabelText("Quantity"), "1");
    await user.type(within(row).getByLabelText("Cost price"), ".10");
    await user.type(within(row).getByLabelText("Retail price"), ".1");

    // Neither amount field refused the leading dot.
    expect(within(row).queryByText("Enter an amount like 12.50.")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("post-receive"));
    const dialog = await screen.findByTestId("confirm-receive");
    await user.click(within(dialog).getByTestId("confirm-receive-post"));

    await waitFor(() => expect(receipts).toHaveLength(1));
    expect(postedLine(0)).toMatchObject({ product: 42, unit_cost: "0.10", retail_price: "0.10" });
  });

  it("rehydrates every submitted row with its field errors on a failed post (PRD §2.8)", async () => {
    const user = userEvent.setup();
    serveReceiving(() =>
      apiRefusal(422, "validation_error", "The request is invalid.", {
        supplier: "Select an active supplier.",
        "lines[1].qty": "Enter a quantity greater than zero.",
      }),
    );
    renderApp({ route: "/inventory/receive" });

    await user.click(await searchFor(user, "water", "bvr-0042"));
    await user.click(await searchFor(user, "crack", "sna-0043"));

    const first = screen.getByTestId("receive-line-0");
    await user.type(within(first).getByLabelText("Quantity"), "12");
    await user.type(within(first).getByLabelText("Cost price"), "1.20");
    await user.type(within(first).getByLabelText("Retail price"), "2.00");

    const second = screen.getByTestId("receive-line-1");
    await user.type(within(second).getByLabelText("Quantity"), "0");
    await user.type(within(second).getByLabelText("Cost price"), "8.00");
    await user.type(within(second).getByLabelText("Retail price"), "10.00");

    await user.click(screen.getByTestId("post-receive"));
    const dialog = await screen.findByTestId("confirm-receive");
    await user.click(within(dialog).getByTestId("confirm-receive-post"));

    // Nothing resets: both products are still on their rows, with what was typed.
    await waitFor(() =>
      expect(screen.getByTestId("receive-line-1")).toHaveTextContent("Enter a quantity greater than zero."),
    );
    expect(screen.getByTestId("receive-line-0")).toHaveTextContent("bvr-0042 BOTTLED WATER");
    expect(screen.getByTestId("receive-line-1")).toHaveTextContent("sna-0043 SALTED CRACKERS");
    expect(within(screen.getByTestId("receive-line-0")).getByLabelText("Quantity")).toHaveValue("12");
    expect(within(screen.getByTestId("receive-line-1")).getByLabelText("Quantity")).toHaveValue("0");
    // The header's refusal is bound to the supplier field, not shown as a stray banner.
    expect(screen.getByLabelText("Supplier")).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByText("Select an active supplier.")).toBeInTheDocument(),
    );
    // And the client sent one request, keyed, not a second one behind the failure.
    expect(receipts).toHaveLength(1);
    expect(postedLine(0).product).toBe(42);
  });

  it("lets the server refuse the owner's amount — the input never pre-empts the cap", async () => {
    const user = userEvent.setup();
    serveReceiving(() =>
      apiRefusal(422, "validation_error", "The request is invalid.", {
        owner_contribution_amount: "The contribution cannot exceed the receiving total of 14.40.",
      }),
    );
    renderApp({ route: "/inventory/receive" });

    await user.click(await searchFor(user, "water", "bvr-0042"));
    const row = screen.getByTestId("receive-line-0");
    await user.type(within(row).getByLabelText("Quantity"), "12");
    await user.type(within(row).getByLabelText("Cost price"), "1.20");
    await user.type(within(row).getByLabelText("Retail price"), "2.00");

    await user.click(screen.getByTestId("owner-funded"));
    await user.type(screen.getByLabelText("Owner contribution amount"), "999");

    await user.click(screen.getByTestId("post-receive"));
    const dialog = await screen.findByTestId("confirm-receive");
    await user.click(within(dialog).getByTestId("confirm-receive-post"));

    await waitFor(() =>
      expect(
        screen.getByText("The contribution cannot exceed the receiving total of 14.40."),
      ).toBeInTheDocument(),
    );
    // The amount is sent as typed and stays typed: the server owns "<= the delivery total".
    expect(receipts[0]?.body.owner_contribution_amount).toBe("999");
    expect(screen.getByLabelText("Owner contribution amount")).toHaveValue("999");
  });

  it("shows the receiving summary and clears the form on success", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/receive" });

    await user.click(screen.getByLabelText("Supplier"));
    await user.click(await screen.findByRole("option", { name: "ACME SUPPLY" }));
    await user.click(await searchFor(user, "water", "bvr-0042"));
    const row = screen.getByTestId("receive-line-0");
    await user.type(within(row).getByLabelText("Quantity"), "12");
    await user.type(within(row).getByLabelText("Cost price"), "1.20");
    await user.type(within(row).getByLabelText("Retail price"), "2.00");

    await user.click(screen.getByTestId("post-receive"));
    await user.click(within(await screen.findByTestId("confirm-receive")).getByTestId("confirm-receive-post"));

    const summary = await screen.findByTestId("receiving-summary");
    expect(summary).toHaveTextContent("Receiving recorded");
    expect(summary).toHaveTextContent("ACME SUPPLY");
    expect(summary).toHaveTextContent("bvr-0042");
    await waitFor(() => expect(screen.getByTestId("summary-total")).toHaveTextContent("$38.40"));

    // The form is empty again: no rows, one blank line, no supplier.
    expect(screen.getByTestId("item-count")).toHaveTextContent("0 items");
    expect(screen.queryByTestId("line-product-chip-0")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Supplier")).toHaveValue("");
  });

  it("creates a supplier inline without losing the rows (suppliers spec §7)", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/receive" });

    await user.click(await searchFor(user, "water", "bvr-0042"));
    await user.click(screen.getByTestId("new-supplier"));
    const dialog = await screen.findByRole("dialog", { name: "New supplier" });
    await user.type(within(dialog).getByLabelText("Supplier name"), "fresh farm");
    await user.click(within(dialog).getByTestId("supplier-quick-save"));

    await waitFor(() => expect(quickCreates).toEqual([{ name: "FRESH FARM" }]));
    // The created supplier is selected in the header and the row survived the dialog.
    await waitFor(() => expect(screen.getByLabelText("Supplier")).toHaveValue("FRESH FARM"));
    expect(screen.getByTestId("receive-line-0")).toHaveTextContent("bvr-0042 BOTTLED WATER");

    // The picker was re-read, so the new supplier is offered, not merely displayed (spec §8).
    await user.click(screen.getByLabelText("Supplier"));
    expect(await screen.findByRole("option", { name: "FRESH FARM" })).toBeInTheDocument();
    await user.keyboard("{Escape}");

    // And the header is bound to the new row's id: the receiving posts it.
    const row = screen.getByTestId("receive-line-0");
    await user.type(within(row).getByLabelText("Quantity"), "12");
    await user.type(within(row).getByLabelText("Cost price"), "1.20");
    await user.type(within(row).getByLabelText("Retail price"), "2.00");

    await user.click(screen.getByTestId("post-receive"));
    await user.click(
      within(await screen.findByTestId("confirm-receive")).getByTestId("confirm-receive-post"),
    );

    await waitFor(() => expect(receipts).toHaveLength(1));
    expect(receipts[0]?.body.supplier).toBe(9);
  });

  it("binds an archived supplier's refusal to the picker (supplier_inactive, spec §9)", async () => {
    const user = userEvent.setup();
    serveReceiving(() =>
      HttpResponse.json(
        errorEnvelope("supplier_inactive", "ACME SUPPLY is archived; choose an active supplier."),
        { status: 422 },
      ),
    );
    renderApp({ route: "/inventory/receive" });

    await user.click(screen.getByLabelText("Supplier"));
    await user.click(await screen.findByRole("option", { name: "ACME SUPPLY" }));
    await user.click(await searchFor(user, "water", "bvr-0042"));
    const row = screen.getByTestId("receive-line-0");
    await user.type(within(row).getByLabelText("Quantity"), "12");
    await user.type(within(row).getByLabelText("Cost price"), "1.20");
    await user.type(within(row).getByLabelText("Retail price"), "2.00");

    await user.click(screen.getByTestId("post-receive"));
    await user.click(
      within(await screen.findByTestId("confirm-receive")).getByTestId("confirm-receive-post"),
    );

    await waitFor(() =>
      expect(screen.getByLabelText("Supplier")).toHaveAttribute("aria-invalid", "true"),
    );
    expect(screen.getByText(/ACME SUPPLY is archived; choose an active supplier\./)).toBeInTheDocument();
    // The supplier's id stayed selected: the operator changes it, nothing was cleared.
    expect(screen.getByLabelText("Supplier")).toHaveValue("ACME SUPPLY");
  });

  it("stacks a line into a card below 1024 px instead of clipping the row (§2.6)", async () => {
    const user = userEvent.setup();
    const matches = window.matchMedia;
    // The shell's own stub matches every min-width query; a narrow client is the opposite.
    window.matchMedia = (query: string) => ({
      ...matches(query),
      matches: !query.includes("min-width"),
    });
    try {
      renderApp({ route: "/inventory/receive" });
      await user.click(await searchFor(user, "water", "bvr-0042"));

      // No table headers, but the same row, the same fields and the same labels.
      expect(screen.queryByRole("columnheader")).not.toBeInTheDocument();
      const row = screen.getByTestId("receive-line-0");
      expect(within(row).getByTestId("line-product-chip-0")).toBeInTheDocument();
      expect(within(row).getByLabelText("Quantity")).toBeInTheDocument();
      expect(within(row).getByTestId("line-remove-0")).toBeInTheDocument();
    } finally {
      window.matchMedia = matches;
    }
  });

  it("is manager/admin only: a cashier's deep link renders /403", async () => {
    renderApp({
      route: "/inventory/receive",
      session: { status: "authenticated", user: cashier() },
    });

    expect(await screen.findByText("You are not allowed to do that")).toBeInTheDocument();
    expect(screen.queryByTestId("receive-header")).not.toBeInTheDocument();
  });
});

/**
 * The **+ Category** quick action (spec §8, §9; PRD §1.6): a name-only create that selects the
 * new row on its own line without touching the rest of the form, a duplicate that offers the
 * existing id instead of creating, and a refusal that stays in the dialog on its field.
 */
describe("the category quick-create", () => {
  /** Ticks **New product** on the line at `index` and returns its row. */
  async function newProductLine(user: ReturnType<typeof userEvent.setup>, index: number) {
    const row = screen.getByTestId(`receive-line-${index}`);
    await user.click(within(row).getByTestId(`line-new-${index}`));
    return row;
  }

  it("creates the category, selects it on that line and leaves the rest untouched", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/receive" });

    // The header and one existing-product row are already filled in.
    await user.click(screen.getByLabelText("Supplier"));
    await user.click(await screen.findByRole("option", { name: "ACME SUPPLY" }));
    await user.type(screen.getByLabelText("Supplier reference number"), "inv-77");
    await user.click(await searchFor(user, "water", "bvr-0042"));
    const first = screen.getByTestId("receive-line-0");
    await user.type(within(first).getByLabelText("Quantity"), "12");

    // A second, new-product row, with its name and a search term already typed.
    await user.click(screen.getByTestId("add-line"));
    const row = await newProductLine(user, 1);
    await user.type(within(row).getByLabelText("Product name"), "ice pops");
    await user.type(screen.getByLabelText("Search products"), "crack");

    await user.click(within(row).getByTestId("line-category-quick-1"));
    const dialog = await screen.findByRole("dialog", { name: "New category" });
    const name = within(dialog).getByRole("textbox", { name: "Category name" });
    await user.type(name, "frozen");
    // Names are uppercased as typed (frontend.md §7).
    expect(name).toHaveValue("FROZEN");
    await user.click(within(dialog).getByTestId("category-quick-save"));

    await waitFor(() =>
      expect(categoryCreates.map((entry) => entry.body)).toEqual([{ name: "FROZEN" }]),
    );
    // One intent, one key: the request carries the idempotency header (frontend.md §4).
    expect(categoryCreates[0]?.key).toBeTruthy();

    // The dialog closes and the category is selected on the line that opened it.
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "New category" })).not.toBeInTheDocument(),
    );
    await waitFor(() => expect(screen.getByTestId("line-category-1")).toHaveTextContent("FROZEN"));

    // Every other piece of the form kept its state: the other row, the header and the search.
    expect(screen.getByTestId("receive-line-0")).toHaveTextContent("bvr-0042 BOTTLED WATER");
    expect(within(first).getByLabelText("Quantity")).toHaveValue("12");
    expect(screen.getByLabelText("Supplier")).toHaveValue("ACME SUPPLY");
    expect(screen.getByLabelText("Supplier reference number")).toHaveValue("INV-77");
    expect(within(row).getByLabelText("Product name")).toHaveValue("ICE POPS");
    expect(screen.getByLabelText("Search products")).toHaveValue("CRACK");
    expect(screen.getByTestId("item-count")).toHaveTextContent("2 items");

    // The select was re-read, so the category is offered and not merely displayed.
    await user.click(within(row).getByRole("combobox", { name: "Category" }));
    expect(await screen.findByRole("option", { name: "FROZEN" })).toBeInTheDocument();
  });

  it("offers the existing category on a duplicate and creates nothing", async () => {
    const user = userEvent.setup();
    server.use(
      http.post(apiUrl("/categories"), async ({ request }) => {
        categoryCreates.push({
          body: (await request.json()) as { name?: string },
          key: request.headers.get("Idempotency-Key"),
        });
        return HttpResponse.json(
          {
            error: {
              code: "category_exists",
              message: "A category with this name already exists.",
              fields: { existing: { id: 1, name: "BEVERAGES" } },
            },
          },
          { status: 409 },
        );
      }),
    );
    renderApp({ route: "/inventory/receive" });

    const row = await newProductLine(user, 0);
    await user.click(within(row).getByTestId("line-category-quick-0"));
    const dialog = await screen.findByRole("dialog", { name: "New category" });
    // Trimmed and uppercased before it leaves the dialog.
    await user.type(within(dialog).getByRole("textbox", { name: "Category name" }), "beverages ");
    await user.click(within(dialog).getByTestId("category-quick-save"));

    expect(await within(dialog).findByText("BEVERAGES already exists.")).toBeInTheDocument();
    expect(categoryCreates.map((entry) => entry.body)).toEqual([{ name: "BEVERAGES" }]);

    await user.click(within(dialog).getByTestId("category-use-existing"));

    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "New category" })).not.toBeInTheDocument(),
    );
    await waitFor(() => expect(screen.getByTestId("line-category-0")).toHaveTextContent("BEVERAGES"));
    // **Use this category** selected the id the refusal named; nothing was created.
    expect(categoryCreates).toHaveLength(1);
    expect(createdCategory).toBeNull();
  });

  it("is absent on an existing-product line", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/receive" });

    await user.click(await searchFor(user, "water", "bvr-0042"));
    expect(
      within(screen.getByTestId("receive-line-0")).queryByTestId("line-category-quick-0"),
    ).not.toBeInTheDocument();

    // A new-product line is where the button lives (PRD §1.6).
    await user.click(screen.getByTestId("add-line"));
    const row = await newProductLine(user, 1);
    expect(within(row).getByTestId("line-category-quick-1")).toBeInTheDocument();
  });

  it("keeps the dialog open with a field error bound to the name", async () => {
    const user = userEvent.setup();
    server.use(
      http.post(apiUrl("/categories"), async ({ request }) => {
        categoryCreates.push({
          body: (await request.json()) as { name?: string },
          key: request.headers.get("Idempotency-Key"),
        });
        return apiRefusal(422, "validation_error", "Some values need fixing.", {
          name: "That name is reserved.",
        });
      }),
    );
    renderApp({ route: "/inventory/receive" });

    const row = await newProductLine(user, 0);
    await user.click(within(row).getByTestId("line-category-quick-0"));
    const dialog = await screen.findByRole("dialog", { name: "New category" });
    const name = within(dialog).getByRole("textbox", { name: "Category name" });
    await user.type(name, "frozen");
    await user.click(within(dialog).getByTestId("category-quick-save"));

    expect(await within(dialog).findByText("That name is reserved.")).toBeInTheDocument();
    // The dialog did not close, and the message is on the field rather than in a panel.
    expect(screen.getByRole("dialog", { name: "New category" })).toBeInTheDocument();
    expect(name).toHaveAttribute("aria-invalid", "true");
    expect(name).toHaveValue("FROZEN");
    expect(categoryCreates).toHaveLength(1);
  });
});
