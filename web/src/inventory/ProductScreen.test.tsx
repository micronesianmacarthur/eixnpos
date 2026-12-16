import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import {
  ARCHIVED,
  CATEGORY_PAGE,
  MOVEMENT_PAGE,
  NON_STOCK,
  PASS_THROUGH,
  STOCKED,
  SUPPLIER_PAGE,
  VALUATION,
  VALUATION_EMPTY,
  movement,
  movementLine,
  page,
  product,
} from "../test/inventory";
import { cashier, renderApp } from "../test/render";
import type { Movement, Page, Product } from "./api";

/**
 * `/inventory/products/:id` — the product page, its edit form, the ledger and the valuation
 * (inventory PRD §1.3-§1.5, §3.4; spec §7-§8).
 *
 * The screen is asserted at the MSW boundary: the payload is the server's, so the tests check
 * that the page renders it, that the form's save carries the version and no tax field, that a
 * stale version is the `409` panel with Refresh, and that archive/restore require a reason bound
 * to its input. The cashier's view and the server's `403` are the role half.
 */

let movementRequests: URL[] = [];
let patchBodies: unknown[] = [];
let archiveBodies: unknown[] = [];
let restoreBodies: unknown[] = [];
let prefillRequests: URL[] = [];
let productReads = 0;

/** Serve one product and its two stock cards; `current` lets a write change the next read. */
function serveDetail(
  initial: Product,
  options: { movements?: (url: URL) => Page<Movement> } = {},
): { get row(): Product; set row(value: Product) } {
  let current = initial;
  server.use(
    http.get(apiUrl(`/products/${initial.id}`), () => {
      productReads += 1;
      return HttpResponse.json(current);
    }),
  );
  server.use(
    http.get(apiUrl(`/products/${initial.id}/movements`), ({ request }) => {
      const url = new URL(request.url);
      movementRequests.push(url);
      if (options.movements) {
        return HttpResponse.json(options.movements(url));
      }
      return HttpResponse.json(current.kind === "STOCKED" ? MOVEMENT_PAGE : page([]));
    }),
  );
  server.use(
    http.get(apiUrl("/inventory/valuation"), () =>
      HttpResponse.json(current.kind === "STOCKED" ? VALUATION : VALUATION_EMPTY),
    ),
  );
  return {
    get row() {
      return current;
    },
    set row(value: Product) {
      current = value;
    },
  };
}

async function showsText(testId: string, text: string): Promise<void> {
  await waitFor(() => expect(screen.getByTestId(testId)).toHaveTextContent(text));
}

/**
 * A sale that drew on four FIFO layers — four movements written, one document read (PRD §3.4).
 *
 * The response is already folded: `qty_delta` is `-4` and `on_hand_after` is the last layer's,
 * while the four layers sit nested oldest first for the row's expansion.
 */
function fourLayerSale(): Movement {
  return movement({
    at: "2026-12-11T09:05:00+11:00",
    qty_delta: "-4.000",
    source_type: "SALE",
    source_id: 88,
    on_hand_after: "18.000",
    operator_id: 3,
    operator_name: "Carl Cashier",
    note: "SALE 000124",
    movements: [
      movementLine({ id: 701, at: "2026-12-11T09:05:00+11:00", qty_delta: "-1.000", on_hand_after: "21.000" }),
      movementLine({ id: 702, at: "2026-12-11T09:05:00+11:00", qty_delta: "-1.000", on_hand_after: "20.000" }),
      movementLine({ id: 703, at: "2026-12-11T09:05:00+11:00", qty_delta: "-1.000", on_hand_after: "19.000" }),
      movementLine({ id: 704, at: "2026-12-11T09:05:00+11:00", qty_delta: "-1.000", on_hand_after: "18.000" }),
    ],
  });
}

/** The void of that sale: its own document, its own `+4` line, never merged with the sale. */
function saleVoid(): Movement {
  return movement({
    at: "2026-12-11T09:20:00+11:00",
    qty_delta: "4.000",
    source_type: "SALE_VOID",
    source_id: 88,
    on_hand_after: "22.000",
    operator_id: 2,
    operator_name: "Mary Manager",
    note: "VOID OF SALE 000124",
    movements: [
      movementLine({ id: 711, at: "2026-12-11T09:20:00+11:00", qty_delta: "1.000", on_hand_after: "19.000" }),
      movementLine({ id: 712, at: "2026-12-11T09:20:00+11:00", qty_delta: "1.000", on_hand_after: "20.000" }),
      movementLine({ id: 713, at: "2026-12-11T09:20:00+11:00", qty_delta: "1.000", on_hand_after: "21.000" }),
      movementLine({ id: 714, at: "2026-12-11T09:20:00+11:00", qty_delta: "1.000", on_hand_after: "22.000" }),
    ],
  });
}

beforeEach(() => {
  movementRequests = [];
  patchBodies = [];
  archiveBodies = [];
  restoreBodies = [];
  prefillRequests = [];
  productReads = 0;

  // The edit form's Suggested: $x hint reads this (PRD §1.3); the figure is the server's.
  server.use(
    http.get(apiUrl("/products/retail-prefill"), ({ request }) => {
      const url = new URL(request.url);
      prefillRequests.push(url);
      return HttpResponse.json({ cost: url.searchParams.get("cost"), retail_price: "3.00" });
    }),
  );

  server.use(
    http.get(apiUrl("/categories"), () =>
      HttpResponse.json(page(CATEGORY_PAGE.results.filter((row) => !row.is_archived), { page_size: 100 })),
    ),
  );
  server.use(http.get(apiUrl("/suppliers"), () => HttpResponse.json(SUPPLIER_PAGE)));
  server.use(
    http.get(apiUrl("/suppliers/:id"), () =>
      HttpResponse.json({ id: 4, name: "ACME SUPPLY", is_active: true, status: "ACTIVE" }),
    ),
  );
});

describe("the product page", () => {
  it("prints the master data, the FIFO value and the ledger of a stocked product", async () => {
    serveDetail(STOCKED);
    renderApp({ route: "/inventory/products/42" });

    await screen.findByTestId("product-card");
    expect(screen.getByTestId("field-name")).toHaveTextContent("BOTTLED WATER");
    expect(screen.getByTestId("field-sku")).toHaveTextContent("bvr-0042");
    expect(screen.getByTestId("field-category")).toHaveTextContent("BEVERAGES");
    // The supplier id is resolved to the name every role may read.
    await showsText("field-supplier", "ACME SUPPLY");
    // The tax band is shown read-only; there is no tax control anywhere on the form (PRD §1.2).
    expect(screen.getByTestId("field-tax-category")).toHaveTextContent("Reference #1");
    await showsText("field-cost", "$1.20");
    await showsText("field-retail", "$2.00");
    expect(screen.getByTestId("field-on-hand")).toHaveTextContent("24");
    expect(screen.getByTestId("field-minimum")).toHaveTextContent("6");

    await showsText("valuation-qty", "24");
    await showsText("valuation-value", "$28.80");

    // One line per document: the receive and the sale, newest first (PRD §3.4).
    const rows = await screen.findAllByTestId("movement-row");
    expect(rows).toHaveLength(2);
    const [newest, sale] = rows as [HTMLElement, HTMLElement];
    expect(within(newest).getByText("Mary Manager")).toBeInTheDocument();
    expect(within(newest).getByText("Receive")).toBeInTheDocument();
    expect(within(newest).getByTestId("movement-delta")).toHaveTextContent("+10");
    expect(within(sale).getByText("Carl Cashier")).toBeInTheDocument();
    expect(within(sale).getByTestId("movement-delta")).toHaveTextContent("-2");
    expect(screen.getByTestId("movements-position")).toHaveTextContent("Rows 1–10 of 12");
    expect(screen.getByTestId("movements-position")).toHaveTextContent("Page 1 of 2");
  });

  it("pages the ledger through the server's own page parameter", async () => {
    const user = userEvent.setup();
    serveDetail(STOCKED, {
      movements: (url) =>
        url.searchParams.get("page") === "2"
          ? page([movement({ source_id: 77, note: "PAGE TWO" })], {
              count: 12,
              page: 2,
              pages: 2,
            })
          : MOVEMENT_PAGE,
    });
    renderApp({ route: "/inventory/products/42" });
    await screen.findAllByTestId("movement-row");

    await user.click(screen.getByTestId("movements-next"));
    await waitFor(() => expect(movementRequests.at(-1)?.searchParams.get("page")).toBe("2"));
    // A page is documents: page two's only document is one row.
    const secondPage = await screen.findAllByTestId("movement-row");
    expect(secondPage).toHaveLength(1);
    expect(within(secondPage[0] as HTMLElement).getByText("PAGE TWO")).toBeInTheDocument();
  });

  /**
   * A sale that consumed four layers is one line at `-4`; the four movements are the expansion's
   * rows (PRD §3.4, spec §9 "Movement grouping").
   */
  it("reads a sale over four layers as one line at -4, its layers behind an expansion", async () => {
    const user = userEvent.setup();
    serveDetail(STOCKED, { movements: () => page([fourLayerSale()]) });
    renderApp({ route: "/inventory/products/42" });

    const rows = await screen.findAllByTestId("movement-row");
    expect(rows).toHaveLength(1);
    const row = rows[0] as HTMLElement;
    // The summed change is the response's `qty_delta`, not four lines the client added up.
    expect(within(row).getByTestId("movement-delta")).toHaveTextContent("-4");
    expect(within(row).getByTestId("movement-cost")).toHaveTextContent("$1.20");
    expect(screen.queryByTestId("movement-layers")).not.toBeInTheDocument();

    const expand = within(row).getByRole("button", { name: "Show 4 layers" });
    expect(expand).toHaveAttribute("aria-expanded", "false");
    await user.click(expand);

    expect(expand).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("movement-layers")).toBeInTheDocument();
    const layers = screen.getAllByTestId("movement-layer");
    expect(layers).toHaveLength(4);
    // Every layer keeps its own time, change, cost and resulting on-hand.
    const first = layers[0] as HTMLElement;
    expect(within(first).getByText("11 Dec 2026, 09:05")).toBeInTheDocument();
    expect(within(first).getByText("-1")).toBeInTheDocument();
    expect(within(first).getByText("$1.20")).toBeInTheDocument();
    expect(within(first).getByText("21")).toBeInTheDocument();
    expect(within(layers[3] as HTMLElement).getByText("18")).toBeInTheDocument();

    // The control closes again, and the layers leave with it.
    await user.click(expand);
    expect(expand).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByTestId("movement-layers")).not.toBeInTheDocument();
  });

  it("keeps the void that reverses the sale as its own +4 line", async () => {
    serveDetail(STOCKED, { movements: () => page([saleVoid(), fourLayerSale()]) });
    renderApp({ route: "/inventory/products/42" });

    const rows = await screen.findAllByTestId("movement-row");
    expect(rows).toHaveLength(2);
    expect(rows.map((row) => within(row).getByTestId("movement-delta").textContent)).toEqual([
      "+4",
      "-4",
    ]);
    expect(within(rows[0] as HTMLElement).getByText("Sale void")).toBeInTheDocument();
    expect(within(rows[1] as HTMLElement).getByText("Sale")).toBeInTheDocument();
    // Neither document swallowed the other: each carries its own four layers.
    expect(
      within(rows[0] as HTMLElement).getByRole("button", { name: "Show 4 layers" }),
    ).toBeInTheDocument();
    expect(
      within(rows[1] as HTMLElement).getByRole("button", { name: "Show 4 layers" }),
    ).toBeInTheDocument();
  });

  it("says mixed when a document's layers disagree on cost, and — when it has none", async () => {
    const mixed = movement({
      at: "2026-12-10T16:00:00+11:00",
      qty_delta: "-2.000",
      source_type: "ADJUSTMENT",
      source_id: 31,
      unit_cost: null,
      on_hand_after: "13.000",
      movements: [
        movementLine({ id: 801, at: "2026-12-10T16:00:00+11:00", qty_delta: "-1.000", unit_cost: "1.20", on_hand_after: "14.000" }),
        movementLine({ id: 802, at: "2026-12-10T16:00:00+11:00", qty_delta: "-1.000", unit_cost: "1.35", on_hand_after: "13.000" }),
      ],
    });
    const noCost = movement({
      at: "2026-12-09T08:00:00+11:00",
      qty_delta: "5.000",
      source_type: "OPENING_STOCK",
      source_id: null,
      unit_cost: null,
      on_hand_after: "30.000",
      movements: [
        movementLine({ id: 811, at: "2026-12-09T08:00:00+11:00", qty_delta: "5.000", unit_cost: null, on_hand_after: "30.000" }),
      ],
    });
    serveDetail(STOCKED, { movements: () => page([mixed, noCost]) });
    renderApp({ route: "/inventory/products/42" });

    const rows = await screen.findAllByTestId("movement-row");
    expect(rows).toHaveLength(2);
    // Never an average: two different costs read as "mixed", not (1.20 + 1.35) / 2.
    expect(within(rows[0] as HTMLElement).getByTestId("movement-cost")).toHaveTextContent("mixed");
    expect(within(rows[1] as HTMLElement).getByTestId("movement-cost")).toHaveTextContent("—");
  });

  it("offers no expansion on a document written as a single movement", async () => {
    serveDetail(STOCKED);
    renderApp({ route: "/inventory/products/42" });

    const rows = await screen.findAllByTestId("movement-row");
    const receive = rows[0] as HTMLElement;
    // Nothing behind the row, so nothing to open — and no control to suggest otherwise.
    expect(within(receive).queryByRole("button")).not.toBeInTheDocument();
    expect(within(receive).queryByTestId("movement-expand")).not.toBeInTheDocument();
    expect(screen.queryByTestId("movement-layers")).not.toBeInTheDocument();
  });

  it("shows a non-stock product without stock figures, valuation or ledger", async () => {
    serveDetail(NON_STOCK);
    renderApp({ route: "/inventory/products/44" });

    await screen.findByTestId("product-card");
    expect(screen.getByTestId("no-stock-figures")).toHaveTextContent(
      "Stock is not tracked for a non-stock product",
    );
    expect(screen.queryByTestId("field-on-hand-row")).not.toBeInTheDocument();
    expect(screen.queryByTestId("valuation-card")).not.toBeInTheDocument();
    expect(screen.queryByTestId("movements-card")).not.toBeInTheDocument();
    expect(screen.getByTestId("field-pass-through")).toHaveTextContent("No");
  });

  it("says a pass-through token sells at cost (PRD §1.1, §7)", async () => {
    serveDetail(PASS_THROUGH);
    renderApp({ route: "/inventory/products/45" });

    await screen.findByTestId("product-card");
    expect(screen.getByTestId("field-pass-through")).toHaveTextContent(
      "Yes — sold at cost, zero margin",
    );
    expect(screen.getByText("PASS-THROUGH")).toBeInTheDocument();
  });

  it("has no tax-category control in the form, and saves without one", async () => {
    const user = userEvent.setup();
    serveDetail(STOCKED);
    server.use(
      http.patch(apiUrl("/products/42"), async ({ request }) => {
        patchBodies.push(await request.json());
        return HttpResponse.json({ ...STOCKED, name: "SPARKLING WATER", version: 4 });
      }),
    );
    renderApp({ route: "/inventory/products/42?edit=1" });

    const form = await screen.findByTestId("edit-form");
    expect(within(form).queryByLabelText(/tax/i)).not.toBeInTheDocument();
    expect(within(form).queryByText(/tax category/i)).not.toBeInTheDocument();

    const name = within(form).getByRole("textbox", { name: "Name" });
    await user.clear(name);
    await user.type(name, "sparkling water");
    await user.click(screen.getByTestId("save-product"));

    await waitFor(() => expect(patchBodies.length).toBe(1));
    expect(patchBodies[0]).toEqual({
      name: "SPARKLING WATER",
      kind: "STOCKED",
      is_pass_through: false,
      category: 1,
      supplier: 4,
      cost_price: "1.20",
      retail_price: "2.00",
      min_stock_level: "6.000",
      version: 3,
    });
    expect(await screen.findByTestId("product-card")).toHaveTextContent("BOTTLED WATER");
  });

  it("shows the server's suggested price beside retail without writing it (PRD §1.3)", async () => {
    const user = userEvent.setup();
    serveDetail(STOCKED);
    renderApp({ route: "/inventory/products/42?edit=1" });

    const form = await screen.findByTestId("edit-form");
    const cost = within(form).getByRole("textbox", { name: "Cost price" });
    const retail = within(form).getByRole("textbox", { name: "Retail price" });

    // The seeded cost asks on its own; the figure is the server's, not a margin the browser ran.
    await waitFor(() =>
      expect(within(form).getByTestId("retail-suggestion")).toHaveTextContent("Suggested: $3.00"),
    );
    expect(prefillRequests.at(-1)?.searchParams.get("cost")).toBe("1.20");
    // A label, never a write: the stored price is still what the field holds.
    expect(retail).toHaveValue("2.00");

    // Mid-word the cost is not a money string, so the server is not asked and the hint withdraws.
    await user.clear(cost);
    await user.type(cost, "abc");
    await waitFor(() =>
      expect(within(form).queryByTestId("retail-suggestion")).not.toBeInTheDocument(),
    );

    // A refusal in the retail slot takes it; the suggestion never displaces the error.
    await user.clear(cost);
    await user.type(cost, "1.20");
    await waitFor(() =>
      expect(within(form).getByTestId("retail-suggestion")).toBeInTheDocument(),
    );
    await user.clear(retail);
    await user.type(retail, "abc");
    await user.click(screen.getByTestId("save-product"));

    expect(within(form).getByText("Enter an amount like 12.50.")).toBeInTheDocument();
    expect(within(form).queryByTestId("retail-suggestion")).not.toBeInTheDocument();
  });

  it("shows no suggestion for a pass-through token (PRD §2.4)", async () => {
    const user = userEvent.setup();
    serveDetail(PASS_THROUGH);
    renderApp({ route: "/inventory/products/45?edit=1" });

    const form = await screen.findByTestId("edit-form");
    // It is a token at load: the slot states the rule, not a margin the token does not have.
    expect(
      within(form).getByText("A pass-through token sells at cost — the price mirrors it."),
    ).toBeInTheDocument();
    expect(within(form).queryByTestId("retail-suggestion")).not.toBeInTheDocument();

    // Off the flag its cost is a money string and the hint appears, so the absence was the flag.
    await user.click(within(form).getByLabelText("Pass-through token (sold at cost)"));
    await waitFor(() =>
      expect(within(form).getByTestId("retail-suggestion")).toHaveTextContent("Suggested: $3.00"),
    );

    // Back on, the suggestion withdraws again and the rule takes the slot.
    await user.click(within(form).getByLabelText("Pass-through token (sold at cost)"));
    expect(within(form).queryByTestId("retail-suggestion")).not.toBeInTheDocument();
    expect(
      within(form).getByText("A pass-through token sells at cost — the price mirrors it."),
    ).toBeInTheDocument();
  });

  it("answers a stale save with the 409 panel and Refresh re-reads the row", async () => {
    const user = userEvent.setup();
    const detail = serveDetail(STOCKED);
    server.use(
      http.patch(apiUrl("/products/42"), () =>
        apiRefusal(409, "version_conflict", "This product changed since you loaded it."),
      ),
    );
    renderApp({ route: "/inventory/products/42?edit=1" });

    const form = await screen.findByTestId("edit-form");
    const name = within(form).getByRole("textbox", { name: "Name" });
    await user.clear(name);
    await user.type(name, "NEW NAME");
    await user.click(screen.getByTestId("save-product"));

    expect(await screen.findByText("This product changed since you loaded it.")).toBeInTheDocument();
    const readsBefore = productReads;

    // The Refresh action re-reads the row at its current version and re-seeds the form.
    detail.row = product({ ...STOCKED, version: 4 });
    await user.click(screen.getByRole("button", { name: "Refresh" }));

    await waitFor(() => expect(productReads).toBe(readsBefore + 1));
    await waitFor(() =>
      expect(
        (within(screen.getByTestId("edit-form")).getByRole("textbox", { name: "Name" }) as HTMLInputElement)
          .value,
      ).toBe("BOTTLED WATER"),
    );
  });

  it("requires a reason to archive, sends it, and then offers Restore", async () => {
    const user = userEvent.setup();
    const detail = serveDetail(STOCKED);
    server.use(
      http.post(apiUrl("/products/42/archive"), async ({ request }) => {
        archiveBodies.push(await request.json());
        detail.row = product({ ...STOCKED, is_active: false, status: "ARCHIVED", version: 4 });
        return HttpResponse.json(detail.row);
      }),
    );
    renderApp({ route: "/inventory/products/42" });
    await screen.findByTestId("product-card");

    await user.click(screen.getByTestId("change-status"));
    const dialog = await screen.findByRole("dialog");
    // The reason is required: an empty one never reaches the server.
    await user.click(screen.getByTestId("archive-confirm"));
    expect(within(dialog).getByText("A reason is required to archive a product.")).toBeInTheDocument();
    expect(archiveBodies).toEqual([]);

    await user.type(within(dialog).getByRole("textbox", { name: "Reason" }), "damaged in transit");
    await user.click(screen.getByTestId("archive-confirm"));

    await waitFor(() => expect(archiveBodies).toEqual([{ reason: "damaged in transit" }]));
    await waitFor(() =>
      expect(screen.getByTestId("change-status")).toHaveTextContent("Restore"),
    );
    expect(screen.getByText("Archived")).toBeInTheDocument();
  });

  it("binds a server reason error to the reason input and keeps the dialog open", async () => {
    const user = userEvent.setup();
    serveDetail(STOCKED);
    server.use(
      http.post(apiUrl("/products/42/archive"), () =>
        apiRefusal(400, "validation_error", "Some values need fixing.", {
          reason: "A reason must be 500 characters or fewer.",
        }),
      ),
    );
    renderApp({ route: "/inventory/products/42" });
    await screen.findByTestId("product-card");

    await user.click(screen.getByTestId("change-status"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByRole("textbox", { name: "Reason" }), "x");
    await user.click(screen.getByTestId("archive-confirm"));

    expect(
      await within(dialog).findByText("A reason must be 500 characters or fewer."),
    ).toBeInTheDocument();
  });

  it("restores an archived product with a reason", async () => {
    const user = userEvent.setup();
    const detail = serveDetail(ARCHIVED);
    server.use(
      http.post(apiUrl("/products/46/restore"), async ({ request }) => {
        restoreBodies.push(await request.json());
        detail.row = product({ ...STOCKED, id: 46, sku: "bak-0046", name: "OLD STOCK", version: 10 });
        return HttpResponse.json(detail.row);
      }),
    );
    renderApp({ route: "/inventory/products/46" });
    await screen.findByTestId("product-card");

    expect(screen.getByTestId("change-status")).toHaveTextContent("Restore");
    await user.click(screen.getByTestId("change-status"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByRole("textbox", { name: "Reason" }), "back in season");
    await user.click(screen.getByTestId("restore-confirm"));

    await waitFor(() => expect(restoreBodies).toEqual([{ reason: "back in season" }]));
    await waitFor(() =>
      expect(screen.getByTestId("change-status")).toHaveTextContent("Archive"),
    );
  });

  it("gives a cashier a read-only page, even on the edit URL", async () => {
    serveDetail(STOCKED);
    const first = renderApp({
      route: "/inventory/products/42?edit=1",
      session: { status: "authenticated", user: cashier() },
    });
    await screen.findByTestId("product-card");

    expect(screen.queryByTestId("edit-form")).not.toBeInTheDocument();
    expect(screen.queryByTestId("edit-product")).not.toBeInTheDocument();
    expect(screen.queryByTestId("change-status")).not.toBeInTheDocument();
    // Reading is still allowed: every field the manager sees is there.
    expect(screen.getByTestId("field-name")).toHaveTextContent("BOTTLED WATER");
    first.unmount();
  });

  it("binds the server's 403 to the form instead of hiding the refusal", async () => {
    const user = userEvent.setup();
    serveDetail(STOCKED);
    server.use(
      http.patch(apiUrl("/products/42"), () => apiRefusal(403, "forbidden", "")),
    );
    renderApp({ route: "/inventory/products/42?edit=1" });

    const form = await screen.findByTestId("edit-form");
    const name = within(form).getByRole("textbox", { name: "Name" });
    await user.clear(name);
    await user.type(name, "NOPE");
    await user.click(screen.getByTestId("save-product"));

    expect(await screen.findByText("You are not allowed to do that.")).toBeInTheDocument();
    // The form kept what was typed; the refusal did not reset it.
    expect(
      (within(screen.getByTestId("edit-form")).getByRole("textbox", { name: "Name" }) as HTMLInputElement)
        .value,
    ).toBe("NOPE");
  });

  it("shows the empty state for a product that no longer exists", async () => {
    server.use(http.get(apiUrl("/products/999"), () => apiRefusal(404, "not_found", "")));
    renderApp({ route: "/inventory/products/999" });

    expect(await screen.findByTestId("product-missing")).toHaveTextContent(
      "That product no longer exists.",
    );
  });
});
