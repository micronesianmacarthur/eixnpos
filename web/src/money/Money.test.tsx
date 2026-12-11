import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { createQueryClient } from "../api/query";
import { apiUrl, server } from "../test/msw";
import { Money } from "./Money";

/**
 * The formatter every screen uses reads its currency from App Settings, once per page load
 * (frontend.md §5, §6). Proved through MSW at the network boundary (§9): two amounts, one request.
 */
describe("<Money /> formats with the shop's currency", () => {
  it("renders an exact 2dp string from the Localisation payload", async () => {
    let calls = 0;
    server.use(
      http.get(apiUrl("/settings/localisation"), () => {
        calls += 1;
        return HttpResponse.json({
          currency: "USD",
          timezone: "Pacific/Pohnpei",
          frozen: false,
          frozen_at: null,
          frozen_reference: null,
          version: 1,
        });
      }),
    );

    render(
      <QueryClientProvider client={createQueryClient()}>
        <span data-testid="ten">
          <Money amount="10.00" />
        </span>
        <span data-testid="big">
          <Money amount="1234.50" />
        </span>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("big")).toHaveTextContent("$1,234.50"));
    expect(screen.getByTestId("ten")).toHaveTextContent("$10.00");
    // One resource, one key, one read — every cell on the page shares it (§6).
    expect(calls).toBe(1);
  });

  it("changes its symbol when App Settings says a different currency", async () => {
    server.use(
      http.get(apiUrl("/settings/localisation"), () =>
        HttpResponse.json({ currency: "EUR", timezone: "Europe/Berlin", version: 1 }),
      ),
    );

    render(
      <QueryClientProvider client={createQueryClient()}>
        <span data-testid="euro">
          <Money amount="1234.50" />
        </span>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("euro")).toHaveTextContent("€1,234.50"));
  });

  it("renders a pending placeholder rather than a symbolless amount", () => {
    render(
      <QueryClientProvider client={createQueryClient()}>
        <Money amount="1234.50" />
      </QueryClientProvider>,
    );

    expect(screen.getByText("…")).toHaveAttribute("aria-busy", "true");
    expect(screen.queryByText("1,234.50")).not.toBeInTheDocument();
  });
});
