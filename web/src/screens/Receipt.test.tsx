import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { renderApp } from "../test/render";
import { OPEN_SESSION, page, RECEIPT } from "../test/sales";

/**
 * `/receipt/:number`'s one action (sales PRD §8.2, §8.3; sales spec §7 and §8's "Receipt close"
 * row).
 *
 * Close is exercised through the real app tree and the real router, because what it does is a
 * history move: one entry back to whichever screen opened the receipt, and the dashboard with
 * `replace` when the receipt is the session's first entry. MSW stays at the network boundary so
 * the "nothing is posted" half is observable — the click must not write and must not re-read the
 * document.
 */

/** The receipt route under test: the sale the screen is given in the address bar. */
const RECEIPT_NUMBER = "S-000012";

/** The screen the receipt was opened from, serving the reads the till makes when it mounts. */
function serveTill() {
  server.use(
    http.get(apiUrl("/session/current"), () => HttpResponse.json({ session: OPEN_SESSION })),
    http.get(apiUrl("/categories"), () => HttpResponse.json(page([]))),
    http.get(apiUrl("/sales/search"), () => HttpResponse.json([])),
  );
}

/** `GET /api/sales/{number}/receipt`, counting the reads so a click can be proven not to refetch. */
function serveReceipt(): { reads: string[] } {
  const reads: string[] = [];
  server.use(
    http.get(apiUrl(`/sales/${RECEIPT_NUMBER}/receipt`), () => {
      reads.push(RECEIPT_NUMBER);
      return HttpResponse.json(RECEIPT);
    }),
  );
  return { reads };
}

/** Every request the app makes from now on, as `METHOD /path`, so the click's effect is visible. */
function recordRequests(): { made: string[]; stop: () => void } {
  const made: string[] = [];
  const listener = (event: { data: { request: Request } }) => {
    const { request } = event.data;
    made.push(`${request.method} ${new URL(request.url).pathname}`);
  };
  server.events.on("request:start", listener);
  return { made, stop: () => server.events.removeListener("request:start", listener) };
}

describe("closing the receipt", () => {
  it("steps back to the screen that opened it, and posts nothing", async () => {
    const user = userEvent.setup();
    serveTill();
    const receipt = serveReceipt();

    renderApp({
      initialEntries: ["/sale", `/receipt/${RECEIPT_NUMBER}`],
      withProbe: true,
    });

    // The receipt's only action is a labelled button in a toolbar row above the paper (PRD §8.3).
    const actions = await screen.findByTestId("receipt-actions");
    const close = within(actions).getByRole("button", { name: "Close" });
    expect(within(actions).getAllByRole("button")).toHaveLength(1);
    expect(within(screen.getByTestId("receipt")).queryAllByRole("button")).toHaveLength(0);
    expect(await screen.findByRole("heading", { level: 1, name: "RECEIPT" })).toBeInTheDocument();

    const recorder = recordRequests();
    try {
      await user.click(close);

      // One history entry back: the till the sale was completed from (PRD §8.3).
      await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/sale"));
      expect(recorder.made.filter((request) => !request.startsWith("GET "))).toEqual([]);
      // Nothing about the document changed, so it is not read again either (spec §7).
      expect(recorder.made.filter((request) => request.includes("/receipt"))).toEqual([]);
      expect(receipt.reads).toEqual([RECEIPT_NUMBER]);
    } finally {
      recorder.stop();
    }
  });

  it("goes to the dashboard when the receipt is the session's first entry", async () => {
    const user = userEvent.setup();
    serveReceipt();

    renderApp({ route: `/receipt/${RECEIPT_NUMBER}`, withProbe: true });

    // A refresh, a bookmark or a pasted link is the router's "default" entry: nothing is behind it.
    expect(screen.getByTestId("location")).toHaveTextContent(`/receipt/${RECEIPT_NUMBER}`);
    const close = screen.getByRole("button", { name: "Close" });
    close.focus();
    expect(close).toHaveFocus();
    await user.keyboard("{Enter}");

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/dashboard"));
  });

  it("keeps the way out when the receipt fails to load", async () => {
    const user = userEvent.setup();
    server.use(
      http.get(apiUrl("/sales/999999/receipt"), () =>
        apiRefusal(404, "not_found", "Not found."),
      ),
    );

    renderApp({ route: "/receipt/999999", withProbe: true });

    expect(
      await screen.findByRole("heading", { level: 1, name: "Receipt not found" }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Close" }));

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/dashboard"));
  });
});
