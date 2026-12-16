import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiUrl, server } from "../test/msw";
import {
  ARCHIVED,
  CATEGORIES,
  CATEGORY_PAGE,
  LOW,
  MOVEMENT_PAGE,
  OUT,
  PRODUCT_PAGE,
  STOCKED,
  SUPPLIER_PAGE,
  VALUATION,
  page,
  product,
} from "../test/inventory";
import { cashier, manager, renderApp } from "../test/render";
import { buildTheme } from "../theme";
import type { Page, Product } from "./api";

/**
 * `/inventory` — the catalogue, its filters, its pager and its role gate (PRD §1, §1.7; spec §7).
 *
 * Every assertion is made from the payload: the rows print the server's order and strings, the
 * footer prints the server's count, and each filter is asserted by the query it produces — the
 * only thing that decides what the server answers. The dashboard's low-stock link is tested as the
 * same request, not as a second list.
 */

let productRequests: URL[] = [];
let createdProducts: unknown[] = [];
let createdCategories: unknown[] = [];
let renamedCategories: { id: string; body: unknown }[] = [];
let archivedCategories: string[] = [];
let prefillRequests: URL[] = [];

function serveProducts(resolve: (url: URL) => Page<Product> = () => PRODUCT_PAGE): void {
  server.use(
    http.get(apiUrl("/products"), ({ request }) => {
      const url = new URL(request.url);
      productRequests.push(url);
      return HttpResponse.json(resolve(url));
    }),
  );
}

function lastRequest(): URL {
  const last = productRequests.at(-1);
  if (!last) {
    throw new Error("the screen made no products request");
  }
  return last;
}

/** The detail reads a create's success navigates into; the list test only asserts it landed. */
function serveDetail(row: Product): void {
  server.use(http.get(apiUrl(`/products/${row.id}`), () => HttpResponse.json(row)));
  server.use(
    http.get(apiUrl(`/products/${row.id}/movements`), () => HttpResponse.json(MOVEMENT_PAGE)),
  );
  server.use(http.get(apiUrl("/inventory/valuation"), () => HttpResponse.json(VALUATION)));
}

async function showsText(testId: string, text: string): Promise<void> {
  await waitFor(() => expect(screen.getByTestId(testId)).toHaveTextContent(text));
}

beforeEach(() => {
  productRequests = [];
  createdProducts = [];
  createdCategories = [];
  renamedCategories = [];
  archivedCategories = [];
  prefillRequests = [];

  // The product form's Suggested: $x hint reads this (PRD §1.3); the figure is the server's.
  server.use(
    http.get(apiUrl("/products/retail-prefill"), ({ request }) => {
      const url = new URL(request.url);
      prefillRequests.push(url);
      return HttpResponse.json({ cost: url.searchParams.get("cost"), retail_price: "3.00" });
    }),
  );

  server.use(
    http.get(apiUrl("/categories"), ({ request }) => {
      const status = new URL(request.url).searchParams.get("status");
      return HttpResponse.json(
        status === "active"
          ? page(
              CATEGORIES.filter((category) => !category.is_archived),
              { page_size: 100 },
            )
          : CATEGORY_PAGE,
      );
    }),
  );
  server.use(http.post(apiUrl("/categories"), async ({ request }) => {
    createdCategories.push(await request.json());
    return HttpResponse.json({ id: 8, name: "FROZEN", is_archived: false }, { status: 201 });
  }));
  server.use(
    http.patch(apiUrl("/categories/:id"), async ({ request, params }) => {
      renamedCategories.push({ id: String(params.id), body: await request.json() });
      return HttpResponse.json({ id: 1, name: "DRINKS", is_archived: false });
    }),
  );
  server.use(
    http.post(apiUrl("/categories/:id/archive"), ({ params }) => {
      archivedCategories.push(String(params.id));
      return HttpResponse.json({ id: 1, name: "BEVERAGES", is_archived: true });
    }),
  );
  server.use(http.get(apiUrl("/suppliers"), () => HttpResponse.json(SUPPLIER_PAGE)));
  server.use(http.get(apiUrl("/suppliers/:id"), () =>
    HttpResponse.json({ id: 4, name: "ACME SUPPLY", is_active: true, status: "ACTIVE" }),
  ));
});

describe("the catalogue list", () => {
  it("states each row's stock level in the status column and leaves the on-hand figure bare", async () => {
    serveProducts();
    renderApp({ route: "/inventory" });

    const catalogue = await screen.findByTestId("catalogue");
    expect(within(catalogue).getByText("bvr-0042")).toBeInTheDocument();

    const stocked = screen.getByTestId("product-bvr-0042");
    expect(within(stocked).getByText("BOTTLED WATER")).toBeInTheDocument();
    expect(within(stocked).getByText("BEVERAGES")).toBeInTheDocument();
    expect(within(stocked).getByText("Stocked")).toBeInTheDocument();
    // The Stock column is the number alone: the level is stated once, in the Status column.
    expect(within(stocked).getByTestId("on-hand-bvr-0042")).toHaveTextContent("24");
    await showsText("product-bvr-0042", "$2.00");

    // Unit cost is a management figure: the catalogue never renders it, and the column is gone
    // from the header too (PRD §1.7).
    expect(within(stocked).queryByText("$1.20")).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Cost" })).not.toBeInTheDocument();

    // The Status column is the server's own level, in the colour that level owns — never colour
    // alone, and never the lifecycle chip anymore.
    const ok = within(stocked).getByTestId("stock-status-bvr-0042");
    expect(ok).toHaveTextContent("OK");
    expect(ok).toHaveClass("MuiChip-colorSuccess");
    expect(within(stocked).queryByText("Active")).not.toBeInTheDocument();

    const low = screen.getByTestId("product-sna-0043");
    const lowLevel = within(low).getByTestId("stock-status-sna-0043");
    expect(lowLevel).toHaveTextContent("LOW");
    expect(lowLevel).toHaveClass("MuiChip-colorWarning");

    const out = screen.getByTestId("product-oil-0049");
    const outLevel = within(out).getByTestId("stock-status-oil-0049");
    expect(outLevel).toHaveTextContent("OUT");
    expect(outLevel).toHaveClass("MuiChip-colorError");

    // A non-stock product has no on-hand figure, no minimum and no level; the pass-through flag
    // is visible in the Kind column.
    const service = screen.getByTestId("product-gen-0044");
    expect(within(service).queryByTestId("on-hand-gen-0044")).not.toBeInTheDocument();
    expect(within(service).getByText("Non-stock")).toBeInTheDocument();
    const noLevel = within(service).getByTestId("stock-status-gen-0044");
    expect(noLevel).toHaveTextContent("—");
    expect(noLevel).not.toHaveClass("MuiChip-root");

    const token = screen.getByTestId("product-tok-0045");
    expect(within(token).getByTestId("pass-through-tok-0045")).toHaveTextContent("PASS-THROUGH");
    expect(within(token).queryByTestId("on-hand-tok-0045")).not.toBeInTheDocument();
  });

  it("mutes an archived row and chips it beside the name, never in the status column", async () => {
    serveProducts(() => page([ARCHIVED], { count: 1 }));
    renderApp({ route: "/inventory?status=archived" });
    await screen.findByTestId("catalogue");

    const row = screen.getByTestId("product-bak-0046");
    // Lifecycle is the small chip directly after the name ...
    expect(within(row).getByTestId("archived-bak-0046")).toHaveTextContent("Archived");
    // ... and the Status column still says the product has no level.
    const level = within(row).getByTestId("stock-status-bak-0046");
    expect(level).toHaveTextContent("—");
    expect(level).not.toHaveClass("MuiChip-root");

    // The whole row's text is muted, so the state is not carried by a colour alone (PRD §1.7).
    const theme = buildTheme("light");
    const colour = getComputedStyle(row.querySelector("td") as HTMLElement).color;
    expect(colour).toBe(theme.palette.text.disabled);
    expect(colour).not.toBe(theme.palette.text.primary);
  });

  it("treats the dashboard's /inventory?low_stock=1 link as the same query, not a second list", async () => {
    serveProducts(() => page([LOW, OUT], { count: 2 }));
    renderApp({ route: "/inventory?low_stock=1" });

    await screen.findByTestId("catalogue");
    // The alias reaches the server as the alias, which answers low plus out; no `stock=` is invented.
    await waitFor(() => expect(lastRequest().searchParams.get("low_stock")).toBe("true"));
    expect(lastRequest().searchParams.get("stock")).toBeNull();
    // The one read is the catalogue route; there is no `/api/products/low-stock` call.
    expect(lastRequest().pathname).toBe("/api/products");
    expect(screen.getByTestId("product-sna-0043")).toBeInTheDocument();
    expect(screen.getByTestId("product-oil-0049")).toBeInTheDocument();
    // The select names the filter instead of dropping it.
    expect(screen.getByLabelText("Stock level")).toHaveTextContent("Low or out");
  });

  it("writes the chosen stock level into the URL and the request", async () => {
    const user = userEvent.setup();
    serveProducts();
    renderApp({ route: "/inventory", withProbe: true });
    await screen.findByTestId("catalogue");

    await user.click(screen.getByLabelText("Stock level"));
    await user.click(await screen.findByRole("option", { name: "Out" }));

    await waitFor(() => expect(lastRequest().searchParams.get("stock")).toBe("out"));
    expect(lastRequest().searchParams.get("low_stock")).toBeNull();
    // The screen's own URL says the same thing, so a reload keeps the filter.
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("stock=out"));
  });

  it("debounces the search and sends each filter by the server's own name", async () => {
    const user = userEvent.setup();
    serveProducts();
    renderApp({ route: "/inventory" });
    await screen.findByTestId("catalogue");

    await user.type(screen.getByLabelText("Search"), "water");
    // The input uppercases as typed (frontend.md §7), so the term the server sees is upper case.
    await waitFor(() => expect(lastRequest().searchParams.get("search")).toBe("WATER"));

    await user.click(screen.getByLabelText("Category"));
    await user.click(await screen.findByRole("option", { name: "BEVERAGES" }));
    await waitFor(() => expect(lastRequest().searchParams.get("category")).toBe("1"));

    await user.click(screen.getByLabelText("Supplier"));
    await user.click(await screen.findByRole("option", { name: "ACME SUPPLY" }));
    await waitFor(() => expect(lastRequest().searchParams.get("supplier")).toBe("4"));

    await user.click(screen.getByLabelText("Kind"));
    await user.click(await screen.findByRole("option", { name: "Stocked" }));
    await waitFor(() => expect(lastRequest().searchParams.get("kind")).toBe("STOCKED"));

    await user.click(screen.getByLabelText("Status"));
    await user.click(await screen.findByRole("option", { name: "Archived" }));
    await waitFor(() => expect(lastRequest().searchParams.get("status")).toBe("archived"));

    await user.click(screen.getByLabelText("Stock level"));
    await user.click(await screen.findByRole("option", { name: "Low" }));
    await waitFor(() => expect(lastRequest().searchParams.get("stock")).toBe("low"));
    expect(lastRequest().searchParams.get("low_stock")).toBeNull();
    // Every one of those changes returned to page 1.
    expect(lastRequest().searchParams.get("page")).toBeNull();
  });

  it("pages from the server's count and returns to page 1 on a filter change", async () => {
    const user = userEvent.setup();
    serveProducts((url) =>
      url.searchParams.get("page") === "2"
        ? page([ARCHIVED], { count: 26, page: 2, pages: 2 })
        : page([STOCKED], { count: 26, pages: 2 }),
    );
    renderApp({ route: "/inventory?page=2" });
    await screen.findByTestId("catalogue");

    expect(screen.getByTestId("page-position")).toHaveTextContent("Row 26 of 26");
    expect(screen.getByTestId("page-position")).toHaveTextContent("Page 2 of 2");
    expect(screen.getByTestId("product-bak-0046")).toBeInTheDocument();

    await user.click(screen.getByLabelText("Status"));
    await user.click(await screen.findByRole("option", { name: "All" }));
    await waitFor(() => expect(lastRequest().searchParams.get("status")).toBe("all"));
    expect(lastRequest().searchParams.get("page")).toBeNull();
  });

  it("says which empty state applies, including the low-stock one", async () => {
    serveProducts(() => page([], { count: 0 }));
    const first = renderApp({ route: "/inventory?low_stock=1" });
    expect(await screen.findByTestId("catalogue-empty")).toHaveTextContent(
      "No low-stock products.",
    );
    first.unmount();

    renderApp({ route: "/inventory?kind=NON_STOCK" });
    expect(await screen.findByTestId("catalogue-empty")).toHaveTextContent(
      "No products match these filters.",
    );
  });

  it("offers a cashier no write affordance at all", async () => {
    serveProducts();
    renderApp({ route: "/inventory", session: { status: "authenticated", user: cashier() } });
    await screen.findByTestId("catalogue");

    expect(screen.queryByTestId("new-product")).not.toBeInTheDocument();
    expect(screen.queryByTestId("open-categories")).not.toBeInTheDocument();
    expect(screen.queryByTestId("open-receive")).not.toBeInTheDocument();
    expect(screen.queryByTestId("open-opening-stock")).not.toBeInTheDocument();
    // Counting is the cashier's job, so the count sheet's way in stays.
    expect(screen.getByTestId("open-adjustments")).toHaveAttribute(
      "href",
      "/inventory/adjustments",
    );
    // So is executing a repack — only its mapping write is a manager's (inventory spec §8).
    expect(screen.getByTestId("open-repack")).toHaveAttribute("href", "/repack");
    expect(screen.queryByRole("columnheader", { name: "Actions" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("edit-bvr-0042")).not.toBeInTheDocument();
    // Reading is still the cashier's job.
    expect(screen.getByTestId("product-bvr-0042")).toBeInTheDocument();
  });

  it("leads a manager from the catalogue to the stock flows (frontend §2)", async () => {
    serveProducts();
    const { unmount } = renderApp({ route: "/inventory" });
    await screen.findByTestId("catalogue");

    // The routes are top-level, so the area's own buttons are the way in.
    expect(screen.getByTestId("open-receive")).toHaveAttribute("href", "/inventory/receive");
    expect(screen.getByTestId("open-repack")).toHaveAttribute("href", "/repack");
    expect(screen.getByTestId("open-opening-stock")).toHaveAttribute("href", "/opening-stock");
    expect(screen.getByTestId("open-adjustments")).toHaveAttribute(
      "href",
      "/inventory/adjustments",
    );
    unmount();
  });

  it("creates a product from the same fields, then opens it", async () => {
    const user = userEvent.setup();
    const created = product({ id: 47, sku: "fro-0047", name: "FROZEN PEAS", version: 1 });
    serveProducts();
    serveDetail(created);
    server.use(
      http.post(apiUrl("/products"), async ({ request }) => {
        createdProducts.push(await request.json());
        return HttpResponse.json(created, { status: 201 });
      }),
    );
    renderApp({ route: "/inventory", session: { status: "authenticated", user: manager() }, withProbe: true });
    await screen.findByTestId("catalogue");

    await user.click(screen.getByTestId("new-product"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByRole("textbox", { name: "Name" }), "frozen peas");
    await user.type(within(dialog).getByRole("textbox", { name: "Cost price" }), "3.2");
    await user.type(within(dialog).getByRole("textbox", { name: "Retail price" }), "4.5");
    await user.type(within(dialog).getByRole("textbox", { name: "Minimum stock" }), "6");
    await user.click(screen.getByTestId("new-product-save"));

    await waitFor(() => expect(createdProducts.length).toBe(1));
    expect(createdProducts[0]).toEqual({
      name: "FROZEN PEAS",
      kind: "STOCKED",
      is_pass_through: false,
      category: null,
      supplier: null,
      cost_price: "3.20",
      retail_price: "4.50",
      min_stock_level: "6.000",
    });
    // The create opened the row it made.
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/inventory/products/47"),
    );
  });

  it("accepts an omitted leading zero in the new-product form's prices (frontend §5)", async () => {
    const user = userEvent.setup();
    const created = product({ id: 48, sku: "can-0048", name: "CANDY BAR", version: 1 });
    serveProducts();
    serveDetail(created);
    server.use(
      http.post(apiUrl("/products"), async ({ request }) => {
        createdProducts.push(await request.json());
        return HttpResponse.json(created, { status: 201 });
      }),
    );
    renderApp({ route: "/inventory", session: { status: "authenticated", user: manager() }, withProbe: true });
    await screen.findByTestId("catalogue");

    await user.click(screen.getByTestId("new-product"));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByRole("textbox", { name: "Name" }), "candy bar");
    // `.10` and `.1` are the amounts `0.10` (base.md "Money conventions"); no field demands a zero.
    await user.type(within(dialog).getByRole("textbox", { name: "Cost price" }), ".10");
    await user.type(within(dialog).getByRole("textbox", { name: "Retail price" }), ".1");

    expect(within(dialog).queryByText("Enter an amount like 12.50.")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("new-product-save"));

    await waitFor(() => expect(createdProducts.length).toBe(1));
    expect(createdProducts[0]).toMatchObject({ cost_price: "0.10", retail_price: "0.10" });
    // The post was accepted, so the dialog gave way to the product it created.
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/inventory/products/48"),
    );
  });

  it("has no tax-category control in the create form either (PRD §1.2)", async () => {
    const user = userEvent.setup();
    serveProducts();
    renderApp({ route: "/inventory" });
    await screen.findByTestId("catalogue");
    await user.click(screen.getByTestId("new-product"));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByLabelText(/tax/i)).not.toBeInTheDocument();
    expect(within(dialog).queryByText(/tax category/i)).not.toBeInTheDocument();
  });

  it("shows the server's suggested price beside retail and never fills the field (PRD §1.3)", async () => {
    const user = userEvent.setup();
    serveProducts();
    renderApp({ route: "/inventory" });
    await screen.findByTestId("catalogue");

    await user.click(screen.getByTestId("new-product"));
    const dialog = await screen.findByRole("dialog");
    const cost = within(dialog).getByRole("textbox", { name: "Cost price" });
    const retail = within(dialog).getByRole("textbox", { name: "Retail price" });

    await user.type(cost, "3.20");
    // The figure is the server's answer for the typed cost, not a margin the browser ran.
    await waitFor(() =>
      expect(within(dialog).getByTestId("retail-suggestion")).toHaveTextContent("Suggested: $3.00"),
    );
    expect(prefillRequests.at(-1)?.searchParams.get("cost")).toBe("3.20");
    // A label, never a write: the retail field still holds exactly what the operator typed.
    expect(retail).toHaveValue("");

    // Mid-word the cost is not a money string, so the server is not asked and the hint withdraws.
    await user.clear(cost);
    await user.type(cost, "abc");
    await waitFor(() =>
      expect(within(dialog).queryByTestId("retail-suggestion")).not.toBeInTheDocument(),
    );

    // A refusal in the retail slot takes it; the suggestion never displaces the error.
    await user.clear(cost);
    await user.type(cost, "3.20");
    await waitFor(() =>
      expect(within(dialog).getByTestId("retail-suggestion")).toBeInTheDocument(),
    );
    await user.type(retail, "abc");
    await user.click(screen.getByTestId("new-product-save"));

    expect(within(dialog).getByText("Enter an amount like 12.50.")).toBeInTheDocument();
    expect(within(dialog).queryByTestId("retail-suggestion")).not.toBeInTheDocument();
  });

  it("shows no suggestion for a pass-through token, whose price is its cost (PRD §2.4)", async () => {
    const user = userEvent.setup();
    serveProducts();
    renderApp({ route: "/inventory" });
    await screen.findByTestId("catalogue");

    await user.click(screen.getByTestId("new-product"));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByLabelText("Kind"));
    await user.click(await screen.findByRole("option", { name: "Non-stock" }));

    // Off a token the hint is there, so its absence below is the flag's doing, not an empty cost.
    await user.type(within(dialog).getByRole("textbox", { name: "Cost price" }), "3.20");
    await waitFor(() =>
      expect(within(dialog).getByTestId("retail-suggestion")).toBeInTheDocument(),
    );

    await user.click(within(dialog).getByLabelText("Pass-through token (sold at cost)"));

    // The slot states the rule instead of a margin the token does not have.
    expect(
      within(dialog).getByText("A pass-through token sells at cost — the price mirrors it."),
    ).toBeInTheDocument();
    expect(within(dialog).queryByTestId("retail-suggestion")).not.toBeInTheDocument();
  });
});

describe("the category panel", () => {
  it("creates, renames and archives from the catalogue, and says a rename keeps every SKU", async () => {
    const user = userEvent.setup();
    serveProducts();
    renderApp({ route: "/inventory" });
    await screen.findByTestId("catalogue");

    await user.click(screen.getByTestId("open-categories"));
    const panel = await screen.findByTestId("categories-dialog");
    await within(panel).findByText("BEVERAGES");

    await user.type(within(panel).getByRole("textbox", { name: "New category" }), "frozen");
    await user.click(within(panel).getByTestId("category-create"));
    await waitFor(() => expect(createdCategories).toEqual([{ name: "FROZEN" }]));

    await user.click(within(panel).getByTestId("category-rename-1"));
    const rename = await screen.findByTestId("category-rename-dialog");
    // The confirm text is the PRD's promise in words, not a tooltip.
    expect(within(rename).getByText(/never rewrites a SKU/i)).toBeInTheDocument();
    const nameInput = within(rename).getByRole("textbox", { name: "Category name" });
    await user.clear(nameInput);
    await user.type(nameInput, "drinks");
    await user.click(within(rename).getByTestId("category-rename-confirm"));
    await waitFor(() =>
      expect(renamedCategories).toEqual([{ id: "1", body: { name: "DRINKS" } }]),
    );

    await user.click(within(panel).getByTestId("category-archive-1"));
    const confirm = await screen.findByRole("dialog", { name: /Archive BEVERAGES/ });
    await user.click(within(confirm).getByRole("button", { name: "Archive" }));
    await waitFor(() => expect(archivedCategories).toEqual(["1"]));
  });
});
