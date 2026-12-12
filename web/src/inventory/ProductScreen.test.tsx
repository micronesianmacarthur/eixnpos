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

beforeEach(() => {
  movementRequests = [];
  patchBodies = [];
  archiveBodies = [];
  restoreBodies = [];
  productReads = 0;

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

    const newest = await screen.findByTestId("movement-901");
    expect(within(newest).getByText("Mary Manager")).toBeInTheDocument();
    expect(within(newest).getByText("Receive")).toBeInTheDocument();
    expect(within(newest).getByTestId("movement-delta-901")).toHaveTextContent("+10");
    const sale = screen.getByTestId("movement-900");
    expect(within(sale).getByText("Carl Cashier")).toBeInTheDocument();
    expect(within(sale).getByTestId("movement-delta-900")).toHaveTextContent("-2");
    expect(screen.getByTestId("movements-position")).toHaveTextContent("Rows 1–10 of 12");
    expect(screen.getByTestId("movements-position")).toHaveTextContent("Page 1 of 2");
  });

  it("pages the ledger through the server's own page parameter", async () => {
    const user = userEvent.setup();
    serveDetail(STOCKED, {
      movements: (url) =>
        url.searchParams.get("page") === "2"
          ? page([movement({ id: 898, note: "PAGE TWO" })], {
              count: 12,
              page: 2,
              pages: 2,
            })
          : MOVEMENT_PAGE,
    });
    renderApp({ route: "/inventory/products/42" });
    await screen.findByTestId("movement-901");

    await user.click(screen.getByTestId("movements-next"));
    await waitFor(() => expect(movementRequests.at(-1)?.searchParams.get("page")).toBe("2"));
    expect(await screen.findByTestId("movement-898")).toHaveTextContent("PAGE TWO");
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
