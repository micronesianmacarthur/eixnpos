import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { CATEGORIES, page } from "../test/inventory";
import {
  BLOCKED_PLAN,
  BOTTLE,
  CARTON,
  CARTON_PACK,
  EXECUTION,
  MAPPING,
  PACK,
  PACK_OF_SIX,
  PACK_PIECE,
  PACK_SIX,
  PIECE,
  PLAN,
  REVERSE_PLAN,
} from "../test/stock";
import { cashier, manager, renderApp, signedIn } from "../test/render";
import type { Product } from "./api";
import type { RepackMapping, RepackPlan } from "./stockApi";

/**
 * `/repack` — the two columns of PRD §4.7 and the server-computed preview of spec §5.
 *
 * The teeth are: the preview's numbers are **read back**, never inputs (there is no editable cost
 * anywhere on the right), switching direction is a different request to the same endpoint, and the
 * execution posts the direction the operator confirmed. A blocker keeps Confirm disabled.
 *
 * The picker is an edge list (spec §8): an item in the middle of a chain — `CARTON → PACK`,
 * `PACK → PIECE` — sees both edges, the selected edge's role for the item names the direction, and
 * preview/execute carry that edge's id. Extending a chain is one `POST` that leaves the edge above
 * it alone, and the one-parent rule is the server's refusal, shown rather than swallowed.
 */

let previews: any[] = [];
let executions: { body: any; key: string | null }[] = [];
let mappingCreates: { body: any; key: string | null }[] = [];
let mappings: RepackMapping[] = [];
let products: Product[] = [];
let previewAnswer: (body: any) => RepackPlan = (body) =>
  body.direction === "REVERSE" ? REVERSE_PLAN : PLAN;
let createAnswer: (body: any) => RepackMapping = () => MAPPING;
let createRefusal: {
  status: number;
  code: string;
  message: string;
  fields?: Record<string, string>;
} | null = null;

const MAPPED_PRODUCT = 50;
const CHAIN_MIDDLE = 51;

beforeEach(() => {
  previews = [];
  executions = [];
  mappingCreates = [];
  mappings = [MAPPING];
  products = [CARTON, BOTTLE];
  previewAnswer = (body) => (body.direction === "REVERSE" ? REVERSE_PLAN : PLAN);
  createAnswer = () => MAPPING;
  createRefusal = null;

  server.use(http.get(apiUrl("/categories"), () => HttpResponse.json(page(CATEGORIES, { page_size: 100 }))));
  server.use(http.get(apiUrl("/products"), () => HttpResponse.json(page(products, { page_size: 10 }))));
  server.use(
    http.get(apiUrl("/repacks/mappings"), ({ request }) => {
      // With no `product` this is the whole mapping table: the inline create reads it to keep an
      // already-parented product off its child picker (PRD §4.2).
      const product = new URL(request.url).searchParams.get("product");
      const rows =
        product === null
          ? mappings
          : mappings.filter(
              (mapping) =>
                mapping.parent.id === Number(product) || mapping.child.id === Number(product),
            );
      return HttpResponse.json(page(rows, { page_size: 100 }));
    }),
  );
  server.use(
    http.post(apiUrl("/repacks/preview"), async ({ request }) => {
      const body = await request.json();
      previews.push(body);
      return HttpResponse.json(previewAnswer(body));
    }),
  );
  server.use(
    http.post(apiUrl("/repacks/execute"), async ({ request }) => {
      const body = (await request.json()) as { direction: "FORWARD" | "REVERSE"; qty: string };
      executions.push({ body, key: request.headers.get("Idempotency-Key") });
      return HttpResponse.json({
        ...EXECUTION,
        direction: body.direction,
        qty_parent: body.qty,
      });
    }),
  );
  server.use(
    http.post(apiUrl("/repacks/mappings"), async ({ request }) => {
      const body = await request.json();
      mappingCreates.push({ body, key: request.headers.get("Idempotency-Key") });
      if (createRefusal !== null) {
        return apiRefusal(
          createRefusal.status,
          createRefusal.code,
          createRefusal.message,
          createRefusal.fields,
        );
      }
      const created = createAnswer(body);
      mappings = [...mappings.filter((edge) => edge.id !== created.id), created];
      return HttpResponse.json(created, { status: 201 });
    }),
  );
});

/** Picks a stocked product as the item. */
async function chooseItem(user: ReturnType<typeof userEvent.setup>, sku = "pck-0050") {
  await user.click(await screen.findByTestId(`stocked-hit-${sku}`));
}

/** Picks an item that at least one edge names, and waits for the edge list. */
async function chooseMappedItem(user: ReturnType<typeof userEvent.setup>, sku = "pck-0050") {
  await chooseItem(user, sku);
  await screen.findByTestId("mapping-picker");
}

/** Types a quantity and waits for the server's preview to be rendered. */
async function previewQuantity(user: ReturnType<typeof userEvent.setup>, value: string) {
  await user.type(screen.getByLabelText("Packs to open"), value);
  await screen.findByTestId("preview-unit-cost");
  await waitFor(() => expect(previews.length).toBeGreaterThan(0));
}

describe("the repack screen", () => {
  it("lists the item's edge in both directions and offers no ratio input (PRD §4.6, §4.7)", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseMappedItem(user);

    const picker = screen.getByTestId("mapping-picker");
    expect(within(picker).getAllByRole("radio")).toHaveLength(1);
    expect(within(picker).getByText("1 CARTON OF WATER = 20 BOTTLED WATER")).toBeInTheDocument();
    expect(within(picker).getByText("20 BOTTLED WATER = 1 CARTON OF WATER")).toBeInTheDocument();
    expect(within(picker).getByRole("radio")).toBeChecked();
    // The item is the edge's parent, so that is what the edge says about the direction.
    expect(within(picker).getByText(/This item is the parent — open a pack/)).toBeInTheDocument();
    // The copy is about edges, not about the one child a product used to be mapped to.
    expect(
      within(picker).getByText(/A product may be the child of one edge and the parent of another/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/mapped to one child/)).not.toBeInTheDocument();

    // A defined mapping is still not editable here: no ratio input, no replace-the-mapping control.
    expect(screen.queryByLabelText(/Child units per 1/)).not.toBeInTheDocument();
    expect(screen.queryByTestId("change-mapping")).not.toBeInTheDocument();
    expect(screen.getByTestId("direction-FORWARD")).toHaveTextContent(
      "Open a pack — 1 CARTON OF WATER = 20 BOTTLED WATER",
    );
  });

  it("renders the server's preview and offers no editable cost (PRD §4.7)", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseMappedItem(user);

    await user.type(screen.getByLabelText("Packs to open"), "12");
    const cost = await screen.findByTestId("preview-unit-cost");
    await waitFor(() => expect(cost).toHaveTextContent("$1.21"));

    // The layers, the created layer and the resulting on-hand are the payload's numbers.
    const consumed = screen.getByTestId("preview-consumed");
    expect(within(consumed).getByText("#900")).toBeInTheDocument();
    expect(within(consumed).getByText("#901")).toBeInTheDocument();
    expect(within(consumed).getByText("10")).toBeInTheDocument();
    expect(within(consumed).getByText("2")).toBeInTheDocument();
    expect(screen.getByTestId("preview-created-cost")).toHaveTextContent("240 at $1.21 per unit");
    expect(screen.getByTestId("preview-movement")).toHaveTextContent("CARTON OF WATER -12");
    expect(screen.getByTestId("preview-movement")).toHaveTextContent("BOTTLED WATER +240");
    expect(screen.getByTestId("preview-on-hand")).toHaveTextContent("CARTON OF WATER: 12");
    expect(screen.getByTestId("preview-result")).toHaveTextContent("BOTTLED WATER on hand after: 264");
    expect(screen.getByTestId("preview-result")).toHaveTextContent("Rounding remainder");

    // Read-only: nothing on the card is an input, and no field is named for a cost.
    expect(screen.queryByRole("textbox", { name: /unit cost/i })).not.toBeInTheDocument();
    expect(within(screen.getByTestId("repack-preview")).queryByRole("textbox")).not.toBeInTheDocument();

    expect(previews.at(-1)).toEqual({ mapping_id: 7, qty: "12.000", direction: "FORWARD" });
  });

  it("asks for the reverse direction against the same endpoint and swaps the source (PRD §4.4)", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseMappedItem(user);
    await previewQuantity(user, "12");

    await user.click(screen.getByTestId("direction-REVERSE"));

    await waitFor(() =>
      expect(previews.at(-1)).toEqual({
        mapping_id: 7,
        qty: "12.000",
        direction: "REVERSE",
      }),
    );
    // The quantity label and the movement both follow the direction; the child is now the source.
    await waitFor(() =>
      expect(screen.getByTestId("preview-movement")).toHaveTextContent("BOTTLED WATER -240"),
    );
    expect(screen.getByLabelText("Packs to assemble")).toHaveValue("12");
  });

  it("disables Confirm while a blocker stands and names the blocker (PRD §4.7)", async () => {
    previewAnswer = () => BLOCKED_PLAN;
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseMappedItem(user);

    await user.type(screen.getByLabelText("Packs to open"), "20");

    const blockers = await screen.findByTestId("preview-blockers");
    expect(blockers).toHaveTextContent("8 short of the 20 requested");
    expect(screen.getByTestId("confirm-repack")).toBeDisabled();
    // The blocker names `qty`, so the quantity input itself carries the message.
    expect(screen.getByLabelText("Packs to open")).toHaveAttribute("aria-invalid", "true");
  });

  it("executes only after the confirmation and reports the audit id (PRD §4.5, §4.7)", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseMappedItem(user);
    await previewQuantity(user, "12");

    await user.click(screen.getByTestId("confirm-repack"));
    const dialog = await screen.findByTestId("confirm-repack-dialog");
    expect(dialog).toHaveTextContent("cannot be undone");
    await user.click(within(dialog).getByTestId("execute-repack"));

    await waitFor(() => expect(executions).toHaveLength(1));
    expect(executions[0]?.body).toEqual({ mapping_id: 7, qty: "12.000", direction: "FORWARD" });
    expect(executions[0]?.key).toBeTruthy();
    expect(await screen.findByTestId("repack-audit")).toHaveTextContent("audit #1234");
    // The quantity is cleared for the next action; nothing else was reset.
    expect(screen.getByLabelText("Packs to open")).toHaveValue("");
    expect(screen.getByTestId("repack-item")).toHaveTextContent("pck-0050 CARTON OF WATER");
  });

  it("posts the reverse direction to the execution when that is what was confirmed", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseMappedItem(user);
    await previewQuantity(user, "12");
    await user.click(screen.getByTestId("direction-REVERSE"));
    await waitFor(() => expect(previews.at(-1)?.direction).toBe("REVERSE"));

    await user.click(screen.getByTestId("confirm-repack"));
    await user.click(
      within(await screen.findByTestId("confirm-repack-dialog")).getByTestId("execute-repack"),
    );

    await waitFor(() => expect(executions).toHaveLength(1));
    expect(executions[0]?.body.direction).toBe("REVERSE");
  });

  it("defines a mapping inline for an item that has none, showing both directions as typed", async () => {
    mappings = [];
    const user = userEvent.setup();
    renderApp({ route: "/repack" });

    await chooseItem(user);
    expect(await screen.findByTestId("no-mapping")).toHaveTextContent("no mapping yet");
    await user.click(screen.getByTestId("define-mapping"));

    const form = await screen.findByTestId("mapping-form");
    // The child picker filters to active stocked products and leaves the parent out.
    await user.click(await within(form).findByTestId("stocked-hit-bvr-0042"));
    expect(within(form).getByTestId("chosen-child")).toHaveTextContent("BOTTLED WATER");

    await user.type(within(form).getByLabelText(/Child units per 1/), "20");
    const typed = within(form).getByTestId("typed-directions");
    expect(typed).toHaveTextContent("1 CARTON OF WATER = 20 BOTTLED WATER");
    expect(typed).toHaveTextContent("20 BOTTLED WATER = 1 CARTON OF WATER");

    await user.click(within(form).getByTestId("save-mapping"));

    await waitFor(() => expect(mappingCreates).toHaveLength(1));
    expect(mappingCreates[0]?.body).toEqual({ parent: MAPPED_PRODUCT, ratio: "20", child_id: 42 });
    expect(mappingCreates[0]?.key).toBeTruthy();
    // The definition answers with the edge, which the picker lists and selects.
    const picker = await screen.findByTestId("mapping-picker");
    expect(within(picker).getByText("1 CARTON OF WATER = 20 BOTTLED WATER")).toBeInTheDocument();
    expect(within(picker).getByRole("radio")).toBeChecked();
  });

  it('lists both edges of a product in the middle of a chain (spec §9 "Repack chain")', async () => {
    products = [CARTON, PACK, PIECE, PACK_OF_SIX, BOTTLE];
    mappings = [MAPPING, CARTON_PACK, PACK_PIECE];
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseMappedItem(user, "pck-0051");

    const picker = screen.getByTestId("mapping-picker");
    // The pack is the child of one edge and the parent of another; both are its business.
    expect(within(picker).getAllByRole("radio")).toHaveLength(2);
    expect(within(picker).getByText("1 CARTON OF WATER = 10 PACK OF WATER")).toBeInTheDocument();
    expect(within(picker).getByText("10 PACK OF WATER = 1 CARTON OF WATER")).toBeInTheDocument();
    expect(within(picker).getByText("1 PACK OF WATER = 20 PIECE OF WATER")).toBeInTheDocument();
    expect(within(picker).getByText("20 PIECE OF WATER = 1 PACK OF WATER")).toBeInTheDocument();
    // The item's role in each edge is what its direction will mean.
    expect(within(picker).getByText(/This item is the child — assemble packs/)).toBeInTheDocument();
    expect(within(picker).getByText(/This item is the parent — open a pack/)).toBeInTheDocument();
    // Extending the chain is offered although the item already parents an edge.
    expect(screen.getByTestId("add-mapping")).toBeInTheDocument();
  });

  it('names the direction from the selected edge and carries its id (spec §9 "Repack edges")', async () => {
    products = [CARTON, PACK, PIECE, PACK_OF_SIX, BOTTLE];
    mappings = [MAPPING, CARTON_PACK, PACK_PIECE];
    previewAnswer = (body) => ({ ...PLAN, mapping_id: body.mapping_id, direction: body.direction });
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseMappedItem(user, "pck-0051");

    // The server's first edge names the pack as its child, so that edge starts in "assemble".
    expect(within(screen.getByTestId("mapping-edge-70")).getByRole("radio")).toBeChecked();
    await waitFor(() =>
      expect(screen.getByTestId("direction-REVERSE")).toHaveAttribute("aria-pressed", "true"),
    );
    expect(screen.getByTestId("direction-FORWARD")).toHaveTextContent(
      "Open a pack — 1 CARTON OF WATER = 10 PACK OF WATER",
    );
    expect(screen.getByTestId("direction-REVERSE")).toHaveTextContent(
      "Assemble packs — 10 PACK OF WATER = 1 CARTON OF WATER",
    );
    expect(screen.getByLabelText("Packs to assemble")).toBeInTheDocument();

    // Selecting the edge below it re-names both directions and starts forward instead.
    await user.click(within(screen.getByTestId("mapping-edge-71")).getByRole("radio"));
    await waitFor(() =>
      expect(screen.getByTestId("direction-FORWARD")).toHaveAttribute("aria-pressed", "true"),
    );
    expect(screen.getByTestId("direction-FORWARD")).toHaveTextContent(
      "Open a pack — 1 PACK OF WATER = 20 PIECE OF WATER",
    );
    expect(screen.getByTestId("direction-REVERSE")).toHaveTextContent(
      "Assemble packs — 20 PIECE OF WATER = 1 PACK OF WATER",
    );

    // The selected edge's id is what the preview and the execution carry.
    await user.type(screen.getByLabelText("Packs to open"), "2");
    await waitFor(() =>
      expect(previews.at(-1)).toEqual({ mapping_id: 71, qty: "2.000", direction: "FORWARD" }),
    );
    await screen.findByTestId("preview-unit-cost");
    await user.click(screen.getByTestId("confirm-repack"));
    await user.click(
      within(await screen.findByTestId("confirm-repack-dialog")).getByTestId("execute-repack"),
    );

    await waitFor(() => expect(executions).toHaveLength(1));
    expect(executions[0]?.body).toEqual({ mapping_id: 71, qty: "2.000", direction: "FORWARD" });
  });

  it("extends the chain with the middle product as parent without touching the first edge", async () => {
    products = [CARTON, PACK, PIECE, PACK_OF_SIX, BOTTLE];
    mappings = [MAPPING, CARTON_PACK, PACK_PIECE];
    createAnswer = () => PACK_SIX;
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseMappedItem(user, "pck-0051");

    await user.click(screen.getByTestId("add-mapping"));
    const form = await screen.findByTestId("mapping-form");
    // The form asks what the item becomes; the edge above it is still listed beside it.
    expect(within(form).getByLabelText(/Child units per 1 PACK OF WATER/)).toBeInTheDocument();
    expect(screen.getByTestId("mapping-edge-70")).toBeInTheDocument();

    // A product that already has a parent is not offered (the bottle and the piece are children).
    expect(within(form).queryByTestId("stocked-hit-bvr-0042")).not.toBeInTheDocument();
    expect(within(form).queryByTestId("stocked-hit-pce-0052")).not.toBeInTheDocument();
    await user.click(within(form).getByTestId("stocked-hit-pck-0053"));
    await user.type(within(form).getByLabelText(/Child units per 1/), "6");
    await user.click(within(form).getByTestId("save-mapping"));

    // One create: the middle product as the parent, a second pack size as the child.
    await waitFor(() => expect(mappingCreates).toHaveLength(1));
    expect(mappingCreates[0]?.body).toEqual({ parent: CHAIN_MIDDLE, ratio: "6", child_id: 53 });
    expect(mappingCreates[0]?.key).toBeTruthy();

    // The picker now holds three edges, the new one selected; the first still reads as it did.
    await waitFor(() =>
      expect(within(screen.getByTestId("mapping-picker")).getAllByRole("radio")).toHaveLength(3),
    );
    expect(
      within(screen.getByTestId("mapping-edge-70")).getByText("1 CARTON OF WATER = 10 PACK OF WATER"),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(within(screen.getByTestId("mapping-edge-72")).getByRole("radio")).toBeChecked(),
    );
    expect(screen.getByTestId("direction-FORWARD")).toHaveTextContent(
      "Open a pack — 1 PACK OF WATER = 6 PACK OF SIX",
    );
    // Nothing was asked of the edge that was already there.
    expect(previews.every((body) => body.mapping_id !== 70)).toBe(true);
  });

  it("shows the server's refusal when the chosen child already has a parent (PRD §4.2)", async () => {
    products = [CARTON, PACK, PIECE, PACK_OF_SIX, BOTTLE];
    // The picker's own read is stale — it does not know the piece already has a parent.
    mappings = [MAPPING, CARTON_PACK];
    createRefusal = {
      status: 409,
      code: "repack_child_already_mapped",
      message: "52 PIECE OF WATER is already mapped as the child of 51 PACK OF WATER.",
    };
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseMappedItem(user, "pck-0051");

    await user.click(screen.getByTestId("add-mapping"));
    const form = await screen.findByTestId("mapping-form");
    await user.click(within(form).getByTestId("stocked-hit-pce-0052"));
    await user.type(within(form).getByLabelText(/Child units per 1/), "20");
    await user.click(within(form).getByTestId("save-mapping"));

    await waitFor(() => expect(mappingCreates).toHaveLength(1));
    expect(mappingCreates[0]?.body).toEqual({ parent: CHAIN_MIDDLE, ratio: "20", child_id: 52 });
    // The refusal is the server's sentence, beside the form that was refused.
    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "PIECE OF WATER is already mapped as the child of",
    );
    // The draft keeps what was entered.
    expect(within(form).getByLabelText(/Child units per 1/)).toHaveValue("20");
    expect(within(form).getByTestId("chosen-child")).toHaveTextContent("PIECE OF WATER");
  });

  it('lets a cashier open, preview and execute with no mapping control (spec §9 "Repack access")', async () => {
    const user = userEvent.setup();
    // The route guard is `auth`, not `staff`, so the cashier lands on the screen, not on /403.
    renderApp({ route: "/repack", session: signedIn(cashier()), withProbe: true });
    expect(screen.getByRole("heading", { level: 1, name: "Repack" })).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent(/^\/repack$/);

    // The edge, both directions and the preview are the cashier's to work with.
    await chooseMappedItem(user);
    expect(within(screen.getByTestId("mapping-picker")).getAllByRole("radio")).toHaveLength(1);
    await previewQuantity(user, "12");

    // A definition is a manager's authority (PRD §4.5): no create, no edit, nothing to press.
    expect(screen.queryByTestId("add-mapping")).not.toBeInTheDocument();
    expect(screen.queryByTestId("define-mapping")).not.toBeInTheDocument();
    expect(screen.queryByTestId("mapping-form")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("confirm-repack"));
    await user.click(
      within(await screen.findByTestId("confirm-repack-dialog")).getByTestId("execute-repack"),
    );

    await waitFor(() => expect(executions).toHaveLength(1));
    expect(executions[0]?.body).toEqual({ mapping_id: 7, qty: "12.000", direction: "FORWARD" });
    expect(await screen.findByTestId("repack-audit")).toHaveTextContent("audit #1234");
    // Nothing was ever defined by this operator, and nothing could have been.
    expect(mappingCreates).toHaveLength(0);
  });

  it("tells a cashier an unmapped product is a manager's job, as a state and not an error", async () => {
    mappings = [];
    const user = userEvent.setup();
    renderApp({ route: "/repack", session: signedIn(cashier()) });

    await chooseItem(user);

    const state = await screen.findByTestId("no-mapping");
    expect(state).toHaveTextContent("CARTON OF WATER has no mapping yet.");
    expect(screen.getByTestId("no-mapping-hint")).toHaveTextContent(/ask one to map it/i);
    // Nothing failed and nothing is offered: no alert, no create, no inline form.
    expect(within(state).queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByTestId("define-mapping")).not.toBeInTheDocument();
    expect(screen.queryByTestId("add-mapping")).not.toBeInTheDocument();
    expect(screen.queryByTestId("mapping-form")).not.toBeInTheDocument();
    // The screen still works: without an edge there is no quantity to enter and nothing to confirm.
    expect(screen.queryByTestId("repack-qty")).not.toBeInTheDocument();
    expect(screen.getByTestId("confirm-repack")).toBeDisabled();
  });

  it("keeps the mapping create for a manager (inventory spec §8)", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/repack", session: signedIn(manager()) });
    await chooseMappedItem(user);

    expect(screen.getByTestId("add-mapping")).toBeInTheDocument();
  });
});
