import { QueryClientProvider, useMutation } from "@tanstack/react-query";
import TextField from "@mui/material/TextField";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { manager, renderLiveApp } from "../test/render";
import { ApiError, apiFetch } from "./client";
import { ErrorPanel } from "./ErrorPanel";
import { inputErrorProps, presentApiError, ruleForStatus } from "./errors";
import { createQueryClient, useResourceQuery } from "./query";
import { useSession } from "../auth/AuthProvider";

/**
 * frontend.md §4's error table, proved twice: once as the mapping itself, and once through MSW so
 * the client, the mapping and the panel are exercised together (frontend.md §9).
 */

describe("the §4 table as one mapping", () => {
  it.each([
    [401, "login"],
    [403, "inline"],
    [404, "empty"],
    [409, "conflict"],
    [422, "fields"],
    [400, "fields"],
    [429, "inline"],
    [0, "offline"],
    [500, "offline"],
    [503, "offline"],
  ])("%i renders the %s surface", (status, surface) => {
    expect(ruleForStatus(status).surface).toBe(surface);
  });

  it("keeps the server's message and fields, and offers only the actions §4 names", () => {
    const conflict = presentApiError(
      new ApiError(409, "state_changed", "OIL 5L changed since you loaded it.", undefined, "/inventory"),
    );
    expect(conflict.message).toBe("OIL 5L changed since you loaded it.");
    expect(conflict.refreshable).toBe(true);
    expect(conflict.retryable).toBe(false);

    const offline = presentApiError(new ApiError(0, "network_error", ""));
    expect(offline.message).toBe("Can't reach the server. Check the connection and try again.");
    expect(offline.retryable).toBe(true);
    expect(offline.refreshable).toBe(false);
  });

  it("binds only the fields the server named, and only for a validation refusal", () => {
    const invalid = presentApiError(
      new ApiError(422, "invalid", "Fix the quantity.", { qty: "Only 2.000 left." }),
    );
    expect(inputErrorProps(invalid, "qty")).toEqual({ error: true, helperText: "Only 2.000 left." });
    expect(inputErrorProps(invalid, "reason")).toEqual({ error: false });

    const refused = presentApiError(new ApiError(403, "forbidden", ""));
    expect(inputErrorProps(refused, "qty")).toEqual({ error: false });
  });

  it("treats a thrown defect as an inline failure, not an empty state or a retry", () => {
    const presented = presentApiError(new TypeError("cannot read properties of undefined"));
    expect(presented.surface).toBe("inline");
    expect(presented.retryable).toBe(false);
  });
});

/**
 * A form-shaped probe: one text input, one submit, the panel below it. It is deliberately built
 * the way a screen will be — the panel renders the refusal and the input binds the field errors —
 * so the rows are proved against the seam a screen actually uses.
 */
function RefusalProbe({ path, onRefresh }: { path: string; onRefresh?: () => void }) {
  const [qty, setQty] = useState("");
  const mutation = useMutation({
    mutationFn: () => apiFetch(path, { method: "POST", body: { qty } }),
  });
  const presented = mutation.error ? presentApiError(mutation.error) : null;
  const qtyProps = presented ? inputErrorProps(presented, "qty") : { error: false };

  return (
    <div>
      <TextField label="Quantity" value={qty} onChange={(event) => setQty(event.target.value)} {...qtyProps} />
      <button type="button" onClick={() => mutation.mutate()}>
        Submit
      </button>
      <p data-testid="outcome">{mutation.isSuccess ? "Saved" : ""}</p>
      <ErrorPanel
        error={mutation.error}
        onRetry={() => mutation.mutate()}
        onRefresh={onRefresh}
        emptyState={<p>No stock counts yet.</p>}
      />
    </div>
  );
}

function renderProbe(props: { path: string; onRefresh?: () => void }) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <RefusalProbe {...props} />
    </QueryClientProvider>,
  );
}

describe("the §4 table through MSW", () => {
  it("403: refuses inline, in the table's words even when the server sends none", async () => {
    server.use(http.post(apiUrl("/inventory/adjustments"), () => apiRefusal(403, "forbidden", "")));
    renderProbe({ path: "/inventory/adjustments" });

    await userEvent.click(screen.getByRole("button", { name: "Submit" }));

    expect(await screen.findByText("You are not allowed to do that.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Refresh" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("404: renders the screen's empty state, not a refusal banner", async () => {
    server.use(
      http.post(apiUrl("/inventory/adjustments/9"), () => apiRefusal(404, "not_found", "No such count.")),
    );
    renderProbe({ path: "/inventory/adjustments/9" });

    await userEvent.click(screen.getByRole("button", { name: "Submit" }));

    expect(await screen.findByText("No stock counts yet.")).toBeInTheDocument();
    expect(screen.queryByText("No such count.")).not.toBeInTheDocument();
  });

  it("409: names what changed and offers Refresh", async () => {
    const onRefresh = vi.fn();
    server.use(
      http.post(apiUrl("/inventory/adjustments"), () =>
        apiRefusal(409, "state_changed", "OIL 5L changed since you loaded it."),
      ),
    );
    renderProbe({ path: "/inventory/adjustments", onRefresh });

    await userEvent.click(screen.getByRole("button", { name: "Submit" }));

    expect(await screen.findByText("OIL 5L changed since you loaded it.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it("422: binds the field errors to their inputs and keeps what the operator typed", async () => {
    server.use(
      http.post(apiUrl("/inventory/adjustments"), () =>
        apiRefusal(422, "insufficient_stock", "OIL 5L has 2.000 left.", { qty: "Only 2.000 left." }),
      ),
    );
    renderProbe({ path: "/inventory/adjustments" });

    await userEvent.type(screen.getByLabelText("Quantity"), "5");
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));

    expect(await screen.findByText("OIL 5L has 2.000 left.")).toBeInTheDocument();
    expect(screen.getByText("Only 2.000 left.")).toBeInTheDocument();
    // The rest of the form keeps its state: nothing was rebuilt to show the refusal.
    expect(screen.getByLabelText("Quantity")).toHaveValue("5");
  });

  it("5xx: raises the offline banner and its Retry actually re-runs the request", async () => {
    let attempts = 0;
    server.use(
      http.post(apiUrl("/inventory/adjustments"), () => {
        attempts += 1;
        return attempts === 1
          ? apiRefusal(500, "server_error", "")
          : HttpResponse.json({ ref: "A-000004" }, { status: 201 });
      }),
    );
    renderProbe({ path: "/inventory/adjustments" });

    await userEvent.click(screen.getByRole("button", { name: "Submit" }));

    expect(
      await screen.findByText("The server could not complete the request."),
    ).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => expect(screen.getByTestId("outcome")).toHaveTextContent("Saved"));
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("network: raises the same banner, and a Retry that reaches the server succeeds", async () => {
    let attempts = 0;
    server.use(
      http.post(apiUrl("/inventory/adjustments"), () => {
        attempts += 1;
        // The client retries a request that never reached the server once, on its own. Both of
        // those attempts fail here; the operator's Retry is the third.
        return attempts <= 2
          ? HttpResponse.error()
          : HttpResponse.json({ ref: "A-000005" }, { status: 201 });
      }),
    );
    renderProbe({ path: "/inventory/adjustments" });

    await userEvent.click(screen.getByRole("button", { name: "Submit" }));

    // The client's own retry of a request that never landed runs first, on Query's retry delay.
    expect(
      await screen.findByText(
        "Can't reach the server. Check the connection and try again.",
        {},
        { timeout: 3000 },
      ),
    ).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => expect(screen.getByTestId("outcome")).toHaveTextContent("Saved"));
    expect(attempts).toBe(3);
  });
});

/** A read that only fires once the shell knows who the caller is, plus the session's own state. */
function StockProbe() {
  const session = useSession();
  const query = useResourceQuery("stock", () => apiFetch<{ count: number }>("/stock"), undefined, {
    enabled: session.status === "authenticated",
  });
  return <p data-testid="stock">{query.data ? String(query.data.count) : "—"}</p>;
}

function SessionProbe() {
  const session = useSession();
  if (session.status !== "anonymous") {
    return <p data-testid="session">{session.status}</p>;
  }
  return <p data-testid="session">{session.expired ? "expired" : "anonymous"}</p>;
}

describe("the 401 row through the app", () => {
  it("returns to /login?returnTo=, marks the session expired, and drops the other cache", async () => {
    let meCalls = 0;
    server.use(
      http.get(apiUrl("/auth/me"), () => {
        meCalls += 1;
        return meCalls === 1
          ? HttpResponse.json(manager())
          : apiRefusal(401, "unauthenticated", "Your session has ended.");
      }),
      http.get(apiUrl("/stock"), () => apiRefusal(401, "unauthenticated", "Your session has ended.")),
    );

    const { queryClient } = renderLiveApp({
      route: "/dashboard",
      children: (
        <>
          <StockProbe />
          <SessionProbe />
        </>
      ),
    });
    // Seeded before any response lands: business data cached under the session that is about to end.
    queryClient.setQueryData(["stock", { seeded: true }], { count: 9 });

    await waitFor(
      () => expect(screen.getByTestId("location")).toHaveTextContent("/login?returnTo=%2Fdashboard"),
      { timeout: 3000 },
    );
    // The sign-in card says why the caller is back: the session ended, not a wrong password.
    expect(
      await screen.findByText("Your session has ended. Sign in again."),
    ).toBeInTheDocument();
    expect(screen.getByTestId("session")).toHaveTextContent("expired");
    // The session was re-read (that is how the shell learned it was anonymous) …
    expect(meCalls).toBeGreaterThanOrEqual(2);
    // … and nothing fetched under the old session survived into the next one (frontend.md §3, F7).
    expect(queryClient.getQueryData(["stock", { seeded: true }])).toBeUndefined();
  });
});
