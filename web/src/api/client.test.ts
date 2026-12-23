import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { apiRefusal, apiUrl, server } from "../test/msw";
import { ApiError, apiDownload, apiFetch } from "./client";

/**
 * The transport contract of frontend.md §4 and spec/README.md §6, through MSW at the network
 * boundary: one base path, one origin, cookies and CSRF, the envelope as a typed error.
 */
describe("the API client (frontend.md §4)", () => {
  it("reads from /api on the same origin and sends cookies", async () => {
    let seen: Request | undefined;
    server.use(
      http.get(apiUrl("/auth/me"), ({ request }) => {
        seen = request;
        return HttpResponse.json({ id: 1, username: "mary.manager" });
      }),
    );

    await expect(apiFetch("/auth/me")).resolves.toEqual({ id: 1, username: "mary.manager" });

    expect(seen?.url).toBe(apiUrl("/auth/me"));
    expect(seen?.credentials).toBe("same-origin");
    expect(seen?.headers.get("Accept")).toBe("application/json");
    // A safe method carries no CSRF token — sending one would only invite a stale token.
    expect(seen?.headers.get("X-CSRFToken")).toBeNull();
  });

  it("echoes the csrftoken cookie as X-CSRFToken on an unsafe method", async () => {
    document.cookie = "csrftoken=token-123";
    let seen: Request | undefined;
    server.use(
      http.post(apiUrl("/sales"), ({ request }) => {
        seen = request;
        return HttpResponse.json({ ref: "S-000013" }, { status: 201 });
      }),
    );

    await apiFetch("/sales", { method: "POST", body: { qty: "1.000" } });

    expect(seen?.headers.get("X-CSRFToken")).toBe("token-123");
    expect(seen?.headers.get("Content-Type")).toBe("application/json");
    expect(await seen?.json()).toEqual({ qty: "1.000" });
  });

  it("sends an idempotency key verbatim when one is given", async () => {
    let seen: Request | undefined;
    server.use(
      http.post(apiUrl("/sales"), ({ request }) => {
        seen = request;
        return HttpResponse.json({ ok: true });
      }),
    );

    await apiFetch("/sales", { method: "POST", body: {}, idempotencyKey: "4f0b0d2c-key" });

    expect(seen?.headers.get("Idempotency-Key")).toBe("4f0b0d2c-key");
  });

  it("turns the error envelope into an ApiError carrying code, message, fields and path", async () => {
    server.use(
      http.post(apiUrl("/inventory/adjustments"), () =>
        apiRefusal(422, "insufficient_stock", "OIL 5L has 2.000 left.", {
          qty: "Only 2.000 left.",
        }),
      ),
    );

    const failure = await apiFetch("/inventory/adjustments", { method: "POST", body: {} }).catch(
      (error: unknown) => error,
    );

    expect(failure).toBeInstanceOf(ApiError);
    const error = failure as ApiError;
    expect(error.status).toBe(422);
    expect(error.code).toBe("insufficient_stock");
    expect(error.message).toBe("OIL 5L has 2.000 left.");
    expect(error.fields).toEqual({ qty: "Only 2.000 left." });
    expect(error.path).toBe("/inventory/adjustments");
  });

  it("invents no wording of its own when the envelope carries none", async () => {
    server.use(http.get(apiUrl("/x"), () => apiRefusal(403, "forbidden", "")));

    const error = (await apiFetch("/x").catch((failure: unknown) => failure)) as ApiError;

    // The §4 table in `errors.ts` supplies the sentence; the transport only reports the status.
    expect(error.message).toBe("");
    expect(error.code).toBe("forbidden");
  });

  it("returns undefined for 204", async () => {
    server.use(http.delete(apiUrl("/sales/1"), () => new HttpResponse(null, { status: 204 })));

    await expect(apiFetch("/sales/1", { method: "DELETE" })).resolves.toBeUndefined();
  });

  it("names the status of a 200 that is not JSON", async () => {
    server.use(http.get(apiUrl("/receipt/1"), () => new HttpResponse("<html>", { status: 200 })));

    const error = (await apiFetch("/receipt/1").catch((failure: unknown) => failure)) as ApiError;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe("invalid_response");
    expect(error.status).toBe(200);
    expect(error.message).toBe(
      "The server answered 200 with a page instead of JSON — check the server's log.",
    );
  });

  it("names the status of a 500 HTML page", async () => {
    server.use(
      http.post(apiUrl("/auth/sign-in"), () =>
        new HttpResponse(
          "<html><body><h1>500 Internal Server Error</h1></body></html>",
          { status: 500 },
        ),
      ),
    );

    const error = (await apiFetch("/auth/sign-in", { method: "POST", body: {} }).catch(
      (failure: unknown) => failure,
    )) as ApiError;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe("invalid_response");
    expect(error.status).toBe(500);
    expect(error.message).toBe(
      "The server answered 500 with a page instead of JSON — check the server's log.",
    );
  });

  it("reports a request that never reached the server as status 0 and network_error", async () => {
    server.use(http.get(apiUrl("/dashboard"), () => HttpResponse.error()));

    const error = (await apiFetch("/dashboard").catch((failure: unknown) => failure)) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(0);
    expect(error.code).toBe("network_error");
    expect(error.path).toBe("/dashboard");
  });

  it("lets an abort through untouched, because a cancelled request is not a failure", async () => {
    server.use(http.get(apiUrl("/slow"), () => HttpResponse.json({})));

    const controller = new AbortController();
    controller.abort();
    const failure = (await apiFetch("/slow", { signal: controller.signal }).catch(
      (error: unknown) => error,
    )) as DOMException;

    expect(failure).not.toBeInstanceOf(ApiError);
    expect(failure.name).toBe("AbortError");
  });
});

/**
 * frontend.md §7: a protected download is fetched by the app and saved by it, because a plain
 * download link is handed to a download manager that carries no cookie. The helper is `/apiFetch`'s
 * twin — same origin, same session, same refusal — with the body left as bytes.
 */
describe("the download helper (frontend.md §7)", () => {
  it("fetches the file on the same origin with the session and hands back its bytes", async () => {
    let seen: Request | undefined;
    server.use(
      http.get(apiUrl("/close/12/report.pdf"), ({ request }) => {
        seen = request;
        return new HttpResponse(new Uint8Array([37, 80, 68, 70]), {
          headers: {
            "Content-Type": "application/pdf",
            "Content-Disposition": 'inline; filename="close-S-000012.pdf"',
          },
        });
      }),
    );

    const file = await apiDownload("/close/12/report.pdf");

    expect(seen?.url).toBe(apiUrl("/close/12/report.pdf"));
    expect(seen?.credentials).toBe("same-origin");
    expect(seen?.headers.get("Accept")).toBe("application/pdf");
    expect(file).toBeInstanceOf(Blob);
    expect(file.type).toBe("application/pdf");
    expect(file.size).toBe(4);
  });

  it("turns the error envelope into the same ApiError apiFetch throws", async () => {
    server.use(
      http.get(apiUrl("/close/12/report.pdf"), () =>
        apiRefusal(403, "forbidden", "You are not allowed to do that."),
      ),
    );

    const error = (await apiDownload("/close/12/report.pdf").catch(
      (failure: unknown) => failure,
    )) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(403);
    expect(error.code).toBe("forbidden");
    expect(error.message).toBe("You are not allowed to do that.");
    expect(error.path).toBe("/close/12/report.pdf");
  });

  it("names the status of a 500 that came back as a page instead of JSON", async () => {
    server.use(
      http.get(apiUrl("/close/12/report.pdf"), () =>
        new HttpResponse("<html><body>500 Internal Server Error</body></html>", { status: 500 }),
      ),
    );

    const error = (await apiDownload("/close/12/report.pdf").catch(
      (failure: unknown) => failure,
    )) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(500);
    expect(error.code).toBe("invalid_response");
    expect(error.message).toBe(
      "The server answered 500 with a page instead of JSON — check the server's log.",
    );
  });

  it("reports a request that never reached the server as status 0 and network_error", async () => {
    server.use(http.get(apiUrl("/close/12/report.pdf"), () => HttpResponse.error()));

    const error = (await apiDownload("/close/12/report.pdf").catch(
      (failure: unknown) => failure,
    )) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(0);
    expect(error.code).toBe("network_error");
  });
});
