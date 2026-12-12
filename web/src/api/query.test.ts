import { describe, expect, it } from "vitest";

import { ApiError } from "./client";
import {
  RESOURCE_POLICY,
  createQueryClient,
  invalidateResources,
  resourceKey,
} from "./query";

/**
 * frontend.md §6: one key per resource, `staleTime: 0` where a session or stock moves under the
 * caller, refetch on focus for the dashboard, and invalidation that reaches filtered reads.
 */
describe("the query layer is wired once (frontend.md §6)", () => {
  it("holds session and stock at staleTime 0", () => {
    expect(RESOURCE_POLICY.session.staleTime).toBe(0);
    expect(RESOURCE_POLICY.stock.staleTime).toBe(0);
    expect(RESOURCE_POLICY.session.retry).toBe(false);
  });

  it("refetches the dashboard on window focus, and only the dashboard", () => {
    expect(RESOURCE_POLICY.dashboard.refetchOnWindowFocus).toBe(true);
    expect(RESOURCE_POLICY.session.refetchOnWindowFocus).toBe(false);
    expect(RESOURCE_POLICY.stock.refetchOnWindowFocus).toBe(false);
  });

  it("polls the dashboard every 60 s while the tab is visible, and nothing else", () => {
    // PRD dashboard §8: the open session's figures move under the screen.
    expect(RESOURCE_POLICY.dashboard.refetchInterval).toBe(60_000);
    expect((RESOURCE_POLICY.session as { refetchInterval?: number }).refetchInterval).toBeUndefined();
    expect((RESOURCE_POLICY.stock as { refetchInterval?: number }).refetchInterval).toBeUndefined();
  });

  it("caches settings for the page load", () => {
    expect(RESOURCE_POLICY.shopSettings.staleTime).toBe(Number.POSITIVE_INFINITY);
  });

  it("has one key per resource, with a read's parameters folded in", () => {
    expect(resourceKey("session")).toEqual(["session"]);
    expect(resourceKey("stock", { q: "oil", page: 2 })).toEqual([
      "stock",
      { q: "oil", page: 2 },
    ]);
  });

  it("invalidates every filtered read of a resource and nothing else", async () => {
    const queryClient = createQueryClient();
    queryClient.setQueryData(["stock", { page: 1 }], { count: 1 });
    queryClient.setQueryData(["stock", { page: 2 }], { count: 2 });
    queryClient.setQueryData(["dashboard"], { as_of: "2026-12-06T14:32:05+11:00" });
    queryClient.setQueryData(["session"], { id: 1 });

    await invalidateResources(queryClient, "stock");

    expect(queryClient.getQueryState(["stock", { page: 1 }])?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(["stock", { page: 2 }])?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(["dashboard"])?.isInvalidated).toBe(false);
    expect(queryClient.getQueryState(["session"])?.isInvalidated).toBe(false);
  });

  it("retries only a request that provably never reached the server", () => {
    const queryClient = createQueryClient();
    const retry = queryClient.getDefaultOptions().queries?.retry as (
      failureCount: number,
      error: unknown,
    ) => boolean;

    expect(retry(0, new ApiError(0, "network_error", ""))).toBe(true);
    expect(retry(1, new ApiError(0, "network_error", ""))).toBe(false);
    // A 5xx may have committed the write: the offline banner asks, the cache does not guess.
    expect(retry(0, new ApiError(500, "server_error", ""))).toBe(false);
    expect(retry(0, new ApiError(401, "unauthenticated", ""))).toBe(false);
  });
});
