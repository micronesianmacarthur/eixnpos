import { useMemo } from "react";

/**
 * Idempotency keys, one per user intent (frontend.md §4; spec/README.md §6).
 *
 * A key is generated with `crypto.randomUUID()` when the intent starts — the tap that begins
 * "complete this sale", "post this adjustment", "take this payment" — and is held until the intent
 * is over. A retry replays the *same* key, which is what lets the server answer with the stored
 * result instead of performing the operation twice. A new intent gets a new key, always.
 *
 * The key is minted in an event handler (`key()` is called from the submit path), never during
 * render: React may render a component twice without committing, and a key allocated mid-render
 * would be a key for an intent nobody started.
 */

/**
 * `<app>.<operation>`, the scopes frontend.md §4 names: `sales.complete`,
 * `inventory.adjustment`, `customers.payment`. The server derives the scope from the endpoint;
 * this string documents the intent and lets a test say which one it is holding.
 */
export type IntentScope = string;

/**
 * A fresh UUID. The one place the key is generated, so a retry can never mint another.
 *
 * `crypto.randomUUID` exists only in a **secure context**; v1 is served over plain HTTP on the
 * shop's private network (ADR 0027), where a browser at `http://<shop-host>/` has no
 * `randomUUID`. `crypto.getRandomValues` has no such restriction, so it builds the same v4-shaped
 * UUID there. One generator, one format, every device.
 */
export function newIntentKey(): string {
  const webCrypto = globalThis.crypto;
  if (typeof webCrypto?.randomUUID === "function") {
    return webCrypto.randomUUID();
  }
  const bytes = webCrypto.getRandomValues(new Uint8Array(16));
  // RFC 4122 v4: version nibble 4, variant bits 10xx.
  bytes[6] = (bytes[6]! & 0x0f) | 0x40;
  bytes[8] = (bytes[8]! & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

/**
 * One user intent and the key that names it.
 *
 * ```ts
 * const intent = useIntentKey("sales.complete");
 * const mutation = useMutation({
 *   mutationFn: (sale) =>
 *     apiFetch("/sales", { method: "POST", body: sale, idempotencyKey: intent.key() }),
 *   onSuccess: () => intent.end(),
 * });
 * ```
 *
 * `mutationFn` runs again on every retry; `key()` answers with the same value each time because
 * the intent has not ended. `end()` is called when the intent is finished or abandoned, so the
 * next submission is a new intent with a new key.
 */
export class IntentKey {
  readonly scope: IntentScope;
  private current: string | null = null;

  constructor(scope: IntentScope) {
    this.scope = scope;
  }

  /** The key for this intent: generated on first use, reused by every retry. */
  key(): string {
    this.current ??= newIntentKey();
    return this.current;
  }

  /** The key if this intent has started, otherwise `null` — for a Retry that must not mint one. */
  get open(): string | null {
    return this.current;
  }

  /** Ends the intent: the next `key()` is a new intent and gets a new key. */
  end(): void {
    this.current = null;
  }
}

/** One `IntentKey` per mounted screen, re-created only if the scope itself changes. */
export function useIntentKey(scope: IntentScope): IntentKey {
  return useMemo(() => new IntentKey(scope), [scope]);
}
