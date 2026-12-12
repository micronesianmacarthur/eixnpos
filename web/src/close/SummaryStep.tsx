/**
 * Step 3 — the reconciliation summary, and the first screen in the flow that knows expected cash
 * (PRD §4.1, §UI "the difference in step 3 is the largest element on the page").
 *
 * Everything rendered here is the server's summary payload: the cash walk itemised so the
 * arithmetic can be checked by eye, the takings by method (cash compared, the rest informational),
 * the denomination table and the difference as `counted - expected` with its direction restated.
 * The screen adds no figure of its own and never adjusts the counted total (PRD §10).
 *
 * A non-zero difference needs a written reason before it can be accepted (PRD §4.3); a zero
 * difference offers Close session alone.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Typography from "@mui/material/Typography";

import { ErrorSurface } from "../api/ErrorPanel";
import type { PresentedError } from "../api/errors";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { Money } from "../money/Money";
import { formatShopDateTime } from "../time/time";
import type { Summary } from "./api";
import { absoluteMoney } from "./close";

export function SummaryStep({
  summary,
  reason,
  onReasonChange,
  reasonError,
  onRecount,
  onClose,
  onCloseAnyway,
  onDiscard,
  committing,
  commitError,
  onRefresh,
}: {
  summary: Summary;
  reason: string;
  onReasonChange: (value: string) => void;
  /** The field's own message: local validation or the server's `reason_required` (PRD §4.3). */
  reasonError: string | null;
  onRecount: () => void;
  onClose: () => void;
  onCloseAnyway: () => void;
  onDiscard: () => void;
  committing: boolean;
  commitError: PresentedError | null;
  onRefresh: () => void;
}) {
  const balanced = summary.direction === "BALANCED";
  const serverReasonError =
    commitError?.code === "reason_required" ? commitError.message : null;
  // A 409 is the state changing under the screen, not a field: the §4 table's conflict panel.
  const conflict = commitError !== null && commitError.surface === "conflict";

  return (
    <Stack spacing={2} data-testid="summary">
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ alignItems: "baseline" }}>
        <Typography variant="h5" component="h2">
          Step 3 · Reconcile and close {summary.ref ?? ""}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Opened {formatShopDateTime(summary.opened_at)} by {summary.opened_by}
        </Typography>
      </Stack>

      {conflict ? <ErrorSurface presented={commitError} onRefresh={onRefresh} /> : null}

      <Paper
        sx={{ p: 3, textAlign: "center" }}
        data-testid="difference"
        aria-label={`Difference ${summary.direction}`}
      >
        <Typography variant="overline" color="text.secondary">
          Difference
        </Typography>
        <Typography variant="h2" component="p" sx={{ fontWeight: 700 }}>
          {summary.direction === "BALANCED" ? "BALANCED" : summary.direction}{" "}
          <Money amount={absoluteMoney(summary.difference)} />
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Counted <Money amount={summary.counted_total} /> against expected{" "}
          <Money amount={summary.expected_cash} /> — the counted figure is never adjusted.
        </Typography>
      </Paper>

      <Paper sx={{ p: 2 }} data-testid="cash-walk">
        <Stack spacing={1}>
          <Typography variant="subtitle1" component="h3">
            Cash walk
          </Typography>
          <Table size="small" aria-label="Cash walk">
            <TableBody>
              <WalkRow label="Opening float" testId="walk-opening-float" amount={summary.opening_float} />
              <WalkRow label="+ Cash tenders" testId="walk-cash-tendered" amount={summary.cash_tendered} />
              <WalkRow label="− Cash refunded" testId="walk-cash-refunded" amount={summary.cash_refunded} />
              <WalkRow
                label={`+ Cash payments received on account (${summary.payments_count})`}
                testId="walk-payments"
                amount={summary.payments_received}
              />
              <WalkRow label="= Expected cash" testId="walk-expected" amount={summary.expected_cash} strong />
              <WalkRow label="Counted cash" testId="walk-counted" amount={summary.counted_total} strong />
              <WalkRow label="Difference" testId="walk-difference" amount={summary.difference} strong />
            </TableBody>
          </Table>
          <Typography variant="caption" color="text.secondary">
            Summary as of {formatShopDateTime(summary.as_of)}.
          </Typography>
        </Stack>
      </Paper>

      <Paper sx={{ p: 2 }} data-testid="takings">
        <Stack spacing={1}>
          <Typography variant="subtitle1" component="h3">
            Takings by method
          </Typography>
          <Table size="small" aria-label="Takings by method">
            <TableHead>
              <TableRow>
                <TableCell>Method</TableCell>
                <TableCell align="right">Tendered</TableCell>
                <TableCell align="right">Refunded</TableCell>
                <TableCell align="right">Net</TableCell>
                <TableCell align="right">Count</TableCell>
                <TableCell>Compared</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {summary.takings.map((row) => (
                <TableRow key={row.method} data-testid={`takings-${row.method}`}>
                  <TableCell>{methodLabel(row.method)}</TableCell>
                  <TableCell align="right">
                    <Money amount={row.tendered} />
                  </TableCell>
                  <TableCell align="right">
                    <Money amount={row.refunded} />
                  </TableCell>
                  <TableCell align="right">
                    <Money amount={row.net} />
                  </TableCell>
                  <TableCell align="right">{row.count}</TableCell>
                  <TableCell>
                    {row.informational ? "Expected only" : "Yes — the drawer"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Typography variant="caption" color="text.secondary">
            Only cash is compared with the drawer; card, cheque and on-account takings are
            informational (PRD §4.1).
          </Typography>
        </Stack>
      </Paper>

      <Paper sx={{ p: 2 }} data-testid="summary-denominations">
        <Stack spacing={1}>
          <Typography variant="subtitle1" component="h3">
            Denominations counted, removed and kept
          </Typography>
          <Table size="small" aria-label="Denominations counted, removed and kept">
            <TableHead>
              <TableRow>
                <TableCell>Denomination</TableCell>
                <TableCell align="right">Counted</TableCell>
                <TableCell align="right">Removed</TableCell>
                <TableCell align="right">Kept</TableCell>
                <TableCell align="right">Counted amount</TableCell>
                <TableCell align="right">Removed amount</TableCell>
                <TableCell align="right">Kept amount</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {summary.denominations.map((line) => (
                <TableRow key={line.denomination_id} data-testid={`summary-line-${line.denomination_id}`}>
                  <TableCell>{line.label}</TableCell>
                  <TableCell align="right">{line.counted_qty}</TableCell>
                  <TableCell align="right">{line.removed_qty}</TableCell>
                  <TableCell align="right">{line.kept_qty}</TableCell>
                  <TableCell align="right">
                    <Money amount={line.counted_amount} />
                  </TableCell>
                  <TableCell align="right">
                    <Money amount={line.removed_amount} />
                  </TableCell>
                  <TableCell align="right">
                    <Money amount={line.kept_amount} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Stack>
      </Paper>

      <Paper sx={{ p: 2 }} data-testid="summary-actions">
        <Stack spacing={2}>
          {balanced ? (
            <Alert severity="success">
              The drawer balances — close the session to post its sales.
            </Alert>
          ) : (
            <>
              <Alert severity="warning">
                The drawer does not balance. Accept the difference with a reason, or recount.
              </Alert>
              <UppercaseTextField
                name="reason"
                label="Reason for the difference"
                value={reason}
                onValueChange={onReasonChange}
                multiline
                minRows={2}
                fullWidth
                error={reasonError !== null || serverReasonError !== null}
                helperText={
                  reasonError ?? serverReasonError ?? "Required — up to 500 characters."
                }
              />
            </>
          )}

          {commitError !== null && !conflict && serverReasonError === null ? (
            <ErrorSurface presented={commitError} />
          ) : null}

          <Stack direction="row" spacing={2} sx={{ justifyContent: "flex-end" }}>
            <Button onClick={onDiscard} disabled={committing}>
              Discard this close
            </Button>
            <Button onClick={onRecount} disabled={committing}>
              Recount
            </Button>
            {balanced ? (
              <Button
                variant="contained"
                onClick={onClose}
                disabled={committing}
                data-testid="close-session"
              >
                Close session
              </Button>
            ) : (
              <Button
                variant="contained"
                color="warning"
                onClick={onCloseAnyway}
                disabled={committing}
                data-testid="close-anyway"
              >
                Close anyway
              </Button>
            )}
          </Stack>
        </Stack>
      </Paper>
    </Stack>
  );
}

/** One line of the cash walk: the label, the server's amount, and the row's own test id. */
function WalkRow({
  label,
  testId,
  amount,
  strong = false,
}: {
  label: string;
  testId: string;
  amount: string;
  strong?: boolean;
}) {
  return (
    <TableRow data-testid={testId}>
      <TableCell sx={{ fontWeight: strong ? 600 : 400 }}>{label}</TableCell>
      <TableCell align="right" sx={{ fontWeight: strong ? 600 : 400 }}>
        <Money amount={amount} />
      </TableCell>
    </TableRow>
  );
}

/** The server's method vocabulary in the operator's words (the sale screen's own mapping). */
function methodLabel(method: string): string {
  switch (method) {
    case "CASH":
      return "Cash";
    case "CARD":
      return "Card";
    case "CHEQUE":
      return "Cheque";
    case "ON_ACCOUNT":
      return "On account";
    default:
      return method;
  }
}
