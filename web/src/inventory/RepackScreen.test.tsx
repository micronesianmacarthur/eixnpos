import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { apiUrl, server } from "../test/msw";
import { CATEGORIES, page } from "../test/inventory";
import { BLOCKED_PLAN, BOTTLE, CARTON, EXECUTION, MAPPING, PLAN, REVERSE_PLAN } from "../test/stock";
import { renderApp } from "../test/render";
import type { RepackMapping, RepackPlan } from "./stockApi";

/**
 * `/repack` — the two columns of PRD §4.7 and the server-computed preview of spec §5.
 *
 * The teeth are: the preview's numbers are **read back**, never inputs (there is no editable cost
 * anywhere on the right), switching direction is a different request to the same endpoint, and the
 * execution posts the direction the operator confirmed. A blocker keeps Confirm disabled.
 */

let previews: any[] = [];
let executions: { body: any; key: string | null }[] = [];
let mappingCreates: { body: any; key: string | null }[] = [];
let mappings: RepackMapping[] = [];
let previewAnswer: (body: any) => RepackPlan = (body) =>
  body.direction === "REVERSE" ? REVERSE_PLAN : PLAN;

const MAPPED_PRODUCT = 50;

beforeEach(() => {
  previews = [];
  executions = [];
  mappingCreates = [];
  mappings = [MAPPING];
  previewAnswer = (body) => (body.direction === "REVERSE" ? REVERSE_PLAN : PLAN);

  server.use(http.get(apiUrl("/categories"), () => HttpResponse.json(page(CATEGORIES, { page_size: 100 }))));
  server.use(
    http.get(apiUrl("/products"), () =>
      HttpResponse.json(page([CARTON, BOTTLE], { page_size: 10 })),
    ),
  );
  server.use(
    http.get(apiUrl("/repacks/mappings"), ({ request }) => {
      const product = Number(new URL(request.url).searchParams.get("product"));
      const rows = mappings.filter(
        (mapping) => mapping.parent.id === product || mapping.child.id === product,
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
      mappings = [MAPPING];
      return HttpResponse.json(MAPPING, { status: 201 });
    }),
  );
});

/** Picks the carton as the item and waits for its mapping to load. */
async function chooseItem(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByTestId(`stocked-hit-pck-0050`));
  await screen.findByTestId("mapping-readonly");
  return user;
}

/** Types a quantity and waits for the server's preview to be rendered. */
async function previewQuantity(user: ReturnType<typeof userEvent.setup>, value: string) {
  await user.type(screen.getByLabelText("Packs to open"), value);
  await screen.findByTestId("preview-unit-cost");
  await waitFor(() => expect(previews.length).toBeGreaterThan(0));
}

describe("the repack screen", () => {
  it("shows the existing mapping read-only in both directions (PRD §4.6, §4.7)", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseItem(user);

    const card = screen.getByTestId("mapping-readonly");
    expect(within(card).getByText("1 CARTON OF WATER = 20 BOTTLED WATER")).toBeInTheDocument();
    expect(within(card).getByText("20 BOTTLED WATER = 1 CARTON OF WATER")).toBeInTheDocument();
    // A defined mapping is not editable here: no ratio input, only "define" when there is none.
    expect(screen.queryByLabelText(/Child units per 1/)).not.toBeInTheDocument();
    expect(screen.getByTestId("direction-FORWARD")).toHaveTextContent(
      "Open a pack — 1 CARTON OF WATER = 20 BOTTLED WATER",
    );
  });

  it("renders the server's preview and offers no editable cost (PRD §4.7)", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/repack" });
    await chooseItem(user);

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
    await chooseItem(user);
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
    await chooseItem(user);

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
    await chooseItem(user);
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
    await chooseItem(user);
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

    await user.click(await screen.findByTestId("stocked-hit-pck-0050"));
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
    // The definition answers with the mapping, which the screen now shows read-only.
    expect(await screen.findByTestId("mapping-readonly")).toHaveTextContent(
      "1 CARTON OF WATER = 20 BOTTLED WATER",
    );
  });
});
