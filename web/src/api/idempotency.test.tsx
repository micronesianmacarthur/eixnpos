import { QueryClientProvider, useMutation } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { apiUrl, server } from "../test/msw";
import { apiFetch } from "./client";
import { ErrorPanel } from "./ErrorPanel";
import { createQueryClient } from "./query";
import { IntentKey, newIntentKey, useIntentKey } from "./idempotency";

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

describe("idempotency keys (frontend.md §4)", () => {
  it("mints a v4 UUID once per intent and keeps it until the intent ends", () => {
    const intent = new IntentKey("sales.complete");

    expect(intent.open).toBeNull();
    const first = intent.key();
    expect(first).toMatch(UUID_V4);
    expect(intent.key()).toBe(first);
    expect(intent.open).toBe(first);

    intent.end();
    expect(intent.open).toBeNull();
    const second = intent.key();
    expect(second).toMatch(UUID_V4);
    expect(second).not.toBe(first);
  });

  it("generates a v4 UUID even where crypto.randomUUID is absent (plain HTTP, ADR 0027)", () => {
    const cryptoObject = globalThis.crypto as Crypto & { randomUUID?: () => string };
    const original = cryptoObject.randomUUID;
    Object.defineProperty(cryptoObject, "randomUUID", { configurable: true, value: undefined });
    try {
      const first = newIntentKey();
      const second = newIntentKey();
      expect(first).toMatch(UUID_V4);
      expect(second).toMatch(UUID_V4);
      expect(first).not.toBe(second);
    } finally {
      Object.defineProperty(cryptoObject, "randomUUID", { configurable: true, value: original });
    }
  });
});

/** A submit with a Retry action — the shape a screen's mutation takes. */
function IntentProbe({ seen }: { seen: string[] }) {
  const intent = useIntentKey("sales.complete");
  const mutation = useMutation({
    mutationFn: () =>
      apiFetch("/sales", { method: "POST", body: { total: "1.00" }, idempotencyKey: intent.key() }),
    onSuccess: () => intent.end(),
  });

  return (
    <div>
      <button type="button" onClick={() => mutation.mutate()}>
        Submit
      </button>
      <p data-testid="outcome">{mutation.isSuccess ? "Saved" : ""}</p>
      <ErrorPanel error={mutation.error} onRetry={() => mutation.mutate()} />
      <p data-testid="keys">{seen.join(",")}</p>
    </div>
  );
}

describe("the key survives a retry and changes on a new intent, through MSW", () => {
  it("replays the same Idempotency-Key on Retry, and mints a new one after the intent ends", async () => {
    const seen: string[] = [];
    server.use(
      http.post(apiUrl("/sales"), ({ request }) => {
        seen.push(request.headers.get("Idempotency-Key") ?? "");
        // The first attempt fails; the operator's Retry replays the same intent.
        return seen.length === 1
          ? HttpResponse.json({ error: { code: "server_error", message: "" } }, { status: 500 })
          : HttpResponse.json({ ref: "S-000013" }, { status: 201 });
      }),
    );

    render(
      <QueryClientProvider client={createQueryClient()}>
        <IntentProbe seen={seen} />
      </QueryClientProvider>,
    );

    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.getByTestId("outcome")).toHaveTextContent("Saved"));

    expect(seen).toHaveLength(2);
    expect(seen[0]).toMatch(UUID_V4);
    // The retry replayed the key; it did not mint another.
    expect(seen[1]).toBe(seen[0]);

    // The intent ended on success: the next submission is a new intent with a new key.
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(seen).toHaveLength(3));
    expect(seen[2]).toMatch(UUID_V4);
    expect(seen[2]).not.toBe(seen[0]);
  });
});
