import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiUrl, apiRefusal, errorEnvelope, server } from "../test/msw";
import { page } from "../test/inventory";
import {
  BOTTLE,
  CARTON,
  OPENING_COMMIT,
  OPENING_PREVIEW,
  OPENING_PREVIEW_DIRTY,
  OPENING_PREVIEW_NEW,
  OPENING_RESULT,
} from "../test/stock";
import { renderApp } from "../test/render";

/**
 * `/opening-stock` — the manual batch and the CSV screen (PRD §5, spec §6, §8).
 *
 * The manual path posts the quantity at 3dp, the cost as typed and the note only when there is
 * one. The bulk path's assertion is the request: choosing a file posts multipart to
 * `?dry_run=1`, and Commit posts the *same* bytes to the same route under an `Idempotency-Key`.
 * The table under the file input is the server's own verdict — the client parses nothing — so
 * these tests range over an `error_count` the server decided, never over a CSV string.
 */

let posts: { url: string; upload: string | null; body: any; key: string | null }[] = [];

function csvFile(name = "opening-stock.csv"): File {
  return new File(["name,category,cost,qty,price,min_stock\n"], name, { type: "text/csv" });
}

beforeEach(() => {
  posts = [];
  server.use(
    http.get(apiUrl("/products"), () =>
      HttpResponse.json(page([CARTON, BOTTLE], { page_size: 10 })),
    ),
  );
  server.use(
    http.post(apiUrl("/products/:id/opening-stock"), async ({ request, params }) => {
      posts.push({
        url: `/products/${params.id}/opening-stock`,
        upload: null,
        body: await request.json(),
        key: request.headers.get("Idempotency-Key"),
      });
      return HttpResponse.json({ ...OPENING_RESULT }, { status: 201 });
    }),
  );
});

async function chooseBottle(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByTestId("stocked-hit-bvr-0042"));
  await screen.findByTestId("opening-stock-product");
}

/** Choosing a file is `fireEvent.change`: the input is hidden inside its label (the repo's pattern). */
function chooseFile(file: File) {
  fireEvent.change(screen.getByTestId("opening-import-file"), { target: { files: [file] } });
}

describe("the opening-stock screen's manual path", () => {
  it("posts the manual batch for an existing stocked product and reports the layer", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/opening-stock" });
    await chooseBottle(user);

    await user.type(screen.getByLabelText("Quantity"), "12");
    await user.type(screen.getByLabelText("Unit cost"), "1.20");
    await user.type(screen.getByLabelText("Note"), "migration batch");
    await user.click(screen.getByTestId("add-opening-stock"));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]?.url).toBe("/products/42/opening-stock");
    expect(posts[0]?.body).toEqual({
      qty: "12.000",
      unit_cost: "1.20",
      note: "MIGRATION BATCH",
    });
    expect(posts[0]?.key).toBeTruthy();

    const result = await screen.findByTestId("opening-stock-result");
    expect(result).toHaveTextContent("Opening stock added");
    expect(result).toHaveTextContent("12 of BOTTLED WATER");
    expect(result).toHaveTextContent("layer #77");
    expect(result).toHaveTextContent("on hand now 36");
    // The form is ready for the next batch and the product choice stays put.
    expect(screen.getByLabelText("Quantity")).toHaveValue("");
    expect(screen.getByTestId("opening-stock-product")).toHaveTextContent("bvr-0042 BOTTLED WATER");
  });

  it("binds a refusal to its field and keeps every typed value", async () => {
    const user = userEvent.setup();
    server.use(
      http.post(apiUrl("/products/:id/opening-stock"), () =>
        apiRefusal(422, "validation_error", "The request is invalid.", {
          qty: "Enter a quantity greater than zero.",
        }),
      ),
    );
    renderApp({ route: "/opening-stock" });
    await chooseBottle(user);

    await user.type(screen.getByLabelText("Quantity"), "0");
    await user.type(screen.getByLabelText("Unit cost"), "1.20");
    await user.click(screen.getByTestId("add-opening-stock"));

    await waitFor(() =>
      expect(screen.getByText("Enter a quantity greater than zero.")).toBeInTheDocument(),
    );
    expect(screen.getByLabelText("Quantity")).toHaveValue("0");
    expect(screen.getByLabelText("Unit cost")).toHaveValue("1.20");
    expect(screen.getByTestId("opening-stock-product")).toHaveTextContent("BOTTLED WATER");
  });

  it("shows a state refusal inline — an archived or non-stock product is not addable", async () => {
    const user = userEvent.setup();
    server.use(
      http.post(apiUrl("/products/:id/opening-stock"), () =>
        HttpResponse.json(
          errorEnvelope(
            "product_not_stocked",
            "gen-0044 DELIVERY SERVICE is not a stocked product; opening stock applies to stocked goods only.",
          ),
          { status: 422 },
        ),
      ),
    );
    renderApp({ route: "/opening-stock" });
    await chooseBottle(user);

    await user.type(screen.getByLabelText("Quantity"), "1");
    await user.type(screen.getByLabelText("Unit cost"), "1.00");
    await user.click(screen.getByTestId("add-opening-stock"));

    expect(await screen.findByText(/not a stocked product/)).toBeInTheDocument();
  });
});

describe("the opening-stock screen's CSV import", () => {
  it("previews the chosen file with the server's verdicts and enables Commit", async () => {
    server.use(
      http.post(apiUrl("/opening-stock/import"), async ({ request }) => {
        // `request.formData()` trips over jsdom's `File` not being undici's; the multipart head
        // is enough to prove which file the browser attached.
        const body = await request.text();
        posts.push({
          url: request.url,
          upload: body,
          body: null,
          key: request.headers.get("Idempotency-Key"),
        });
        return HttpResponse.json(OPENING_PREVIEW);
      }),
    );
    renderApp({ route: "/opening-stock" });

    chooseFile(csvFile("our-stock.csv"));

    const preview = await screen.findByTestId("opening-import-preview");
    expect(posts).toHaveLength(1);
    expect(posts[0]?.url).toContain("dry_run=1");
    // The multipart body proves the file input's chosen bytes were attached as `file`; the
    // screen names the chosen file, and the server (not this test) reads the CSV itself.
    expect(posts[0]?.upload).toContain('name="file"');
    expect(posts[0]?.key).toBeNull();

    expect(within(preview).getByTestId("opening-import-preview-row-1")).toHaveTextContent(
      "Green Tea",
    );
    expect(within(preview).getByTestId("opening-import-preview-row-1")).toHaveTextContent(
      "BEVERAGES",
    );
    expect(within(preview).getByTestId("opening-import-preview-row-1")).toHaveTextContent("10");
    expect(within(preview).getByTestId("opening-import-preview-row-1")).toHaveTextContent("1.20");
    expect(within(preview).getByTestId("opening-import-preview-row-1")).toHaveTextContent("Ready");
    expect(screen.getByTestId("opening-import-preview-summary")).toHaveTextContent("2 ready");
    expect(screen.getByTestId("opening-import-commit")).toBeEnabled();
    expect(screen.getByText("our-stock.csv")).toBeInTheDocument();
    // Nothing is created, so the preview states no new categories (PRD §5).
    expect(
      screen.queryByTestId("opening-import-preview-new-categories"),
    ).not.toBeInTheDocument();
  });

  it("lists the categories the file adds, warning on a near neighbour without blocking Commit", async () => {
    server.use(
      http.post(apiUrl("/opening-stock/import"), () => HttpResponse.json(OPENING_PREVIEW_NEW)),
    );
    renderApp({ route: "/opening-stock" });

    chooseFile(csvFile("our-stock.csv"));

    const block = await screen.findByTestId("opening-import-preview-new-categories");
    expect(block).toHaveTextContent("New categories");
    expect(
      within(block).getByTestId("opening-import-preview-new-category-BEVERAGES"),
    ).toHaveTextContent("BEVERAGES · similar to BEVERAGE");
    expect(
      within(block).getByTestId("opening-import-preview-new-category-SNACKS"),
    ).toHaveTextContent("SNACKS");
    expect(
      within(block).getByTestId("opening-import-preview-new-category-SNACKS"),
    ).not.toHaveTextContent("similar to");

    // Each row says what it adds; the similarity is a warning, so the verdict still reads Ready.
    expect(screen.getByTestId("opening-import-preview-row-1")).toHaveTextContent(
      "Ready — adds category BEVERAGES, similar to BEVERAGE",
    );
    expect(screen.getByTestId("opening-import-preview-row-2")).toHaveTextContent(
      "Ready — adds category SNACKS",
    );
    expect(screen.getByTestId("opening-import-preview-summary")).toHaveTextContent(
      "2 ready · 0 to fix",
    );
    // A warning never disables Commit: only a refusal does (PRD §5).
    expect(screen.getByTestId("opening-import-commit")).toBeEnabled();
  });

  it("names the bad row and its field and keeps Commit disabled", async () => {
    server.use(
      http.post(apiUrl("/opening-stock/import"), () => HttpResponse.json(OPENING_PREVIEW_DIRTY)),
    );
    renderApp({ route: "/opening-stock" });

    chooseFile(csvFile());

    const bad = await screen.findByTestId("opening-import-preview-row-2");
    expect(bad).toHaveTextContent("Mystery Item");
    expect(bad).toHaveTextContent("abc");
    expect(bad).toHaveTextContent("cost: Enter a number.");
    expect(screen.getByTestId("opening-import-preview-row-1")).toHaveTextContent("Ready");
    expect(screen.getByTestId("opening-import-preview-summary")).toHaveTextContent(
      "1 ready · 1 to fix",
    );
    expect(screen.getByTestId("opening-import-commit")).toBeDisabled();
  });

  it("commits the previewed file under an idempotency key and reports the batch", async () => {
    server.use(
      http.post(apiUrl("/opening-stock/import"), async ({ request }) => {
        const dryRun = new URL(request.url).searchParams.get("dry_run") === "1";
        const body = await request.text();
        posts.push({
          url: request.url,
          upload: body,
          body: null,
          key: request.headers.get("Idempotency-Key"),
        });
        return HttpResponse.json(dryRun ? OPENING_PREVIEW : OPENING_COMMIT);
      }),
    );
    renderApp({ route: "/opening-stock" });
    chooseFile(csvFile("stock.csv"));
    await screen.findByTestId("opening-import-preview");

    await userEvent.setup().click(screen.getByTestId("opening-import-commit"));

    const result = await screen.findByTestId("opening-import-result");
    expect(posts).toHaveLength(2);
    expect(posts[1]?.url).not.toContain("dry_run=1");
    expect(posts[1]?.upload).toContain('name="file"');
    expect(posts[1]?.key).toBeTruthy();
    expect(result).toHaveTextContent("Imported 2 products");
    await waitFor(() => expect(result).toHaveTextContent("$15.00"));
    // The preview stays on screen: the screen still shows what it wrote.
    expect(screen.getByTestId("opening-import-preview-summary")).toHaveTextContent("2 ready");
  });

  it("keeps the preview when the commit is refused, naming the row and field", async () => {
    server.use(
      http.post(apiUrl("/opening-stock/import"), async ({ request }) => {
        const dryRun = new URL(request.url).searchParams.get("dry_run") === "1";
        if (dryRun) {
          return HttpResponse.json(OPENING_PREVIEW);
        }
        // The world moved between preview and commit: a colleague created one of the names.
        return HttpResponse.json(
          errorEnvelope(
            "opening_stock_invalid",
            "1 of 2 rows cannot be imported; nothing was written.",
            {
              rows: [
                OPENING_PREVIEW.rows[0]!,
                {
                  ...OPENING_PREVIEW.rows[1]!,
                  errors: [
                    {
                      field: "name",
                      message:
                        "Crisps already exists in category BEVERAGES; the import is create-only.",
                    },
                  ],
                },
              ],
              ok_count: 1,
              error_count: 1,
            } as unknown as Record<string, string>,
          ),
          { status: 422 },
        );
      }),
    );
    renderApp({ route: "/opening-stock" });
    chooseFile(csvFile());
    await screen.findByTestId("opening-import-preview");

    await userEvent.setup().click(screen.getByTestId("opening-import-commit"));

    expect(await screen.findByTestId("opening-import-refused")).toHaveTextContent(
      "1 of 2 rows cannot be imported",
    );
    expect(screen.getByTestId("opening-import-preview-row-2")).toHaveTextContent(
      "name: Crisps already exists",
    );
    expect(screen.getByTestId("opening-import-commit")).toBeDisabled();
  });

  it("shows the server's own sentence when the file's header is wrong", async () => {
    server.use(
      http.post(apiUrl("/opening-stock/import"), () =>
        apiRefusal(400, "validation_error", "The request is invalid.", {
          file:
            "the file must have exactly the columns name,category,cost,qty,price,min_stock; " +
            "found name,category,cost",
        }),
      ),
    );
    renderApp({ route: "/opening-stock" });

    chooseFile(csvFile("wrong-header.csv"));

    const alert = await screen.findByTestId("opening-import-file-error");
    expect(alert).toHaveTextContent("must have exactly the columns");
    expect(screen.queryByTestId("opening-import-preview")).not.toBeInTheDocument();
    expect(screen.getByTestId("opening-import-commit")).toBeDisabled();
  });

  it("downloads the server's template from a plain link and states the columns beside it", async () => {
    renderApp({ route: "/opening-stock" });

    const link = await screen.findByTestId("opening-import-template");
    expect(link.tagName).toBe("A");
    expect(link).toHaveAttribute("href", "/api/opening-stock/template");
    expect(link).toHaveAttribute("download");
    expect(link).toHaveTextContent("Download CSV template");

    // The columns and one example line are text beside the link — never a row in the template.
    const help = screen.getByTestId("opening-import-template-help");
    expect(help).toHaveTextContent("name, category, cost, qty, price, min_stock");
    expect(help).toHaveTextContent("Green Tea,BEVERAGES,1.20,10,2.00,3");
  });

  it("shows the empty state until a file is chosen and nothing is committed", async () => {
    renderApp({ route: "/opening-stock" });

    expect(screen.queryByTestId("opening-import-preview")).not.toBeInTheDocument();
    expect(screen.getByTestId("opening-import-commit")).toBeDisabled();
    expect(screen.getByText("No file chosen")).toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });
});
