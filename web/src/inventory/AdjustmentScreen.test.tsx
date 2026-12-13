import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import {
  BLOCKED_POST,
  PREVIEW,
  cancelledDocument,
  openSheet,
  postedDocument,
} from "../test/adjustments";
import { CATEGORY_PAGE, page } from "../test/inventory";
import { apiUrl, server } from "../test/msw";
import { cashier, renderApp } from "../test/render";
import { BOTTLE } from "../test/stock";
import type { AdjustmentDetail } from "./adjustmentsApi";

/**
 * `/inventory/adjustments/:id` — the blind sheet, the count actions, the posting confirmation and
 * the read-only document (inventory-adjustments PRD §1.2-§1.4, §7, §8; spec §2, §3, §8).
 */

let current: AdjustmentDetail;
let counts: { body: any }[] = [];
let resets: string[] = [];
let cancels: { body: any }[] = [];
let posts: string[] = [];
let previewCalls = 0;

beforeEach(() => {
  current = openSheet();
  counts = [];
  resets = [];
  cancels = [];
  posts = [];
  previewCalls = 0;

  server.use(
    http.get(apiUrl("/adjustments/7"), () => HttpResponse.json(current)),
    http.get(apiUrl("/categories"), () => HttpResponse.json(CATEGORY_PAGE)),
    http.get(apiUrl("/products"), () => HttpResponse.json(page([BOTTLE], { page_size: 10 }))),
    http.post(apiUrl("/adjustments/7/lines"), async ({ request }) => {
      counts.push({ body: await request.json() });
      return HttpResponse.json(current);
    }),
    http.post(apiUrl("/adjustments/7/lines/:lineId/reset"), ({ params }) => {
      resets.push(String(params.lineId));
      return HttpResponse.json(current);
    }),
    http.post(apiUrl("/adjustments/7/preview"), () => {
      previewCalls += 1;
      return HttpResponse.json(PREVIEW);
    }),
    http.post(apiUrl("/adjustments/7/post"), ({ request }) => {
      posts.push(request.headers.get("Idempotency-Key") ?? "");
      current = postedDocument();
      return HttpResponse.json(current);
    }),
    http.post(apiUrl("/adjustments/7/cancel"), async ({ request }) => {
      cancels.push({ body: await request.json() });
      current = cancelledDocument();
      return HttpResponse.json(current);
    }),
  );
});

describe("the open count sheet is blind", () => {
  it("renders counted quantities, causes and notes but no expected, difference or cost", async () => {
    // The server omits the three figures (spec §2). Even if a payload carried them, the screen
    // must not read them: this fixture smuggles them in and the DOM must stay clean.
    current = openSheet({
      lines: openSheet().lines.map((line) => ({
        ...line,
        expected_qty: "41.000",
        difference_qty: "-41.000",
        unit_cost: "7.77",
      })),
    });
    renderApp({ route: "/inventory/adjustments/7" });

    expect(await screen.findByTestId("open-sheet")).toBeInTheDocument();
    expect(screen.getByTestId("coverage")).toHaveTextContent("2 of 4 counted · 2 not counted");

    const row = screen.getByTestId("sheet-line-71");
    expect(within(row).getByTestId("line-counted-71")).toHaveTextContent("9");
    expect(within(row).getByTestId("line-cause-71")).toHaveTextContent("Broken");
    expect(within(row).getByTestId("line-note-71")).toHaveTextContent("CASE DROPPED");
    expect(screen.getByTestId("sheet-line-73")).toHaveTextContent("Not counted");

    // No expected figure, no difference, no cost — and none of the smuggled values.
    expect(screen.queryByText(/expected/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/difference/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/41\.000/)).not.toBeInTheDocument();
    expect(screen.queryByText(/7\.77/)).not.toBeInTheDocument();
  });

  it("keeps on-hand out of the product search too", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/adjustments/7" });
    await screen.findByTestId("open-sheet");

    await user.type(screen.getByLabelText("Find a product"), "water");
    const hit = await screen.findByTestId("stocked-hit-bvr-0042");
    expect(hit).toHaveTextContent("BOTTLED WATER");
    // The search offers the product, not the figure the count is measured against.
    expect(hit).not.toHaveTextContent("on hand");
    expect(screen.queryByText(/24 on hand/)).not.toBeInTheDocument();
  });
});

describe("counting", () => {
  it("saves a row with Enter, at three decimals and with the sheet's default cause", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/adjustments/7" });
    await screen.findByTestId("open-sheet");

    await user.click(await screen.findByTestId("stocked-hit-bvr-0042"));
    await user.type(screen.getByLabelText("Counted quantity"), "9");
    await user.type(screen.getByLabelText("Note"), "case dropped");
    await user.type(screen.getByLabelText("Counted quantity"), "{Enter}");

    await waitFor(() => expect(counts).toHaveLength(1));
    expect(counts[0]?.body).toEqual({
      product_id: 42,
      counted_qty: "9.000",
      cause_code: "COUNT ERROR",
      note: "CASE DROPPED",
    });
    // The form is ready for the next product.
    await waitFor(() => expect(screen.queryByTestId("count-product")).not.toBeInTheDocument());
    expect(screen.getByLabelText("Counted quantity")).toHaveValue("");
  });

  it("recounts a line through a confirmation that clears the measurement", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/adjustments/7" });
    await screen.findByTestId("open-sheet");

    await user.click(screen.getByTestId("recount-71"));
    const dialog = await screen.findByTestId("recount-dialog");
    expect(dialog).toHaveTextContent("Recount BOTTLED WATER?");
    await user.click(screen.getByTestId("recount-confirm"));

    await waitFor(() => expect(resets).toEqual(["71"]));
    await waitFor(() =>
      expect(screen.queryByTestId("recount-dialog")).not.toBeInTheDocument(),
    );
  });

  it("cancels the sheet with a reason and renders the cancelled document", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/adjustments/7" });
    await screen.findByTestId("open-sheet");

    await user.click(screen.getByTestId("cancel-count"));
    await screen.findByTestId("cancel-count-dialog");
    await user.type(screen.getByLabelText("Reason"), "started twice");
    await user.click(screen.getByTestId("cancel-count-confirm"));

    await waitFor(() => expect(cancels).toHaveLength(1));
    expect(cancels[0]?.body).toEqual({ reason: "STARTED TWICE" });
    expect(await screen.findByTestId("count-document")).toHaveTextContent("Cancelled");
    expect(screen.getByTestId("cancelled-meta")).toHaveTextContent("STARTED TWICE");
  });
});

describe("preview and post", () => {
  it("reveals the figures, posts with an idempotency key and shows the posted document", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/adjustments/7" });
    await screen.findByTestId("open-sheet");

    await user.click(screen.getByTestId("open-preview"));
    const panel = await screen.findByTestId("preview-panel");
    expect(previewCalls).toBe(1);
    expect(await screen.findByTestId("preview-line-71")).toHaveTextContent("12");
    expect(screen.getByTestId("preview-line-71")).toHaveTextContent("9");
    expect(screen.getByTestId("preview-line-71")).toHaveTextContent("-3");
    expect(screen.getByTestId("preview-net-qty")).toHaveTextContent("-3");
    expect(screen.getByTestId("preview-net-value")).toHaveTextContent("3.60");
    expect(panel).toBeInTheDocument();

    await user.click(screen.getByTestId("post-count"));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toBeTruthy();
    // The document, opening on differences: the loss and the gain, not the zero or the skip.
    expect(await screen.findByTestId("count-document")).toHaveTextContent("ADJ-000004");
    expect(screen.getByTestId("document-line-81")).toBeInTheDocument();
    expect(screen.getByTestId("document-line-83")).toBeInTheDocument();
    expect(screen.queryByTestId("document-line-82")).not.toBeInTheDocument();
    expect(screen.queryByTestId("document-line-84")).not.toBeInTheDocument();
  });

  it("renders a blocked post against its row and leaves the sheet open", async () => {
    const user = userEvent.setup();
    server.use(
      http.post(apiUrl("/adjustments/7/post"), () =>
        HttpResponse.json(BLOCKED_POST, { status: 422 }),
      ),
    );
    renderApp({ route: "/inventory/adjustments/7" });
    await screen.findByTestId("open-sheet");

    await user.click(screen.getByTestId("open-preview"));
    await screen.findByTestId("preview-panel");
    await user.click(screen.getByTestId("post-count"));

    const blocker = await screen.findByTestId("preview-blocker-71");
    expect(blocker).toHaveTextContent("cannot apply -3");
    expect(screen.getByTestId("post-error")).toHaveTextContent("cannot post");
    // The sheet is still open on the same screen, with its counted rows intact.
    expect(screen.getByTestId("open-sheet")).toBeInTheDocument();
    expect(screen.getByTestId("sheet-line-71")).toHaveTextContent("9");
    expect(screen.getByTestId("post-blocked-note")).toBeInTheDocument();
  });

  it("opens the confirmation from a ?mode=preview deep link", async () => {
    renderApp({ route: "/inventory/adjustments/7?mode=preview" });

    expect(await screen.findByTestId("preview-panel")).toBeInTheDocument();
    expect(previewCalls).toBe(1);
    expect(screen.getByTestId("open-sheet")).toBeInTheDocument();
  });
});

describe("the cashier's view", () => {
  it("counts and reads the sheet, with no preview, post or cancel control", async () => {
    renderApp({
      route: "/inventory/adjustments/7",
      session: { status: "authenticated", user: cashier() },
    });

    expect(await screen.findByTestId("open-sheet")).toBeInTheDocument();
    expect(screen.getByTestId("count-form")).toBeInTheDocument();
    expect(screen.getByTestId("recount-71")).toBeInTheDocument();
    expect(screen.queryByTestId("open-preview")).not.toBeInTheDocument();
    expect(screen.queryByTestId("cancel-count")).not.toBeInTheDocument();
    expect(screen.queryByTestId("post-count")).not.toBeInTheDocument();
  });

  it("gets /403 on a deep link to the manager's confirmation", async () => {
    renderApp({
      route: "/inventory/adjustments/7?mode=preview",
      session: { status: "authenticated", user: cashier() },
      withProbe: true,
    });

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/403"));
    expect(previewCalls).toBe(0);
  });
});

describe("the posted document", () => {
  it("switches between differences, not counted and all", async () => {
    const user = userEvent.setup();
    current = postedDocument();
    renderApp({ route: "/inventory/adjustments/7" });

    expect(await screen.findByTestId("count-document")).toHaveTextContent("ADJ-000004");
    expect(screen.getByTestId("posted-meta")).toHaveTextContent("Posted by Mary Manager");
    expect(screen.getAllByTestId(/^document-line-/)).toHaveLength(2);

    await user.click(screen.getByTestId("show-not-counted"));
    await waitFor(() => expect(screen.getAllByTestId(/^document-line-/)).toHaveLength(1));
    expect(screen.getByTestId("document-line-84")).toHaveTextContent("(archived)");

    await user.click(screen.getByTestId("show-all"));
    await waitFor(() => expect(screen.getAllByTestId(/^document-line-/)).toHaveLength(4));
  });
});
