/**
 * `/close` — the three-step register close (PRD close §1-§4, §8; spec close §3).
 *
 * The screen is one route with three states inside it:
 *
 * 1. **The landing** reads `GET /api/close` — the open session, the sheet's denominations and one
 *    page of closed sessions with their records. A posted session offers its report and never a
 *    Close action (PRD acceptance 2); with no session open the flow is unavailable and says so.
 * 2. **The flow** runs the three steps for the open session: count (`PUT …/attempt`), remove
 *    (`PATCH …/attempt`), then the summary (`GET …/attempt/summary`) and the one commit
 *    (`POST …/commit`). The attempt is resumed from the server at the furthest step it reached, with
 *    its quantities and who started it (PRD §8).
 * 3. **The closed state**, which is what a successful commit renders: the record's figures, the
 *    link that opens the server-rendered PDF in a new tab, and the Download that saves it (close
 *    spec §5.1, frontend §7). When the accountant's JSON could not be written, the state and the
 *    closed-session row say why and offer **Write again** — never a dismiss (spec §5.2).
 *
 * The blind count is structural, not stylistic: steps 1 and 2 render only what `Attempt` carries,
 * and the summary is not fetched until step 2 has been saved. No expected figure, difference or
 * colour hint can appear earlier because the screen has none to show (PRD §2, §UI).
 *
 * Nothing here posts a session except the commit behind its confirmation — ADR 0007's one door.
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError, type PresentedError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import {
  invalidateResources,
  resourceKey,
  useResourceQuery,
} from "../api/query";
import { Money } from "../money/Money";
import { formatShopDateTime } from "../time/time";
import {
  commitClose,
  discardAttempt,
  fetchAttempt,
  fetchRegister,
  fetchReportFile,
  fetchSessionDetail,
  fetchSummary,
  recountAttempt,
  reportUrl,
  saveCount,
  saveRemoval,
  writeReportFileAgain,
  type Attempt,
  type CloseRegister,
  type RecordRow,
  type SessionDetail,
  type SessionRow,
  type SheetDenomination,
} from "./api";
import {
  absoluteMoney,
  coinsFirst,
  countedTotal,
  keepFloatIssue,
  keptTotal,
  proposeRemoval,
  quantitiesFrom,
  proposalPrefill,
  removalPrefill,
  removalTarget,
  removedTotal,
  submitQuantities,
  quantitiesValid,
} from "./close";
import { ConfirmDialog } from "./ConfirmDialog";
import { DenominationSheet } from "./DenominationSheet";
import { SummaryStep } from "./SummaryStep";

export function CloseScreen() {
  const queryClient = useQueryClient();
  const register = useResourceQuery("closeRegister", () => fetchRegister());
  const open = register.data?.open ?? null;
  // The detail read never starts an attempt (spec §3.1): it is how the landing knows whether a
  // draft is waiting, and whose it is, without opening one just because the register was visited.
  const detail = useResourceQuery(
    "closeSession",
    () => fetchSessionDetail(open!.id),
    { session: open?.id ?? null },
    { enabled: open !== null },
  );

  const [flow, setFlow] = useState<number | null>(null);
  const [discardOpen, setDiscardOpen] = useState(false);
  const target = flow ?? open?.id ?? null;

  const discarding = useMutation({
    mutationFn: (session: number) => discardAttempt(session),
    onSuccess: async () => {
      setDiscardOpen(false);
      setFlow(null);
      await invalidateResources(queryClient, "closeAttempt", "closeSession", "closeRegister");
    },
  });

  // One discard confirmation for both states: the landing's "start again" and the flow's Discard.
  const discardDialog = (
    <ConfirmDialog
      open={discardOpen}
      title="Discard this close?"
      message="The saved count and removal are deleted. The session stays open and sellable."
      confirmLabel="Discard"
      busy={discarding.isPending}
      onClose={() => setDiscardOpen(false)}
      onConfirm={() => {
        if (target !== null) {
          discarding.mutate(target);
        }
      }}
    />
  );

  if (flow !== null && register.data) {
    return (
      <>
        <CloseFlow
          sessionId={flow}
          denominations={register.data.denominations}
          onExit={() => {
            setFlow(null);
            // Leaving the flow re-reads the register: the attempt may have moved, or the session
            // may have been posted by this very run, and the landing must not show either stale.
            void invalidateResources(queryClient, "closeRegister", "closeSession");
          }}
          onDiscard={() => setDiscardOpen(true)}
        />
        {discardDialog}
      </>
    );
  }

  return (
    <>
      <Stack spacing={3}>
        <Box>
          <Typography variant="h4" component="h1">
            Close register
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Count the drawer, take out the takings, then reconcile and close. Closing is the only
            way a session is posted; it cannot be undone.
          </Typography>
        </Box>

        <ErrorPanel
          error={register.error}
          onRetry={() => void register.refetch()}
          emptyState={<Alert severity="info">The register has not been set up yet.</Alert>}
        />

        {register.isPending ? (
          <Typography variant="body2" color="text.secondary" aria-busy="true">
            Loading the register…
          </Typography>
        ) : register.data ? (
          <>
            {open === null ? (
              <Alert severity="warning" data-testid="no-session">
                No trading session is open — open one before closing.
              </Alert>
            ) : (
              <OpenSessionCard
                session={open}
                attemptStep={detail.data?.attempt?.step ?? null}
                attemptOwner={detail.data?.attempt?.started_by ?? null}
                attemptAt={detail.data?.attempt?.started_at ?? null}
                onStart={() => setFlow(open.id)}
                onDiscard={() => setDiscardOpen(true)}
              />
            )}

            <ClosedSessions records={register.data.closed.results} />
          </>
        ) : null}
      </Stack>

      {discardDialog}
    </>
  );
}

/** PRD §1's open session: who holds the drawer, for how long, with how much and how much has sold. */
function OpenSessionCard({
  session,
  attemptStep,
  attemptOwner,
  attemptAt,
  onStart,
  onDiscard,
}: {
  session: SessionRow;
  attemptStep: number | null;
  attemptOwner: string | null;
  attemptAt: string | null;
  onStart: () => void;
  onDiscard: () => void;
}) {
  return (
    <Paper sx={{ p: 2 }} data-testid="open-session">
      <Stack spacing={1.5}>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ alignItems: "baseline" }}>
          <Typography variant="h5" component="h2">
            {session.ref}
          </Typography>
          <Typography variant="body2" color="text.secondary" data-testid="open-session-age">
            open for {session.age_minutes ?? 0} min
          </Typography>
          <Typography variant="body2" color="text.secondary">
            opened {formatShopDateTime(session.opened_at)} by {session.opened_by}
          </Typography>
        </Stack>

        <Stack direction={{ xs: "column", sm: "row" }} spacing={4}>
          <Figure label="Opening float" amount={session.opening_float} testId="open-session-float" />
          <Typography variant="body2" color="text.secondary" data-testid="open-session-sales">
            {session.sales_count ?? 0} sales · <Money amount={session.revenue ?? "0.00"} /> so far
          </Typography>
        </Stack>

        {attemptStep !== null ? (
          <Alert severity="info" data-testid="attempt-saved">
            A cash count is saved at step {attemptStep}
            {attemptOwner === null ? "" : ` — started by ${attemptOwner}`}
            {attemptAt === null ? "" : ` on ${formatShopDateTime(attemptAt)}`}. Carry it on, or
            discard it and start again.
          </Alert>
        ) : null}

        <Stack direction="row" spacing={2}>
          <Button variant="contained" onClick={onStart} data-testid="start-close">
            {attemptStep === null ? "Count cash" : "Resume close"}
          </Button>
          {attemptStep !== null ? (
            <Button color="error" onClick={onDiscard} data-testid="discard-close">
              Discard the saved close
            </Button>
          ) : null}
        </Stack>
      </Stack>
    </Paper>
  );
}

/**
 * The close history: every posted session's record, with the two actions a posted session has — its
 * report opened in a new tab, and the same file saved by the app (close spec §5.1, frontend §7) —
 * and, beside a failed accountant's file, **Write again** (spec §5.2). There is no Close action on
 * a row, because a posted session has nothing left to close (PRD §1, acceptance 2).
 */
function ClosedSessions({ records }: { records: RecordRow[] }) {
  return (
    <Paper sx={{ p: 2 }} data-testid="close-history">
      <Stack spacing={1.5}>
        <Typography variant="subtitle1" component="h2">
          Closed sessions
        </Typography>
        {records.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            No session has been closed yet.
          </Typography>
        ) : (
          <Table size="small" aria-label="Closed sessions">
            <TableHead>
              <TableRow>
                <TableCell>Session</TableCell>
                <TableCell>Closed</TableCell>
                <TableCell>Closed by</TableCell>
                <TableCell align="right">Counted</TableCell>
                <TableCell align="right">Expected</TableCell>
                <TableCell align="right">Difference</TableCell>
                <TableCell>Reason</TableCell>
                <TableCell>Report</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {records.map((record) => (
                <TableRow key={record.id} data-testid={`closed-row-${record.ref}`}>
                  <TableCell>{record.ref}</TableCell>
                  <TableCell>{formatShopDateTime(record.closed_at)}</TableCell>
                  <TableCell>{record.closed_by}</TableCell>
                  <TableCell align="right">
                    <Money amount={record.counted_total} />
                  </TableCell>
                  <TableCell align="right">
                    <Money amount={record.expected_cash} />
                  </TableCell>
                  <TableCell align="right" data-testid={`closed-difference-${record.ref}`}>
                    {record.direction}{" "}
                    <Money amount={absoluteMoney(record.difference)} />
                  </TableCell>
                  <TableCell>{record.reason ?? "—"}</TableCell>
                  <TableCell>
                    <Button
                      component="a"
                      size="small"
                      href={reportUrl(record.session_id)}
                      target="_blank"
                      rel="noopener noreferrer"
                      aria-label={`Open the report for ${record.ref}`}
                    >
                      Open report
                    </Button>
                    <ReportDownload
                      record={record}
                      testId={`report-download-${record.ref}`}
                      size="small"
                    />
                    {record.report_file_error === null ? null : (
                      <>
                        <Typography
                          variant="caption"
                          component="p"
                          data-testid={`closed-report-error-${record.ref}`}
                          sx={{ mt: 0.5, maxWidth: 260, color: "warning.main" }}
                        >
                          Accountant&rsquo;s file not written: {record.report_file_error}
                        </Typography>
                        <ReportRetry
                          record={record}
                          testId={`report-retry-${record.ref}`}
                          size="small"
                        />
                      </>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Stack>
    </Paper>
  );
}

type ConfirmKind = "recount" | "discard" | "close" | "close-anyway";

/** The three steps for one session, resumed from wherever the server's attempt left it (PRD §8). */
function CloseFlow({
  sessionId,
  denominations,
  onExit,
  onDiscard,
}: {
  sessionId: number;
  denominations: SheetDenomination[];
  onExit: () => void;
  onDiscard: () => void;
}) {
  const queryClient = useQueryClient();
  const rows = useMemo(() => coinsFirst(denominations), [denominations]);
  const attemptQuery = useResourceQuery("closeAttempt", () => fetchAttempt(sessionId), {
    session: sessionId,
  });
  const attempt = attemptQuery.data;

  const [step, setStep] = useState(1);
  const [hydrated, setHydrated] = useState(false);
  const [counted, setCounted] = useState<Record<number, string>>({});
  const [keep, setKeep] = useState("");
  const [removed, setRemoved] = useState<Record<number, string>>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<ConfirmKind | null>(null);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);
  const [committed, setCommitted] = useState<RecordRow | null>(null);

  const intent = useIntentKey("close.commit");

  function hydrate(updated: Attempt) {
    queryClient.setQueryData(resourceKey("closeAttempt", { session: sessionId }), updated);
    setCounted(quantitiesFrom(updated.counted));
    setKeep(updated.keep_float);
    setRemoved(removalPrefill(updated, rows));
  }

  useEffect(() => {
    if (attempt === undefined || hydrated) {
      return;
    }
    // Resume: the quantities the attempt holds and the furthest step it reached (PRD §8).
    setCounted(quantitiesFrom(attempt.counted));
    setKeep(attempt.keep_float);
    setRemoved(removalPrefill(attempt, rows));
    setStep(attempt.step >= 2 ? 2 : 1);
    setHydrated(true);
  }, [attempt, hydrated, rows]);

  const counting = useMutation({
    mutationFn: (payload: Record<number, number>) => saveCount(sessionId, payload),
    onSuccess: (updated) => {
      hydrate(updated);
      // A count saved over a previous removal leaves that removal measured against the old count
      // (close/services `recount`), so step 2 starts from a fresh proposal for the new one.
      setRemoved(proposalPrefill(updated, rows));
      setStep(2);
      setNotice(null);
    },
  });

  const removing = useMutation({
    mutationFn: (input: { keep: string; removed: Record<number, number> }) =>
      saveRemoval(sessionId, input.keep, input.removed),
    onSuccess: (updated) => {
      hydrate(updated);
      setStep(3);
      setNotice(null);
    },
  });

  const recounting = useMutation({
    mutationFn: () => recountAttempt(sessionId),
    onSuccess: (updated) => {
      hydrate(updated);
      setStep(1);
      setNotice(null);
      setConfirm(null);
    },
  });

  // The summary is fetched only once step 2 is saved — it is the first payload with expected cash
  // on it, and the blind count does not ask for it early (PRD §2, §4.1).
  const summaryQuery = useResourceQuery(
    "closeSummary",
    () => fetchSummary(sessionId),
    { session: sessionId },
    { enabled: step === 3 && committed === null },
  );

  const committing = useMutation({
    mutationFn: (input: { reason: string | null }) =>
      commitClose(sessionId, input.reason, intent.key()),
    onSuccess: (result) => {
      intent.end();
      setConfirm(null);
      setCommitted(result.record);
      void invalidateResources(queryClient, "closeRegister", "closeSession", "tradingSession");
    },
    onError: () => {
      // The summary stays on screen with the refusal on it: the form keeps every value (§4, §7).
      setConfirm(null);
    },
  });

  const countedTotalLocal = countedTotal(rows, counted);
  const keepIssue = keepFloatIssue(keep);
  const target = keepIssue === null ? removalTarget(countedTotalLocal, keep.trim()) : "0.00";
  const removedTotalLocal = removedTotal(rows, removed);
  const keptTotalLocal = keptTotal(countedTotalLocal, removedTotalLocal);

  const removalError = removing.error ? presentApiError(removing.error) : null;
  const removalByDenomination: Record<number, string> = {};
  let keepsTooMuch: string | null = null;
  let mismatch: string | null = null;
  let otherRemovalError: PresentedError | null = null;
  if (removalError !== null) {
    if (removalError.code === "removal_exceeds_count") {
      // The server names the denomination it refused; the sentence belongs on that row's field.
      removalByDenomination[Number(removalError.fields.denomination_id)] = removalError.message;
    } else if (removalError.code === "keep_exceeds_count") {
      keepsTooMuch = removalError.message;
    } else if (removalError.code === "removal_mismatch") {
      mismatch = removalError.message;
    } else {
      otherRemovalError = removalError;
    }
  }

  function continueToRemove() {
    if (!quantitiesValid(rows, counted)) {
      setNotice("Quantities are whole numbers — fix the rows before continuing.");
      return;
    }
    setNotice(null);
    counting.mutate(submitQuantities(rows, counted));
  }

  function preview() {
    if (!quantitiesValid(rows, removed)) {
      setNotice("Quantities are whole numbers — fix the rows before reconciling.");
      return;
    }
    if (keepIssue !== null) {
      setNotice(null);
      return;
    }
    setNotice(null);
    removing.mutate({ keep: keep.trim(), removed: submitQuantities(rows, removed) });
  }

  function closeAnyway() {
    if (reason.trim() === "") {
      setReasonError("Enter a reason for the difference before closing.");
      return;
    }
    setReasonError(null);
    setConfirm("close-anyway");
  }

  function commit(withReason: boolean) {
    committing.mutate({ reason: withReason ? reason.trim() : null });
  }

  function changeKeep(value: string) {
    setKeep(value);
    // The removal target moves with the float, so the proposal moves with it (PRD §3).
    if (keepFloatIssue(value) === null) {
      setRemoved(proposeRemoval(rows, counted, removalTarget(countedTotalLocal, value.trim())));
    }
    setNotice(null);
    if (removing.isError) {
      removing.reset();
    }
  }

  if (attemptQuery.isPending) {
    return (
      <Typography variant="body2" color="text.secondary" aria-busy="true">
        Loading the cash count…
      </Typography>
    );
  }
  if (attempt === undefined) {
    return (
      <Stack spacing={2}>
        <ErrorPanel
          error={attemptQuery.error}
          onRetry={() => void attemptQuery.refetch()}
          emptyState={
            <Alert severity="warning">This session cannot be closed from here.</Alert>
          }
        />
        <Button onClick={onExit}>Back to the register</Button>
      </Stack>
    );
  }

  if (committed !== null) {
    return <ClosedState record={committed} onDone={onExit} onRecordUpdated={setCommitted} />;
  }

  const commitError = committing.error ? presentApiError(committing.error) : null;
  // The dialogs' sentences quote the summary's own figures; they only exist once it has loaded.
  const summary = summaryQuery.data ?? null;

  return (
    <>
      <Stack spacing={2}>
        <StepHeader attempt={attempt} step={step} onExit={onExit} />

        {notice ? (
          <Alert severity="warning" onClose={() => setNotice(null)}>
            {notice}
          </Alert>
        ) : null}

        {step === 1 ? (
          <>
            <Paper sx={{ p: 2 }} data-testid="count-step">
              <Stack spacing={1.5}>
                <Stack direction={{ xs: "column", sm: "row" }} spacing={4} sx={{ alignItems: "baseline" }}>
                  <Typography variant="subtitle1" component="h2">
                    Step 1 · Count the drawer
                  </Typography>
                  <Figure
                    label="Opening float (declared at open)"
                    amount={attempt.opening_float}
                    testId="count-opening-float"
                  />
                </Stack>
                <Typography variant="body2" color="text.secondary">
                  Count coins first, then bills. An empty field counts as zero. The reconcile step
                  is where the drawer is compared with the takings.
                </Typography>
              </Stack>
            </Paper>

            <ErrorPanel error={counting.error} onRetry={continueToRemove} />

            <DenominationSheet
              rows={rows}
              quantities={counted}
              onChange={(id, value) => {
                setCounted((previous) => ({ ...previous, [id]: value }));
                setNotice(null);
                if (counting.isError) {
                  counting.reset();
                }
              }}
              mode="count"
              totalLabel="Counted total"
              total={countedTotalLocal}
              totalTestId="counted-total"
            />

            <Stack direction="row" spacing={2} sx={{ justifyContent: "flex-end" }}>
              <Button onClick={onExit}>Back to the register</Button>
              <Button onClick={onDiscard} disabled={counting.isPending}>
                Discard
              </Button>
              <Button
                id="count-continue"
                variant="contained"
                onClick={continueToRemove}
                disabled={counting.isPending}
                data-testid="continue-to-remove"
              >
                Continue to removal
              </Button>
            </Stack>
          </>
        ) : null}

        {step === 2 ? (
          <>
            <Paper sx={{ p: 2 }} data-testid="remove-step">
              <Stack spacing={2}>
                <Typography variant="subtitle1" component="h2">
                  Step 2 · Remove the takings
                </Typography>
                <Stack direction={{ xs: "column", sm: "row" }} spacing={4} sx={{ alignItems: "baseline" }}>
                  <TextField
                    id="keep-float"
                    label="Kept float"
                    value={keep}
                    size="small"
                    variant="standard"
                    onChange={(event) => changeKeep(event.target.value.replace(/[^0-9.]/g, ""))}
                    error={keepIssue !== null || keepsTooMuch !== null}
                    helperText={
                      keepsTooMuch ??
                      keepIssue ??
                      "Prefilled from the opening float; this becomes tomorrow's float."
                    }
                    slotProps={{
                      htmlInput: { inputMode: "decimal", "aria-label": "Kept float" },
                    }}
                    sx={{ width: 180 }}
                  />
                  <Stack spacing={0.5}>
                    <Typography variant="caption" color="text.secondary">
                      Kept in the drawer
                    </Typography>
                    <Typography variant="h4" component="p" data-testid="kept-total">
                      <Money amount={keptTotalLocal} />
                    </Typography>
                  </Stack>
                </Stack>

                <Stack direction={{ xs: "column", sm: "row" }} spacing={4}>
                  <Figure label="Counted" amount={countedTotalLocal} testId="remove-counted-total" />
                  <Figure label="Removal target" amount={target} testId="removal-target" />
                  <Figure label="Removal total" amount={removedTotalLocal} testId="removal-total" />
                </Stack>
              </Stack>
            </Paper>

            {mismatch ? (
              <Alert severity="error" role="alert" data-testid="removal-mismatch">
                {mismatch}
              </Alert>
            ) : null}
            {otherRemovalError ? (
              <ErrorPanel error={removing.error} onRefresh={() => void attemptQuery.refetch()} />
            ) : null}

            <DenominationSheet
              rows={rows}
              quantities={removed}
              counted={counted}
              onChange={(id, value) => {
                setRemoved((previous) => ({ ...previous, [id]: value }));
                setNotice(null);
                if (removing.isError) {
                  removing.reset();
                }
              }}
              mode="remove"
              errors={removalByDenomination}
              totalLabel="Removal total"
              total={removedTotalLocal}
              totalTestId="removal-sheet-total"
              onBack={() => setConfirm("recount")}
            />

            <Stack direction="row" spacing={2} sx={{ justifyContent: "flex-end" }}>
              <Button onClick={onExit}>Back to the register</Button>
              <Button onClick={onDiscard} disabled={removing.isPending}>
                Discard
              </Button>
              <Button onClick={() => setConfirm("recount")} disabled={removing.isPending}>
                Recount
              </Button>
              <Button
                id="remove-continue"
                variant="contained"
                onClick={preview}
                disabled={removing.isPending}
                data-testid="reconcile"
              >
                Reconcile
              </Button>
            </Stack>
          </>
        ) : null}

        {step === 3 ? (
          <>
            <ErrorPanel
              error={summaryQuery.error}
              onRetry={() => void summaryQuery.refetch()}
              emptyState={
                <Alert severity="warning" data-testid="summary-gone">
                  This close is no longer in progress — it may have been posted. Go back to the
                  register.
                </Alert>
              }
            />
            {summaryQuery.isPending ? (
              <Typography variant="body2" color="text.secondary" aria-busy="true">
                Recomputing the takings…
              </Typography>
            ) : summaryQuery.data ? (
              <SummaryStep
                summary={summaryQuery.data}
                reason={reason}
                onReasonChange={(value) => {
                  setReason(value);
                  setReasonError(null);
                  if (committing.isError) {
                    committing.reset();
                  }
                }}
                reasonError={reasonError}
                onRecount={() => setConfirm("recount")}
                onClose={() => setConfirm("close")}
                onCloseAnyway={closeAnyway}
                onDiscard={onDiscard}
                committing={committing.isPending}
                commitError={commitError}
                onRefresh={() => void summaryQuery.refetch()}
              />
            ) : null}
          </>
        ) : null}
      </Stack>

      <ConfirmDialog
        open={confirm === "recount"}
        title="Recount the drawer?"
        message="The register goes back to step 1 with the quantities you entered. The recount is recorded on the close record."
        confirmLabel="Recount"
        busy={recounting.isPending}
        onClose={() => setConfirm(null)}
        onConfirm={() => recounting.mutate()}
      />

      <ConfirmDialog
        open={confirm === "discard"}
        title="Discard this close?"
        message="The saved count and removal are deleted. The session stays open and sellable."
        confirmLabel="Discard"
        busy={false}
        onClose={() => setConfirm(null)}
        onConfirm={() => {
          setConfirm(null);
          onDiscard();
        }}
      />

      <ConfirmDialog
        open={confirm === "close" && summary !== null}
        title={`Close session ${summary?.ref ?? ""}?`}
        message={
          <>
            Cash counted <Money amount={summary?.counted_total ?? "0.00"} />. Closing is
            irreversible — the session and its sales cannot be edited or voided.
          </>
        }
        confirmLabel="Close session"
        busy={committing.isPending}
        onClose={() => setConfirm(null)}
        onConfirm={() => commit(false)}
      />

      <ConfirmDialog
        open={confirm === "close-anyway" && summary !== null}
        title={`Close session ${summary?.ref ?? ""} anyway?`}
        message={
          <>
            Cash counted <Money amount={summary?.counted_total ?? "0.00"} /> ·{" "}
            {summary?.direction ?? ""}{" "}
            <Money amount={absoluteMoney(summary?.difference ?? "0.00")} />. The reason is
            recorded on the close record and printed on the report. Closing is irreversible — the
            session and its sales cannot be edited or voided.
          </>
        }
        confirmLabel="Close anyway"
        busy={committing.isPending}
        onClose={() => setConfirm(null)}
        onConfirm={() => commit(true)}
      />
    </>
  );
}

/** The three numbered steps with the current one marked (PRD §UI), plus whose attempt this is. */
function StepHeader({
  attempt,
  step,
  onExit,
}: {
  attempt: Attempt;
  step: number;
  onExit: () => void;
}) {
  const stages = ["Count", "Remove", "Reconcile"];
  return (
    <Stack spacing={1.5}>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ alignItems: "baseline" }}>
        <Box sx={{ flexGrow: 1 }}>
          <Typography variant="h4" component="h1">
            Close {attempt.ref ?? "the register"}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Started by {attempt.started_by} on {formatShopDateTime(attempt.started_at)}
            {attempt.recounts > 0 ? ` · recounted ${attempt.recounts}×` : ""}
          </Typography>
        </Box>
        <Button onClick={onExit}>Back to the register</Button>
      </Stack>

      {attempt.started_by_another_user ? (
        <Alert severity="info" data-testid="resume-banner">
          This close was started by {attempt.started_by} on{" "}
          {formatShopDateTime(attempt.started_at)}. You can carry it on, or recount the drawer.
        </Alert>
      ) : null}

      <Stack direction="row" spacing={2} aria-label="Close steps">
        {stages.map((label, index) => {
          const number = index + 1;
          const current = number === step;
          return (
            <Typography
              key={label}
              variant="body2"
              aria-current={current ? "step" : undefined}
              data-testid={current ? "current-step" : undefined}
              sx={{
                fontWeight: current ? 700 : 400,
                color: current ? "text.primary" : "text.secondary",
              }}
            >
              {current ? `${number} · ${label}` : `${number} ${label}`}
            </Typography>
          );
        })}
      </Stack>
    </Stack>
  );
}

/** A labelled amount, right where the operator is looking at it. */
function Figure({
  label,
  amount,
  testId,
}: {
  label: string;
  amount: string;
  testId: string;
}) {
  return (
    <Stack spacing={0.5}>
      <Typography variant="caption" color="text.secondary">
        {label}
      </Typography>
      <Typography variant="h6" component="p" data-testid={testId} sx={{ fontVariantNumeric: "tabular-nums" }}>
        <Money amount={amount} />
      </Typography>
    </Stack>
  );
}

/**
 * Download — the app fetches the protected PDF and saves it itself (frontend §7, close spec §5.1).
 *
 * A plain download link of `/api/close/{session}/report.pdf` is handed to whatever download manager
 * the browser runs; a manager that re-requests the URL on its own carries no cookie and reads the
 * `401` (a live install's "Ghost Downloader for Browser" did exactly that). So the file is fetched
 * through the app's client, turned into a `blob:` URL — which a manager declines, because it is not
 * an `http(s)` URL — and saved under the name the server gave it.
 *
 * A failure takes the §4 table's path for its status: a 401 is the app's sign-in redirect, a 403 the
 * inline refusal, a 5xx or a request that never landed the offline banner with Retry. The record
 * stays on screen throughout — the close is committed whatever happens to its file.
 */
function ReportDownload({
  record,
  testId,
  size = "medium",
}: {
  record: RecordRow;
  testId: string;
  size?: "small" | "medium";
}) {
  const downloading = useMutation({
    mutationFn: () => fetchReportFile(record.session_id),
    onSuccess: (file) => saveFile(file, record.report_filename),
  });

  return (
    <Box>
      <Button
        size={size}
        onClick={() => downloading.mutate()}
        disabled={downloading.isPending}
        data-testid={testId}
      >
        Download
      </Button>
      <ErrorPanel error={downloading.error} onRetry={() => downloading.mutate()} />
    </Box>
  );
}

/**
 * Write again — the accountant's file written from the immutable record (close spec §5.2).
 *
 * The record is the file's only input, so a retry is a write and never a repair of the close. It
 * sits beside the notice it clears: disabled while the write runs, gone with the notice once the
 * answer says the file landed, and carrying the new sentence when the write failed again. There is
 * no dismiss anywhere, because hiding a notice does not write the file (frontend §7). A transport
 * failure takes the §4 table's path, like the report's own download.
 */
function ReportRetry({
  record,
  testId,
  size = "medium",
  onWritten,
}: {
  record: RecordRow;
  testId: string;
  size?: "small" | "medium";
  /** The answer, so a caller holding the record in state can render the written row (§5.2). */
  onWritten?: (record: RecordRow) => void;
}) {
  const queryClient = useQueryClient();
  const retrying = useMutation({
    mutationFn: () => writeReportFileAgain(record.session_id),
    onSuccess: async (updated) => {
      replaceRecordRow(queryClient, record, updated);
      onWritten?.(updated);
      await invalidateResources(queryClient, "closeRegister", "closeSession");
    },
  });

  return (
    <Box>
      <Button
        size={size}
        onClick={() => retrying.mutate()}
        disabled={retrying.isPending}
        data-testid={testId}
      >
        Write again
      </Button>
      <ErrorPanel error={retrying.error} onRetry={() => retrying.mutate()} />
    </Box>
  );
}

/**
 * Replace one record row in the cached close reads with the answer (spec §5.2).
 *
 * The retry answers the row the server now holds, so the screens that already carry the old one
 * are updated before the re-read: the entry read's closed list and one session's detail. The
 * invalidation that follows is what makes a second device's change land too (§6).
 */
function replaceRecordRow(
  queryClient: QueryClient,
  previous: RecordRow,
  updated: RecordRow,
): void {
  queryClient.setQueryData<CloseRegister>(resourceKey("closeRegister"), (register) =>
    register === undefined
      ? register
      : {
          ...register,
          closed: {
            ...register.closed,
            results: register.closed.results.map((row) =>
              row.id === updated.id ? updated : row,
            ),
          },
        },
  );
  queryClient.setQueryData<SessionDetail>(
    resourceKey("closeSession", { session: previous.session_id }),
    (detail) => (detail === undefined ? detail : { ...detail, record: updated }),
  );
}

/** Saves fetched bytes under the name the server gave them, through a `blob:` URL (§7). */
function saveFile(file: Blob, filename: string): void {
  const url = URL.createObjectURL(file);
  try {
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    // Some browsers start the save only for an anchor that is in the document.
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    // Revoked once the click has handed the URL to the browser — on the next task, because a
    // browser that starts the save lazily would otherwise read a revoked URL. A `blob:` URL leaked
    // for one task is cheaper than an empty file.
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}

/** The closed state a successful commit renders: the record's figures and its report (PRD §4.4). */
function ClosedState({
  record,
  onDone,
  onRecordUpdated,
}: {
  record: RecordRow;
  onDone: () => void;
  onRecordUpdated: (record: RecordRow) => void;
}) {
  return (
    <Stack spacing={2} data-testid="closed-state">
      <Box>
        <Typography variant="h4" component="h1">
          Session {record.ref} closed
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Closed by {record.closed_by} on {formatShopDateTime(record.closed_at)} — the session and
          its sales cannot be edited or voided.
        </Typography>
      </Box>

      <Alert severity="success" data-testid="closed-notice">
        {record.ref} is posted. Counted <Money amount={record.counted_total} /> against expected{" "}
        <Money amount={record.expected_cash} /> — {record.direction}{" "}
        <Money amount={absoluteMoney(record.difference)} />.
      </Alert>

      {/* A failed side-effect says so; a written file says nothing (spec §5.2, frontend §7). The
          retry sits beside the notice it clears, and there is no dismiss (spec §5.2). */}
      {record.report_file_error === null ? null : (
        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={2}
          sx={{ alignItems: "center" }}
        >
          <Alert severity="warning" data-testid="closed-report-error" sx={{ flex: 1 }}>
            The accountant&rsquo;s file was not written: {record.report_file_error}
          </Alert>
          <ReportRetry record={record} testId="report-retry" onWritten={onRecordUpdated} />
        </Stack>
      )}

      <Paper sx={{ p: 2 }} data-testid="closed-record">
        <Stack direction={{ xs: "column", sm: "row" }} spacing={4}>
          <Figure label="Opening float" amount={record.opening_float} testId="closed-opening-float" />
          <Figure label="Counted" amount={record.counted_total} testId="closed-counted" />
          <Figure label="Kept float" amount={record.kept_float} testId="closed-kept-float" />
          <Figure label="Expected" amount={record.expected_cash} testId="closed-expected" />
          <Figure
            label={`Difference (${record.direction})`}
            amount={absoluteMoney(record.difference)}
            testId="closed-difference"
          />
        </Stack>
        {record.reason === null ? null : (
          <Typography variant="body2" color="text.secondary" data-testid="closed-reason" sx={{ mt: 2 }}>
            Reason: {record.reason}
          </Typography>
        )}
        <Typography variant="caption" color="text.secondary">
          Recounts: {record.recounts}
        </Typography>
      </Paper>

      <Stack direction="row" spacing={2} sx={{ alignItems: "center" }}>
        <Button
          component="a"
          variant="contained"
          href={reportUrl(record.session_id)}
          target="_blank"
          rel="noopener noreferrer"
          data-testid="report-link"
        >
          Open the close report
        </Button>
        <ReportDownload record={record} testId="report-download" />
        <Button onClick={onDone}>Back to the register</Button>
      </Stack>
    </Stack>
  );
}
