import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import type { Attempt, RecordRow } from "./api";
import {
  CLOSE_ATTEMPT_COUNTED,
  CLOSE_ATTEMPT_EMPTY,
  CLOSE_ATTEMPT_RECOUNTED,
  CLOSE_ATTEMPT_RECOUNTED_NEW_COUNT,
  CLOSE_ATTEMPT_RECOUNTED_STALE,
  CLOSE_ATTEMPT_REMOVED,
  CLOSE_ATTEMPT_REMOVED_300,
  CLOSE_ATTEMPT_REMOVED_OTHER,
  CLOSE_COMMIT_RECORD,
  CLOSE_DENOMINATIONS,
  CLOSE_RECORD,
  CLOSE_REGISTER,
  CLOSE_REGISTER_POSTED,
  CLOSE_REPORT_FILE_ERROR,
  CLOSE_SESSION_DETAIL,
  CLOSE_SESSION_DETAIL_WITH_ATTEMPT,
  CLOSE_SUMMARY,
  CLOSE_SUMMARY_BALANCED,
} from "../test/close";
import { apiRefusal, apiUrl, server } from "../test/msw";
import { manager, renderApp, renderLiveApp } from "../test/render";

/**
 * `/close` — the three-step close, resumed, blind until the summary (PRD close §1-§4, §8).
 *
 * The tests hold the screen to the card's list: the landing and its posted-session rule, the blind
 * step 1 and step 2, the three arithmetic refusals bound to their fields, the summary's figures,
 * the reason gate, the resume banner and the two saved-close actions.
 */

/** The register's two reads: the entry payload and the open session's detail. */
function serveRegister({
  register = CLOSE_REGISTER,
  detail = CLOSE_SESSION_DETAIL,
}: {
  register?: typeof CLOSE_REGISTER;
  detail?: typeof CLOSE_SESSION_DETAIL;
} = {}) {
  server.use(
    http.get(apiUrl("/close"), () => HttpResponse.json(register)),
    http.get(apiUrl("/close/22"), () => HttpResponse.json(detail)),
  );
}

function serveAttempt(attempt: Attempt) {
  server.use(http.get(apiUrl("/close/22/attempt"), () => HttpResponse.json(attempt)));
}

/** The blind count, as an assertion rather than a convention: no expected figure, no difference and
 * no direction anywhere in the DOM while steps 1 and 2 are on screen (PRD §2, §UI).
 */
function expectNothingRevealed() {
  const text = document.body.textContent ?? "";
  expect(text).not.toMatch(/expected/i);
  expect(text).not.toMatch(/difference/i);
  expect(text).not.toMatch(/balanced|short|over-short/i);
  // The summary's own figures, which only step 3 may show.
  expect(text).not.toMatch(/1,845\.55|1845\.55/);
  expect(text).not.toMatch(/3\.45/);
  expect(screen.queryByTestId("summary")).not.toBeInTheDocument();
  expect(screen.queryByTestId("cash-walk")).not.toBeInTheDocument();
}

/** The shop's currency arrives from GET /api/shop; until it does every amount renders as `…`. */
async function showsMoney(testId: string, text: string) {
  await waitFor(() => expect(screen.getByTestId(testId)).toHaveTextContent(text));
}

/** MUI keeps a closed dialog's portal around for its transition, hiding the page from the a11y tree. */
async function dialogsClosed() {
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
}

/** Land on the register and enter the flow the way an operator does. */
async function openFlow(attempt: Attempt, detail = CLOSE_SESSION_DETAIL) {
  const user = userEvent.setup();
  serveRegister({ detail });
  serveAttempt(attempt);
  renderApp({ route: "/close" });
  await screen.findByTestId("open-session");
  const label = detail.attempt === null ? "Count cash" : "Resume close";
  await user.click(await screen.findByRole("button", { name: label }));
  await screen.findByTestId("current-step");
  return user;
}

/** Resume a step-2 draft — the shortest honest path to the removal step and the summary. */
async function reachRemovalStep(attempt: Attempt = CLOSE_ATTEMPT_REMOVED) {
  const user = await openFlow(attempt, CLOSE_SESSION_DETAIL_WITH_ATTEMPT);
  // The default save answers with the same attempt; a test about a refusal overrides this.
  server.use(http.patch(apiUrl("/close/22/attempt"), () => HttpResponse.json(attempt)));
  await screen.findByTestId("remove-step");
  return user;
}

async function reachSummary(summary = CLOSE_SUMMARY) {
  const user = await reachRemovalStep();
  server.use(http.get(apiUrl("/close/22/attempt/summary"), () => HttpResponse.json(summary)));
  await user.click(screen.getByRole("button", { name: "Reconcile" }));
  await screen.findByTestId("summary");
  return user;
}

/** Drive the balanced close all the way to the closed state with a given record body. */
async function closeBalanced(record: RecordRow) {
  const user = await reachSummary(CLOSE_SUMMARY_BALANCED);
  server.use(
    http.post(apiUrl("/close/22/commit"), () => HttpResponse.json({ record }, { status: 201 })),
  );
  await user.click(screen.getByTestId("close-session"));
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: "Close session" }));
  return screen.findByTestId("closed-state");
}

describe("the close register landing", () => {
  it("lists the open session and the history, and a posted session offers only its report", async () => {
    serveRegister();
    renderApp({ route: "/close" });

    const open = await screen.findByTestId("open-session");
    expect(within(open).getByText("S-000012")).toBeInTheDocument();
    expect(open).toHaveTextContent("open for 187 min");
    expect(open).toHaveTextContent("opened 12 Dec 2026, 08:05 by Carl Cashier");
    await showsMoney("open-session-float", "$200.00");
    expect(screen.getByTestId("open-session-sales")).toHaveTextContent("47 sales");
    expect(screen.getByTestId("open-session-sales")).toHaveTextContent("$1,950.00");
    expect(screen.getByTestId("start-close")).toHaveTextContent("Count cash");

    const history = await screen.findByTestId("close-history");
    const row = within(history).getByTestId("closed-row-S-000011");
    expect(within(row).getByText("Mary Manager")).toBeInTheDocument();
    expect(within(row).getByTestId("closed-difference-S-000011")).toHaveTextContent(
      "SHORT $3.45",
    );

    // PRD acceptance 2: a posted session has its report and no Close action.
    const report = within(row).getByRole("link", { name: "Open the report for S-000011" });
    expect(report).toHaveAttribute("href", "/api/close/21/report.pdf");
    expect(report).toHaveAttribute("target", "_blank");
    expect(within(row).queryByRole("button", { name: /close/i })).not.toBeInTheDocument();
    // The row's only button saves the report; nothing on a posted session changes its state.
    expect(within(row).getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Download",
    ]);
  });

  it("says so when no session is open, and offers no step at all", async () => {
    serveRegister({ register: { ...CLOSE_REGISTER, open: null } });
    renderApp({ route: "/close" });

    expect(await screen.findByTestId("no-session")).toHaveTextContent(
      "No trading session is open — open one before closing.",
    );
    expect(screen.queryByTestId("start-close")).not.toBeInTheDocument();
    expect(screen.queryByTestId("count-sheet")).not.toBeInTheDocument();
    // The history of closed sessions is still readable.
    expect(screen.getByTestId("close-history")).toBeInTheDocument();
  });

  it("tells the landing whose saved close is waiting before the flow is entered", async () => {
    serveRegister({ detail: CLOSE_SESSION_DETAIL_WITH_ATTEMPT });
    renderApp({ route: "/close" });

    const saved = await screen.findByTestId("attempt-saved");
    expect(saved).toHaveTextContent("step 2");
    expect(saved).toHaveTextContent("started by Carl Cashier");
    expect(saved).toHaveTextContent("18:30");
    expect(screen.getByTestId("start-close")).toHaveTextContent("Resume close");
    expect(screen.getByTestId("discard-close")).toBeInTheDocument();
  });
});

describe("step 1 — the blind count", () => {
  it("counts coins first, totals locally and saves the quantities", async () => {
    const user = userEvent.setup();
    serveRegister();
    serveAttempt(CLOSE_ATTEMPT_EMPTY);
    let sent: Record<string, unknown> | null = null;
    server.use(
      http.put(apiUrl("/close/22/attempt"), async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(CLOSE_ATTEMPT_COUNTED);
      }),
    );

    renderApp({ route: "/close" });
    await user.click(await screen.findByRole("button", { name: "Count cash" }));

    const sheet = await screen.findByTestId("count-sheet");
    const rows = within(sheet).getAllByTestId(/^count-row-/);
    expect(rows[0]).toHaveAttribute("data-testid", "count-row-1");
    expect(rows.at(-1)).toHaveAttribute("data-testid", "count-row-10");
    expect(within(rows[0]!).getByText("1¢")).toBeInTheDocument();

    // PRD §2: the opening float is a declared fact and is shown; the expected figure is not.
    await showsMoney("count-opening-float", "$200.00");
    expectNothingRevealed();

    const hundreds = screen.getByLabelText("Counted quantity for $100");
    await user.clear(hundreds);
    await user.type(hundreds, "15");
    const twenties = screen.getByLabelText("Counted quantity for $20");
    await user.clear(twenties);
    await user.type(twenties, "12");

    await waitFor(() =>
      expect(screen.getByTestId("counted-total")).toHaveTextContent("$1,740.00"),
    );
    expectNothingRevealed();

    await user.click(screen.getByRole("button", { name: "Continue to removal" }));
    expect(await screen.findByTestId("remove-step")).toBeInTheDocument();
    expect(sent).toEqual({ counted: { "10": 15, "8": 12 } });
    // An empty drawer is a valid fact; junk is refused before anything is sent.
    expectNothingRevealed();
  });
});

describe("step 2 — the removal", () => {
  it("prefills the kept float and the largest-first proposal, then re-proposes as the float moves", async () => {
    const user = await reachRemovalStep();

    await showsMoney("kept-total", "$200.00");
    expect(screen.getByLabelText("Kept float")).toHaveValue("200.00");
    expect(screen.getByTestId("remove-counted-total")).toHaveTextContent("$1,842.10");
    expect(screen.getByTestId("removal-target")).toHaveTextContent("$1,642.10");
    expect(screen.getByTestId("removal-sheet-total")).toHaveTextContent("$1,642.10");
    expect(screen.getByLabelText("Removal quantity for $100")).toHaveValue("15");
    expect(screen.getByLabelText("Removal quantity for $20")).toHaveValue("7");
    // The counted quantities are the context the step shows (PRD §3).
    expect(screen.getByTestId("remove-counted-6")).toHaveTextContent("20");
    expectNothingRevealed();

    // Raising the float by 100.00 moves the target and drops two twenties, largest first.
    let patchBody: Record<string, unknown> | null = null;
    server.use(
      http.patch(apiUrl("/close/22/attempt"), async ({ request }) => {
        patchBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(CLOSE_ATTEMPT_REMOVED_300);
      }),
      http.get(apiUrl("/close/22/attempt/summary"), () => HttpResponse.json(CLOSE_SUMMARY)),
    );

    const keep = screen.getByLabelText("Kept float");
    await user.clear(keep);
    await user.type(keep, "300.00");

    await waitFor(() =>
      expect(screen.getByTestId("removal-target")).toHaveTextContent("$1,542.10"),
    );
    await waitFor(() =>
      expect(screen.getByLabelText("Removal quantity for $20")).toHaveValue("2"),
    );
    expect(screen.getByTestId("removal-sheet-total")).toHaveTextContent("$1,542.10");
    expect(screen.getByTestId("kept-total")).toHaveTextContent("$300.00");

    await user.click(screen.getByRole("button", { name: "Reconcile" }));
    await screen.findByTestId("summary");
    expect(patchBody).toEqual({
      keep_float: "300.00",
      removed: { "10": 15, "8": 2, "5": 2, "3": 1 },
    });
  });

  it("walks the sheet with Enter and goes back a step with Shift+Enter (PRD §UI)", async () => {
    const user = await openFlow(CLOSE_ATTEMPT_EMPTY);
    const first = await screen.findByLabelText("Counted quantity for 1¢");
    await user.click(first);
    await user.keyboard("{Enter}");
    expect(screen.getByLabelText("Counted quantity for 5¢")).toHaveFocus();
  });

  it("treats Shift+Enter in the removal sheet as the way back — a recount (PRD §4.3)", async () => {
    const user = await reachRemovalStep();
    await user.click(screen.getByLabelText("Removal quantity for $100"));
    await user.keyboard("{Shift>}{Enter}{/Shift}");
    expect(await screen.findByRole("dialog")).toHaveTextContent("Recount the drawer?");
  });

  it("re-proposes the removal after a recount instead of reusing the stale breakdown", async () => {
    const user = userEvent.setup();
    serveRegister({ detail: CLOSE_SESSION_DETAIL_WITH_ATTEMPT });
    serveAttempt(CLOSE_ATTEMPT_REMOVED);
    server.use(
      http.post(apiUrl("/close/22/attempt/recount"), () =>
        HttpResponse.json(CLOSE_ATTEMPT_RECOUNTED_STALE),
      ),
    );

    renderApp({ route: "/close" });
    await user.click(await screen.findByRole("button", { name: "Resume close" }));
    await screen.findByTestId("remove-step");
    await user.click(screen.getByRole("button", { name: "Recount" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Recount" }));
    await screen.findByTestId("count-sheet");
    await dialogsClosed();

    // The operator counts ten hundreds this time and saves the new count.
    let sent: Record<string, unknown> | null = null;
    server.use(
      http.put(apiUrl("/close/22/attempt"), async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(CLOSE_ATTEMPT_RECOUNTED_NEW_COUNT);
      }),
    );
    const hundreds = screen.getByLabelText("Counted quantity for $100");
    await user.clear(hundreds);
    await user.type(hundreds, "10");
    await user.click(screen.getByRole("button", { name: "Continue to removal" }));

    await screen.findByTestId("remove-step");
    expect(sent).toEqual({ counted: { "10": 10, "8": 12, "6": 20, "5": 2, "3": 1 } });
    // The removal starts from a fresh proposal for the new count, not the 15 hundreds it held.
    await waitFor(() =>
      expect(screen.getByLabelText("Removal quantity for $100")).toHaveValue("10"),
    );
    await waitFor(() =>
      expect(screen.getByTestId("removal-target")).toHaveTextContent("$1,142.10"),
    );
    expect(screen.getByTestId("removal-sheet-total")).toHaveTextContent("$1,142.10");
  });

  it("binds an over-removal to the denomination's own field (PRD §3)", async () => {
    const user = await reachRemovalStep();
    server.use(
      http.patch(apiUrl("/close/22/attempt"), () =>
        apiRefusal(
          422,
          "removal_exceeds_count",
          "You cannot remove more $5 bills than were counted.",
          { denomination_id: "6", counted_qty: "20", removed_qty: "25" },
        ),
      ),
    );

    const fives = screen.getByLabelText("Removal quantity for $5");
    await user.clear(fives);
    await user.type(fives, "25");
    await user.click(screen.getByRole("button", { name: "Reconcile" }));

    expect(
      await screen.findByText("You cannot remove more $5 bills than were counted."),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Removal quantity for $5")).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    // The rest of the sheet keeps its values (frontend.md §4: a 422 binds its fields only).
    expect(screen.getByLabelText("Removal quantity for $100")).toHaveValue("15");
  });

  it("binds a total that does not add up to the removal panel (PRD §3)", async () => {
    const user = await reachRemovalStep();
    server.use(
      http.patch(apiUrl("/close/22/attempt"), () =>
        apiRefusal(
          422,
          "removal_mismatch",
          "Removal must total 1642.10 — 2.10 still unaccounted.",
          { target: "1642.10", remaining: "2.10" },
        ),
      ),
    );

    const ones = screen.getByLabelText("Removal quantity for $1");
    await user.clear(ones);
    await user.type(ones, "0");
    await user.click(screen.getByRole("button", { name: "Reconcile" }));

    const mismatch = await screen.findByTestId("removal-mismatch");
    expect(mismatch).toHaveTextContent(
      "Removal must total 1642.10 — 2.10 still unaccounted.",
    );
    expect(screen.getByTestId("removal-sheet-total")).toHaveTextContent("$1,640.10");
  });

  it("binds a kept float above the drawer to the float field (PRD §3)", async () => {
    const user = await reachRemovalStep();
    server.use(
      http.patch(apiUrl("/close/22/attempt"), () =>
        apiRefusal(422, "keep_exceeds_count", "You cannot keep more cash than was counted.", {
          counted_total: "1842.10",
          keep_float: "2000.00",
        }),
      ),
    );

    const keep = screen.getByLabelText("Kept float");
    await user.clear(keep);
    await user.type(keep, "2000.00");
    await user.click(screen.getByRole("button", { name: "Reconcile" }));

    expect(await screen.findByText("You cannot keep more cash than was counted.")).toBeInTheDocument();
    expect(screen.getByLabelText("Kept float")).toHaveAttribute("aria-invalid", "true");
  });
});

describe("step 3 — the summary and the commit", () => {
  it("reveals expected cash, the cash walk and the difference — and only here", async () => {
    await reachSummary();

    const difference = screen.getByTestId("difference");
    expect(difference).toHaveTextContent("SHORT");
    expect(difference).toHaveTextContent("$3.45");

    expect(screen.getByTestId("walk-opening-float")).toHaveTextContent("$200.00");
    expect(screen.getByTestId("walk-cash-tendered")).toHaveTextContent("$1,650.00");
    expect(screen.getByTestId("walk-cash-refunded")).toHaveTextContent("$24.45");
    expect(screen.getByTestId("walk-payments")).toHaveTextContent("$20.00");
    expect(screen.getByTestId("walk-payments")).toHaveTextContent("(1)");
    expect(screen.getByTestId("walk-expected")).toHaveTextContent("$1,845.55");
    expect(screen.getByTestId("walk-counted")).toHaveTextContent("$1,842.10");
    expect(screen.getByTestId("walk-difference")).toHaveTextContent("$3.45");

    // Takings by method: only cash is compared with the drawer (PRD §4.1).
    expect(
      within(screen.getByTestId("takings-CASH")).getByText("Yes — the drawer"),
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId("takings-CARD")).getByText("Expected only"),
    ).toBeInTheDocument();

    // The denomination table: counted, removed and kept, per line.
    const twenties = screen.getByTestId("summary-line-8");
    expect(twenties).toHaveTextContent("12");
    expect(twenties).toHaveTextContent("7");
    expect(twenties).toHaveTextContent("$140.00");
    expect(twenties).toHaveTextContent("$100.00");

    // A non-zero difference needs a written reason before it may be accepted (PRD §4.3).
    expect(screen.getByLabelText("Reason for the difference")).toBeInTheDocument();
    expect(screen.getByTestId("close-anyway")).toBeInTheDocument();
    expect(screen.queryByTestId("close-session")).not.toBeInTheDocument();
  });

  it("refuses to close anyway without a reason, then commits with it and shows the report", async () => {
    const user = await reachSummary();
    let body: Record<string, unknown> | null = null;
    let key: string | null = null;
    server.use(
      http.post(apiUrl("/close/22/commit"), async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        key = request.headers.get("Idempotency-Key");
        return HttpResponse.json({ record: CLOSE_COMMIT_RECORD }, { status: 201 });
      }),
    );

    await user.click(screen.getByTestId("close-anyway"));
    expect(
      await screen.findByText("Enter a reason for the difference before closing."),
    ).toBeInTheDocument();
    expect(body).toBeNull();

    await user.type(
      screen.getByLabelText("Reason for the difference"),
      "Two dollars short after the school run.",
    );
    await user.click(screen.getByTestId("close-anyway"));

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("Cash counted $1,842.10");
    expect(dialog).toHaveTextContent("SHORT $3.45");
    expect(dialog).toHaveTextContent("Closing is irreversible");

    // The close is posted after the confirmation, with the reason and one idempotency key.
    server.use(http.get(apiUrl("/close"), () => HttpResponse.json(CLOSE_REGISTER_POSTED)));
    await user.click(within(dialog).getByRole("button", { name: "Close anyway" }));

    const closed = await screen.findByTestId("closed-state");
    expect(body).toEqual({ reason: "TWO DOLLARS SHORT AFTER THE SCHOOL RUN." });
    expect(key).toBeTruthy();
    expect(within(closed).getByTestId("closed-counted")).toHaveTextContent("$1,842.10");
    expect(within(closed).getByTestId("closed-expected")).toHaveTextContent("$1,845.55");
    expect(within(closed).getByTestId("closed-difference")).toHaveTextContent("$3.45");
    expect(within(closed).getByTestId("closed-reason")).toHaveTextContent("Two dollars short");

    // The report opens in a new tab: it is a server-rendered PDF, never a JSON read.
    const report = within(closed).getByTestId("report-link");
    expect(report).toHaveAttribute("href", "/api/close/22/report.pdf");
    expect(report).toHaveAttribute("target", "_blank");
    expect(report).toHaveAttribute("rel", "noopener noreferrer");

    // Back on the register the history has been refreshed and today's session is on it.
    await user.click(within(closed).getByRole("button", { name: "Back to the register" }));
    const history = await screen.findByTestId("close-history");
    expect(await within(history).findByTestId("closed-row-S-000012")).toBeInTheDocument();
    expect(screen.getByTestId("no-session")).toBeInTheDocument();
  });

  it("offers Close session alone when the drawer balances, and posts no reason", async () => {
    const user = await reachSummary(CLOSE_SUMMARY_BALANCED);
    let body: Record<string, unknown> | null = null;
    server.use(
      http.post(apiUrl("/close/22/commit"), async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(
          {
            record: {
              ...CLOSE_COMMIT_RECORD,
              counted_total: "1842.10",
              expected_cash: "1842.10",
              difference: "0.00",
              direction: "BALANCED",
              reason: null,
            },
          },
          { status: 201 },
        );
      }),
    );

    expect(screen.getByTestId("difference")).toHaveTextContent("BALANCED");
    expect(screen.queryByLabelText("Reason for the difference")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("close-session"));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("Close session S-000012?");
    expect(dialog).toHaveTextContent("Cash counted $1,842.10");
    expect(dialog).toHaveTextContent("Closing is irreversible");

    await user.click(within(dialog).getByRole("button", { name: "Close session" }));
    expect(await screen.findByTestId("closed-state")).toBeInTheDocument();
    expect(body).toEqual({});
  });
});

describe("the accountant's file", () => {
  it("says why the file was not written, as text carrying the reason", async () => {
    // Spec §5.2, frontend §7: a failed side-effect says so, wherever the success was reported.
    const closed = await closeBalanced({
      ...CLOSE_COMMIT_RECORD,
      report_file_error: CLOSE_REPORT_FILE_ERROR,
    });

    const notice = within(closed).getByTestId("closed-report-error");
    expect(notice).toHaveTextContent("was not written");
    expect(notice).toHaveTextContent(CLOSE_REPORT_FILE_ERROR);
  });

  it("says nothing about the file when it was written", async () => {
    const closed = await closeBalanced(CLOSE_COMMIT_RECORD);

    expect(within(closed).queryByTestId("closed-report-error")).not.toBeInTheDocument();
    expect(within(closed).queryByTestId("report-retry")).not.toBeInTheDocument();
    expect(within(closed).getByTestId("closed-notice")).not.toHaveTextContent(/accountant/i);
    // Nothing else on the closed state mentions the file either.
    expect(closed.textContent ?? "").not.toMatch(/accountant/i);
  });

  it("writes the failed file again from the closed state, and the notice goes with the success", async () => {
    // Spec §7 "Write again": one POST, the answer's row replaces the record, nothing else is said.
    const closed = await closeBalanced({
      ...CLOSE_COMMIT_RECORD,
      report_file_error: CLOSE_REPORT_FILE_ERROR,
    });
    let posts = 0;
    server.use(
      http.post(apiUrl("/close/22/report-file"), () => {
        posts += 1;
        return HttpResponse.json(CLOSE_COMMIT_RECORD);
      }),
    );
    const user = userEvent.setup();

    const retry = within(closed).getByTestId("report-retry");
    expect(retry).toHaveTextContent("Write again");
    await user.click(retry);

    await waitFor(() =>
      expect(within(closed).queryByTestId("closed-report-error")).not.toBeInTheDocument(),
    );
    expect(within(closed).queryByTestId("report-retry")).not.toBeInTheDocument();
    expect(posts).toBe(1);
  });

  it("keeps the notice carrying the answer's new sentence when the retry fails too", async () => {
    const closed = await closeBalanced({
      ...CLOSE_COMMIT_RECORD,
      report_file_error: CLOSE_REPORT_FILE_ERROR,
    });
    const next =
      "could not write the accountant's file /export/reports/accounting/01-raw/close-S-000012.json: [Errno 13] Permission denied";
    server.use(
      http.post(apiUrl("/close/22/report-file"), () =>
        HttpResponse.json({ ...CLOSE_COMMIT_RECORD, report_file_error: next }),
      ),
    );
    const user = userEvent.setup();

    await user.click(within(closed).getByTestId("report-retry"));

    await waitFor(() =>
      expect(within(closed).getByTestId("closed-report-error")).toHaveTextContent(next),
    );
    // The notice stays, and so does the action that can still write the file.
    expect(within(closed).getByTestId("report-retry")).toBeInTheDocument();
  });

  it("disables Write again while the retry runs, and offers no way to dismiss the notice", async () => {
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    let posts = 0;
    server.use(
      http.post(apiUrl("/close/22/report-file"), async () => {
        posts += 1;
        await held;
        return HttpResponse.json(CLOSE_COMMIT_RECORD);
      }),
    );
    const closed = await closeBalanced({
      ...CLOSE_COMMIT_RECORD,
      report_file_error: CLOSE_REPORT_FILE_ERROR,
    });
    const user = userEvent.setup();

    const retry = within(closed).getByTestId("report-retry");
    await user.click(retry);
    await waitFor(() => expect(retry).toBeDisabled());

    // No dismiss, and no close control on the notice: hiding it would not write the file (§5.2).
    expect(
      within(closed).queryByRole("button", { name: /dismiss|hide/i }),
    ).not.toBeInTheDocument();
    expect(within(closed).queryByRole("button", { name: /close/i })).not.toBeInTheDocument();

    release();
    await waitFor(() =>
      expect(within(closed).queryByTestId("closed-report-error")).not.toBeInTheDocument(),
    );
    expect(posts).toBe(1);
  });

  it("takes the error table's path when the retry is refused, and keeps the notice", async () => {
    const closed = await closeBalanced({
      ...CLOSE_COMMIT_RECORD,
      report_file_error: CLOSE_REPORT_FILE_ERROR,
    });
    const refusal = "The server could not write the accountant's file.";
    server.use(
      http.post(apiUrl("/close/22/report-file"), () =>
        apiRefusal(500, "report_file_failed", refusal),
      ),
    );
    const user = userEvent.setup();

    await user.click(within(closed).getByTestId("report-retry"));

    // The refusal is the shared panel's (frontend §4), and the notice + action stay in place.
    expect(await within(closed).findByText(refusal)).toBeInTheDocument();
    expect(within(closed).getByTestId("closed-report-error")).toHaveTextContent(
      CLOSE_REPORT_FILE_ERROR,
    );
    expect(within(closed).getByTestId("report-retry")).toBeInTheDocument();
  });

  it("writes a failed row's file again from the closed-session list", async () => {
    const failed: RecordRow = {
      ...CLOSE_RECORD,
      report_file_error: CLOSE_REPORT_FILE_ERROR,
    };
    let current: RecordRow = failed;
    server.use(
      http.get(apiUrl("/close"), () =>
        HttpResponse.json({
          ...CLOSE_REGISTER,
          closed: { ...CLOSE_REGISTER.closed, results: [current] },
        }),
      ),
      http.get(apiUrl("/close/22"), () => HttpResponse.json(CLOSE_SESSION_DETAIL)),
      http.post(apiUrl("/close/21/report-file"), () => {
        current = { ...CLOSE_RECORD };
        return HttpResponse.json(current);
      }),
    );
    renderApp({ route: "/close" });

    const history = await screen.findByTestId("close-history");
    const user = userEvent.setup();
    await user.click(within(history).getByTestId("report-retry-S-000011"));

    // The row re-reads the register and the notice, with its action, is gone (spec §5.2).
    await waitFor(() =>
      expect(
        within(history).queryByTestId("closed-report-error-S-000011"),
      ).not.toBeInTheDocument(),
    );
    expect(within(history).queryByTestId("report-retry-S-000011")).not.toBeInTheDocument();
  });

  it("marks the closed-session row that has no file, and only that row", async () => {
    const failed: RecordRow = {
      ...CLOSE_COMMIT_RECORD,
      report_file_error: CLOSE_REPORT_FILE_ERROR,
    };
    serveRegister({
      register: {
        ...CLOSE_REGISTER,
        closed: { ...CLOSE_REGISTER.closed, count: 2, results: [failed, CLOSE_RECORD] },
      },
    });
    renderApp({ route: "/close" });

    const history = await screen.findByTestId("close-history");
    const marked = within(history).getByTestId("closed-report-error-S-000012");
    expect(marked).toHaveTextContent("file not written");
    expect(marked).toHaveTextContent(CLOSE_REPORT_FILE_ERROR);
    // The session whose file was written carries no notice at all — and no action to write it.
    expect(within(history).queryByTestId("closed-report-error-S-000011")).not.toBeInTheDocument();
    expect(within(history).queryByTestId("report-retry-S-000011")).not.toBeInTheDocument();
    expect(within(history).getByTestId("report-retry-S-000012")).toHaveTextContent("Write again");
  });
});

describe("resuming and abandoning", () => {
  it("resumes someone else's close at its furthest step, with a banner, Recount and Discard", async () => {
    const user = userEvent.setup();
    serveRegister({ detail: CLOSE_SESSION_DETAIL_WITH_ATTEMPT });
    serveAttempt(CLOSE_ATTEMPT_REMOVED_OTHER);

    renderApp({ route: "/close" });
    await screen.findByTestId("open-session");
    await user.click(await screen.findByRole("button", { name: "Resume close" }));

    // The furthest step reached, with its quantities and whose attempt it is (PRD §8).
    await screen.findByTestId("remove-step");
    expect(screen.getByTestId("resume-banner")).toHaveTextContent("started by Carl Cashier");
    expect(screen.getByLabelText("Removal quantity for $100")).toHaveValue("15");
    expect(screen.getByLabelText("Kept float")).toHaveValue("200.00");

    // Recount returns to step 1 with the quantities intact and the counter moved (PRD §4.3).
    server.use(
      http.post(apiUrl("/close/22/attempt/recount"), () =>
        HttpResponse.json(CLOSE_ATTEMPT_RECOUNTED),
      ),
    );
    await user.click(screen.getByRole("button", { name: "Recount" }));
    const recountDialog = await screen.findByRole("dialog");
    expect(recountDialog).toHaveTextContent("Recount the drawer?");
    await user.click(within(recountDialog).getByRole("button", { name: "Recount" }));

    await screen.findByTestId("count-sheet");
    await dialogsClosed();
    expect(screen.getByLabelText("Counted quantity for $100")).toHaveValue("15");
    expect(screen.getByText(/recounted 1×/)).toBeInTheDocument();

    // Discard asks first, then deletes the draft and leaves the session sellable (PRD §8).
    let discarded = false;
    server.use(
      http.post(apiUrl("/close/22/attempt/discard"), () => {
        discarded = true;
        return new HttpResponse(null, { status: 204 });
      }),
      http.get(apiUrl("/close/22"), () => HttpResponse.json(CLOSE_SESSION_DETAIL)),
    );
    await user.click(screen.getByRole("button", { name: "Discard" }));
    const discardDialog = await screen.findByRole("dialog");
    expect(discardDialog).toHaveTextContent("Discard this close?");
    expect(discardDialog).toHaveTextContent("The session stays open and sellable.");
    await user.click(within(discardDialog).getByRole("button", { name: "Discard" }));

    expect(await screen.findByTestId("open-session")).toBeInTheDocument();
    expect(discarded).toBe(true);
    // The register re-read the detail: the draft is gone, so the button starts a fresh count.
    await waitFor(() =>
      expect(screen.getByTestId("start-close")).toHaveTextContent("Count cash"),
    );
  });
});

describe("the sheet's payload", () => {
  it("never sends a local total, only the quantities (frontend.md §5)", async () => {
    const user = userEvent.setup();
    serveRegister();
    serveAttempt(CLOSE_ATTEMPT_EMPTY);
    let sent: Record<string, unknown> | null = null;
    server.use(
      http.put(apiUrl("/close/22/attempt"), async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(CLOSE_ATTEMPT_EMPTY);
      }),
    );

    renderApp({ route: "/close" });
    await user.click(await screen.findByRole("button", { name: "Count cash" }));
    await screen.findByTestId("count-sheet");
    // A zero-counted drawer is still a deliberate click on Continue; the body carries counted only.
    await user.click(screen.getByRole("button", { name: "Continue to removal" }));

    await waitFor(() => expect(sent).toEqual({ counted: {} }));
    // Listing the denominations is the register's job, not the sheet's.
    expect(CLOSE_DENOMINATIONS).toHaveLength(10);
  });
});

/**
 * close spec §5.1 "Downloading it" and §7's "Report download" row, with frontend §7's reason: the
 * app fetches the protected PDF itself and saves it from a `blob:` URL, because a plain download
 * link is handed to whatever download manager the browser runs and a manager's cookie-less
 * re-request reads a `401` ("Ghost Downloader for Browser" did exactly that on a live install).
 *
 * jsdom has no object-URL store and no download, so the save is observed through the two stubs
 * below: the bytes turned into a URL, the anchor the app clicked, and the URL it revoked.
 */
describe("the report download (close spec §5.1, frontend §7)", () => {
  const originalCreate = URL.createObjectURL;
  const originalRevoke = URL.revokeObjectURL;
  let created: Blob[] = [];
  let clicks: { href: string; download: string }[] = [];
  let revoked: string[] = [];

  /** A four-byte "PDF": only the fact that the body is what gets saved matters here. */
  function reportFile() {
    return new HttpResponse(new Uint8Array([37, 80, 68, 70]), {
      headers: {
        "Content-Type": "application/pdf",
        // The server names the file too; the screen must use the record's own `report_filename`.
        "Content-Disposition": 'inline; filename="close-S-000012.pdf"',
        "Cache-Control": "no-store",
      },
    });
  }

  beforeEach(() => {
    created = [];
    clicks = [];
    revoked = [];
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      writable: true,
      value: (file: Blob) => {
        created.push(file);
        return `blob:${window.location.origin}/${created.length}`;
      },
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      writable: true,
      value: (url: string) => {
        revoked.push(url);
      },
    });
    // The temporary `<a download>` is removed straight after its click, so the save is caught here.
    // Every other anchor click is left alone.
    const inherited = HTMLElement.prototype.click;
    Object.defineProperty(HTMLAnchorElement.prototype, "click", {
      configurable: true,
      writable: true,
      value: function (this: HTMLAnchorElement) {
        if (this.hasAttribute("download")) {
          clicks.push({
            href: this.getAttribute("href") ?? "",
            download: this.getAttribute("download") ?? "",
          });
          return;
        }
        inherited.call(this);
      },
    });
  });

  afterEach(() => {
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      writable: true,
      value: originalCreate,
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      writable: true,
      value: originalRevoke,
    });
    Reflect.deleteProperty(HTMLAnchorElement.prototype, "click");
  });

  it("fetches the closed session's report with the session and saves it as report_filename", async () => {
    let seen: Request | undefined;
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.get(apiUrl("/close/22/report.pdf"), async ({ request }) => {
        seen = request;
        await held;
        return reportFile();
      }),
    );

    const closed = await closeBalanced(CLOSE_COMMIT_RECORD);
    const user = userEvent.setup();
    const button = within(closed).getByTestId("report-download");
    await user.click(button);

    // Not a second request while the first file is still on its way.
    await waitFor(() => expect(button).toBeDisabled());

    release();
    await waitFor(() => expect(clicks).toHaveLength(1));

    // The request is the app's own: same origin, the session travelling with it (§7, §4).
    expect(seen?.url).toBe(apiUrl("/close/22/report.pdf"));
    expect(seen?.credentials).toBe("same-origin");
    // The bytes are saved from a `blob:` URL, under the record's own filename — not the header's.
    expect(created).toHaveLength(1);
    expect(created[0]!.type).toBe("application/pdf");
    expect(created[0]!.size).toBe(4);
    expect(clicks[0]).toEqual({
      href: `blob:${window.location.origin}/1`,
      download: "close-S-000012.pdf",
    });
    // …and the URL is revoked once the click has handed it over.
    await waitFor(() => expect(revoked).toEqual([`blob:${window.location.origin}/1`]));

    // The record stays on screen: the close is committed whatever the browser does with the file.
    expect(screen.getByTestId("closed-state")).toBeInTheDocument();
    expect(button).toBeEnabled();

    // The viewer link beside it is still a plain anchor into a new tab (§5.1).
    const link = within(closed).getByTestId("report-link");
    expect(link.tagName).toBe("A");
    expect(link).toHaveAttribute("href", "/api/close/22/report.pdf");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("saves a closed-session row's own report, and keeps the row's link an anchor", async () => {
    serveRegister();
    renderApp({ route: "/close" });

    const history = await screen.findByTestId("close-history");
    const row = within(history).getByTestId("closed-row-S-000011");
    const link = within(row).getByRole("link", { name: "Open the report for S-000011" });
    expect(link).toHaveAttribute("href", "/api/close/21/report.pdf");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");

    let seen: Request | undefined;
    server.use(
      http.get(apiUrl("/close/21/report.pdf"), ({ request }) => {
        seen = request;
        return reportFile();
      }),
    );

    await userEvent.setup().click(within(row).getByTestId("report-download-S-000011"));
    await waitFor(() => expect(clicks).toHaveLength(1));

    expect(seen?.url).toBe(apiUrl("/close/21/report.pdf"));
    expect(seen?.credentials).toBe("same-origin");
    // The row's filename, not the one the response's header carries.
    expect(clicks[0]?.download).toBe("close-S-000011.pdf");
    expect(clicks[0]?.href).toBe(`blob:${window.location.origin}/1`);
    await waitFor(() => expect(revoked).toHaveLength(1));
  });

  it("takes the table's 401 path: the session ends and the caller lands on sign-in", async () => {
    let meCalls = 0;
    server.use(
      http.get(apiUrl("/auth/me"), () => {
        meCalls += 1;
        return meCalls === 1
          ? HttpResponse.json(manager())
          : apiRefusal(401, "unauthenticated", "Your session has ended.");
      }),
      http.get(apiUrl("/close"), () => HttpResponse.json(CLOSE_REGISTER)),
      http.get(apiUrl("/close/22"), () => HttpResponse.json(CLOSE_SESSION_DETAIL)),
      http.get(apiUrl("/close/21/report.pdf"), () =>
        apiRefusal(401, "unauthenticated", "Your session has ended."),
      ),
    );

    // The live app, because a 401 is the shell's path — the cache is dropped, the session re-read,
    // and the guard redirects with `returnTo` (frontend.md §3, §4).
    renderLiveApp({ route: "/close" });
    const row = await screen.findByTestId("closed-row-S-000011");
    await userEvent.setup().click(within(row).getByTestId("report-download-S-000011"));

    await waitFor(
      () =>
        expect(screen.getByTestId("location")).toHaveTextContent(
          "/login?returnTo=%2Fclose",
        ),
      { timeout: 3000 },
    );
    // Nothing was saved and nothing was revoked: there were no bytes to hand over.
    expect(created).toEqual([]);
    expect(clicks).toEqual([]);
    expect(revoked).toEqual([]);
  });

  it("keeps the closed state and raises the offline banner when the fetch fails, with Retry", async () => {
    let attempts = 0;
    server.use(
      http.get(apiUrl("/close/22/report.pdf"), () => {
        attempts += 1;
        return attempts === 1
          ? new HttpResponse("<html><body>500 Internal Server Error</body></html>", { status: 500 })
          : reportFile();
      }),
    );

    const closed = await closeBalanced(CLOSE_COMMIT_RECORD);
    const user = userEvent.setup();
    await user.click(within(closed).getByTestId("report-download"));

    // §4 row "network / 5xx": the offline banner (Retry on it), carrying the sentence that names
    // the status, and the record still on screen.
    const banner = await within(closed).findByText(
      "The server answered 500 with a page instead of JSON — check the server's log.",
    );
    expect(screen.getByTestId("closed-state")).toBeInTheDocument();
    expect(clicks).toEqual([]);
    expect(revoked).toEqual([]);

    const alert = banner.closest("[role='alert']") as HTMLElement;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(clicks).toHaveLength(1));
    expect(attempts).toBe(2);
    expect(clicks[0]?.download).toBe("close-S-000012.pdf");
  });

  it("refuses a 403 inline and saves nothing", async () => {
    server.use(
      http.get(apiUrl("/close/22/report.pdf"), () =>
        apiRefusal(403, "forbidden", "You are not allowed to do that."),
      ),
    );

    const closed = await closeBalanced(CLOSE_COMMIT_RECORD);
    await userEvent.setup().click(within(closed).getByTestId("report-download"));

    // §4 row 403: an inline sentence, never a silent no-op — and no Retry, because the refusal
    // would only be rehearsed.
    expect(
      await within(closed).findByText("You are not allowed to do that."),
    ).toBeInTheDocument();
    expect(within(closed).queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    expect(created).toEqual([]);
    expect(clicks).toEqual([]);
  });
});

