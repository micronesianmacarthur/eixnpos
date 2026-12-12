import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiUrl, apiRefusal, errorEnvelope, server } from "../test/msw";
import { page } from "../test/inventory";
import { BOTTLE, CARTON, OPENING_RESULT } from "../test/stock";
import { renderApp } from "../test/render";

/**
 * `/opening-stock` — the manual migration path (PRD §5, spec §6).
 *
 * One batch on an existing active stocked product, and the bulk path named as an ops command
 * rather than rendered as an upload widget (the card's v1 rule). The request's body is the
 * assertion: the quantity at 3dp, the cost as typed, and the note only when there is one.
 */

let posts: { id: string; body: any; key: string | null }[] = [];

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
        id: String(params.id),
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

describe("the opening-stock screen", () => {
  it("posts the manual batch for an existing stocked product and reports the layer", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/opening-stock" });
    await chooseBottle(user);

    await user.type(screen.getByLabelText("Quantity"), "12");
    await user.type(screen.getByLabelText("Unit cost"), "1.20");
    await user.type(screen.getByLabelText("Note"), "migration batch");
    await user.click(screen.getByTestId("add-opening-stock"));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]?.id).toBe("42");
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

  it("names the CSV import as an ops command and renders no upload widget", async () => {
    renderApp({ route: "/opening-stock" });

    const footnote = await screen.findByTestId("opening-stock-footnote");
    expect(footnote).toHaveTextContent("import_opening_stock --csv");
    expect(footnote).toHaveTextContent("name,category,cost,qty,price,min_stock");
    expect(footnote).toHaveTextContent("no upload widget in v1");

    // v1 has no file input and no upload control anywhere on the screen.
    expect(document.querySelector('input[type="file"]')).toBeNull();
    expect(screen.queryByRole("button", { name: /upload/i })).not.toBeInTheDocument();
    expect(within(screen.getByTestId("opening-stock-form")).queryByText(/upload/i)).not.toBeInTheDocument();
  });
});
