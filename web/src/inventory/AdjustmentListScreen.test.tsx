import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { CATEGORY_PAGE } from "../test/inventory";
import { LIST_PAGE, OPEN_EXISTS, openSheet, summary } from "../test/adjustments";
import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, renderApp } from "../test/render";

/**
 * `/inventory/adjustments` — the list, its filters, the start dialog and its 409
 * (inventory-adjustments PRD UI/UX, §1.1, §1.4; spec §6, §8).
 */

let listRequests: URLSearchParams[] = [];
let starts: { body: any; key: string | null }[] = [];

beforeEach(() => {
  listRequests = [];
  starts = [];
  server.use(
    http.get(apiUrl("/adjustments"), ({ request }) => {
      const url = new URL(request.url);
      listRequests.push(url.searchParams);
      return HttpResponse.json(LIST_PAGE);
    }),
    http.get(apiUrl("/categories"), () => HttpResponse.json(CATEGORY_PAGE)),
    http.get(apiUrl("/users"), () =>
      HttpResponse.json({
        count: 2,
        page: 1,
        page_size: 100,
        pages: 1,
        results: [
          { id: 2, display_name: "Mary Manager" },
          { id: 3, display_name: "Carl Cashier" },
        ],
      }),
    ),
  );
});

describe("the stock-count list", () => {
  it("pins the open sheet first and calls it out with Resume", async () => {
    renderApp({ route: "/inventory/adjustments" });

    const open = await screen.findByTestId("count-row-7");
    expect(open).toHaveTextContent("OPEN");
    expect(open).toHaveTextContent("Resume");
    expect(open).toHaveTextContent("2 of 4 counted · 2 not counted");
    expect(open).toHaveTextContent("Nothing");

    const posted = screen.getByTestId("count-row-8");
    expect(posted).toHaveTextContent("ADJ-000004");
    expect(posted).toHaveTextContent("Posted");
    expect(posted).toHaveTextContent("All stocked products");
    expect(posted).toHaveTextContent("Mary Manager");

    // The category a sheet was seeded with is named from the categories read.
    expect(screen.getByTestId("count-row-9")).toHaveTextContent("Category: BEVERAGES");

    // The local server's page is 25 rows, whatever the screen shows.
    expect(listRequests[0]?.get("page_size")).toBe("25");
  });

  it("reads its filters off the URL and sends them to the server", async () => {
    renderApp({
      route: "/inventory/adjustments?state=POSTED&from=2026-12-01&to=2026-12-31&started_by=2&page=2",
    });

    await screen.findByTestId("count-list");
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(0));
    const sent = listRequests.at(-1)!;
    expect(sent.get("state")).toBe("POSTED");
    expect(sent.get("from")).toBe("2026-12-01");
    expect(sent.get("to")).toBe("2026-12-31");
    expect(sent.get("started_by")).toBe("2");
    expect(sent.get("page")).toBe("2");
  });

  it("returns to page 1 when a filter changes", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/inventory/adjustments?page=2" });
    await screen.findByTestId("count-list");

    await user.click(screen.getByRole("combobox", { name: "State" }));
    await user.click(await screen.findByRole("option", { name: "Open" }));

    await waitFor(() => {
      const sent = listRequests.at(-1)!;
      expect(sent.get("state")).toBe("OPEN");
      expect(sent.get("page")).toBeNull();
    });
  });

  it("pages forward without losing the filters", async () => {
    const user = userEvent.setup();
    server.use(
      http.get(apiUrl("/adjustments"), ({ request }) => {
        const url = new URL(request.url);
        listRequests.push(url.searchParams);
        return HttpResponse.json({ ...LIST_PAGE, count: 60, pages: 3 });
      }),
    );
    renderApp({ route: "/inventory/adjustments?state=POSTED" });
    await screen.findByTestId("count-list");

    await user.click(screen.getByTestId("count-page-next"));

    await waitFor(() => {
      const sent = listRequests.at(-1)!;
      expect(sent.get("page")).toBe("2");
      expect(sent.get("state")).toBe("POSTED");
    });
  });

  it("starts a count with the chosen seed and opens the sheet", async () => {
    const user = userEvent.setup();
    server.use(
      http.post(apiUrl("/adjustments"), async ({ request }) => {
        starts.push({ body: await request.json(), key: request.headers.get("Idempotency-Key") });
        return HttpResponse.json(openSheet({ adjustment: summary({ id: 9 }) }), { status: 201 });
      }),
    );
    renderApp({ route: "/inventory/adjustments", withProbe: true });
    await screen.findByTestId("count-list");

    await user.click(screen.getByTestId("start-count"));
    await user.click(screen.getByRole("combobox", { name: "What to count" }));
    await user.click(await screen.findByRole("option", { name: "All stocked products" }));
    await user.type(screen.getByLabelText("Note"), "march count");
    await user.click(screen.getByTestId("start-count-submit"));

    await waitFor(() => expect(starts).toHaveLength(1));
    expect(starts[0]?.body).toEqual({
      scope: { kind: "ALL" },
      default_cause: "COUNT ERROR",
      note: "MARCH COUNT",
    });
    expect(starts[0]?.key).toBeTruthy();
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/inventory/adjustments/9"),
    );
  });

  it("names the open sheet and links it when a second start is refused", async () => {
    const user = userEvent.setup();
    server.use(
      http.post(apiUrl("/adjustments"), () =>
        HttpResponse.json(OPEN_EXISTS, { status: 409 }),
      ),
    );
    renderApp({ route: "/inventory/adjustments" });
    await screen.findByTestId("count-list");

    await user.click(screen.getByTestId("start-count"));
    await user.click(screen.getByTestId("start-count-submit"));

    const conflict = await screen.findByTestId("start-count-conflict");
    expect(conflict).toHaveTextContent("An open stock adjustment already exists");
    expect(conflict).toHaveTextContent("Mary Manager");
    const link = screen.getByRole("link", { name: "Open the count" });
    expect(link).toHaveAttribute("href", "/inventory/adjustments/7");
  });

  it("offers a cashier the list but no start action", async () => {
    renderApp({ route: "/inventory/adjustments", session: { status: "authenticated", user: cashier() } });

    expect(await screen.findByTestId("count-row-7")).toHaveTextContent("Resume");
    expect(screen.queryByTestId("start-count")).not.toBeInTheDocument();
    // The report is a read every role may make (PRD "Users and permissions").
    expect(screen.getByTestId("open-report")).toBeInTheDocument();
  });

  it("shows the server's refusal rather than an empty page when the list fails", async () => {
    server.use(
      http.get(apiUrl("/adjustments"), () =>
        apiRefusal(403, "permission_denied", "You are not allowed to do that."),
      ),
    );
    renderApp({ route: "/inventory/adjustments" });

    expect(await screen.findByRole("alert")).toHaveTextContent("You are not allowed to do that.");
  });
});
