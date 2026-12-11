import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { createQueryClient } from "../api/query";
import { useMoney } from "../money/Money";
import { apiUrl, server } from "../test/msw";
import { useShopSettings } from "./shopSettings";

/**
 * The shell's settings read (frontend.md §5, §6; ADR 0032). Proved at the network boundary with
 * MSW (§9): the hook asks only `GET /api/shop`, hands back exactly the four fields the endpoint
 * answers, and `useMoney` formats with the currency in that same read — one request for both.
 */

/** A screen-shaped probe: the hook's payload and the formatter the money cells share. */
function ShopProbe() {
  const settings = useShopSettings();
  const money = useMoney();
  return (
    <dl>
      <dd data-testid="business-name">{settings.data?.business_name ?? "pending"}</dd>
      <dd data-testid="logo-url">{settings.data?.logo_url ?? "pending"}</dd>
      <dd data-testid="timezone">{settings.data?.timezone ?? "pending"}</dd>
      <dd data-testid="money-currency">{money.currency ?? "pending"}</dd>
      <dd data-testid="formatted">{money.format ? money.format("1234.50") : "pending"}</dd>
    </dl>
  );
}

describe("useShopSettings", () => {
  it("reads GET /api/shop once and exposes the four shell values to the money cells", async () => {
    const paths: string[] = [];
    server.use(
      http.get(apiUrl("/shop"), ({ request }) => {
        paths.push(new URL(request.url).pathname);
        return HttpResponse.json({
          business_name: "Kai's Corner Store",
          logo_url: "/media/logos/logo.png",
          currency: "EUR",
          timezone: "Europe/Berlin",
        });
      }),
    );

    render(
      <QueryClientProvider client={createQueryClient()}>
        <ShopProbe />
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("formatted")).toHaveTextContent("€1,234.50"));
    expect(screen.getByTestId("business-name")).toHaveTextContent("Kai's Corner Store");
    expect(screen.getByTestId("logo-url")).toHaveTextContent("/media/logos/logo.png");
    expect(screen.getByTestId("timezone")).toHaveTextContent("Europe/Berlin");
    expect(screen.getByTestId("money-currency")).toHaveTextContent("EUR");
    // The hook and the money formatter share one resource and one key, so the page reads once.
    expect(paths).toEqual(["/api/shop"]);
  });
});
