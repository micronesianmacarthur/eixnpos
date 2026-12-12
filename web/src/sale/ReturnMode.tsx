/**
 * Return mode — `/sale?mode=return&sale=<number>` (PRD §10; sales-manager §7 hand-off).
 *
 * A return pays money back against a sale that has already been counted, so the screen is
 * manager-only, requires a reason and never invents a figure the server will honour. It loads
 * `POST /api/sales/{number}/return/preview` for the remaining quantities and the suggested split,
 * reads the original sale's header through the shared receipt payload (`GET …/receipt`), and posts
 * `POST /api/sales/{number}/return` with every line's quantity, its restock toggle, the operator's
 * refunds **only when they re-allocated**, and an idempotency key (sales spec §5-§6).
 *
 * Two refusals are answers about an input rather than about the screen: `409 over_return` names the
 * line whose quantity changed under the operator and binds to that line's field, and `422
 * refund_mismatch` carries both figures and binds to the refund panel. Both leave the form exactly
 * as it was (frontend.md §4, §7).
 *
 * Success shows the posted `RET-` document and leaves the mode; the original sale is never touched
 * (PRD §10.5).
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Divider from "@mui/material/Divider";
import FormControlLabel from "@mui/material/FormControlLabel";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources, useResourceQuery } from "../api/query";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { formatShopDateTime } from "../time/time";
import {
  fetchReceipt,
  fetchReturnPreview,
  postReturn,
  type ReturnLinePreview,
  type ReturnRequest,
  type ReturnReversal,
} from "./api";
import { ConfirmDialog } from "./ConfirmDialog";
import {
  hasSelection,
  quantityIssue,
  refundInputsOf,
  refundTotal,
  refundsToPost,
  returnPayload,
  returnedValue,
  splitRefund,
  type RefundInputs,
} from "./return";
import { ShortcutsDialog } from "./ShortcutsDialog";
import { TENDER_LABELS, TENDER_METHODS } from "./tender";

export function ReturnMode({ saleNumber }: { saleNumber: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  // The preview is the eligibility read: it answers 409/403 in the server's own words when the
  // sale can no longer be returned (sales spec §5). The receipt is the sale's header as the till
  // already renders it — the preview carries the returnable lines, not the original date/operator.
  const preview = useResourceQuery("returnPreview", () => fetchReturnPreview(saleNumber), {
    number: saleNumber,
  });
  const sale = useResourceQuery("receipt", () => fetchReceipt(saleNumber), { number: saleNumber });

  const [quantities, setQuantities] = useState<Record<number, string>>({});
  const [restock, setRestockState] = useState<Record<number, boolean>>({});
  // `null` means the panel still holds the server's suggestion; the first keystroke in a refund
  // row makes the operator's allocation explicit and stops it tracking the quantities (§10.4).
  const [allocation, setAllocation] = useState<RefundInputs | null>(null);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [leaveOpen, setLeaveOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [posted, setPosted] = useState<ReturnReversal | null>(null);

  const intent = useIntentKey("sales.return");

  const posting = useMutation({
    mutationFn: (input: { number: string; body: ReturnRequest; key: string }) =>
      postReturn(input.number, input.body, input.key),
    onSuccess: (result) => {
      intent.end();
      setPosted(result);
      // The return moved stock, released credit and posted into the session.
      void invalidateResources(
        queryClient,
        "receipt",
        "handoff",
        "dashboard",
        "stock",
        "tradingSession",
      );
    },
  });

  const lines = preview.data?.lines ?? [];
  const returned = returnedValue(lines, quantities);
  const suggestion = preview.data ? splitRefund(preview.data.suggested_refunds, returned) : [];
  const inputs: RefundInputs = allocation ?? refundInputsOf(suggestion);
  const total = refundTotal(inputs);
  const edited = allocation !== null;
  const methods = TENDER_METHODS.filter((method) => inputs[method] !== undefined);

  const quantityOf = (line: ReturnLinePreview) => quantities[line.line_id] ?? "0";
  const restockOf = (line: ReturnLinePreview) => restock[line.line_id] ?? true;

  function setQuantity(line: ReturnLinePreview, value: string) {
    setQuantities((previous) => ({ ...previous, [line.line_id]: value }));
    setNotice(null);
    if (posting.isError) {
      posting.reset();
    }
  }

  function setRestock(line: ReturnLinePreview, value: boolean) {
    setRestockState((previous) => ({ ...previous, [line.line_id]: value }));
  }

  function setRefund(method: string, value: string) {
    setAllocation({ ...inputs, [method]: value });
    setNotice(null);
    if (posting.isError) {
      posting.reset();
    }
  }

  function refreshSale() {
    void preview.refetch();
    void sale.refetch();
  }

  function post() {
    if (posting.isPending || posted !== null || preview.data === undefined) {
      return;
    }
    if (!hasSelection(lines, quantities)) {
      setNotice("Select at least one line to return.");
      return;
    }
    const invalid = lines.find((line) => quantityIssue(line, quantityOf(line)) !== null);
    if (invalid) {
      setNotice(`Fix the quantity for ${invalid.sku} ${invalid.name}.`);
      return;
    }
    if (reason.trim() === "") {
      setReasonError("A reason is required.");
      return;
    }
    setNotice(null);
    setReasonError(null);
    posting.mutate({
      number: saleNumber,
      body: returnPayload(
        preview.data,
        quantities,
        restock,
        refundsToPost(inputs, edited),
        reason.trim(),
      ),
      key: intent.key(),
    });
  }

  function leave() {
    // Back to the sale in Sales manager, where the hand-off came from.
    void navigate(`/sales-manager?sale=${encodeURIComponent(saleNumber)}`);
  }

  // PRD §11: return mode reuses the till's map — Ctrl+Enter posts, Esc abandons after a
  // confirmation, and `?` opens the same overlay the sell screen shows.
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      const typing =
        target !== null &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);

      if (event.key === "?" && !typing && !event.ctrlKey && !event.metaKey) {
        event.preventDefault();
        setShortcutsOpen(true);
        return;
      }
      if (event.key === "Enter" && event.ctrlKey) {
        if (leaveOpen || shortcutsOpen) {
          return;
        }
        event.preventDefault();
        post();
        return;
      }
      if (event.key !== "Escape" || leaveOpen || shortcutsOpen || posting.isPending) {
        return;
      }
      event.preventDefault();
      if (posted !== null) {
        leave();
        return;
      }
      setLeaveOpen(true);
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  const presented = posting.error ? presentApiError(posting.error) : null;
  // 409 over_return names the line whose remaining quantity the operator crossed; the message is
  // the server's ("X has 1.000 left to return; 2.000 was requested.") and belongs on that field.
  const overReturn =
    presented?.code === "over_return"
      ? { lineId: Number(presented.fields.line_id), message: presented.message }
      : null;
  // 422 refund_mismatch carries both figures; the sentence belongs to the refund panel.
  const refundMismatch = presented?.code === "refund_mismatch" ? presented : null;
  const reasonFieldMessage =
    presented?.surface === "fields" && refundMismatch === null
      ? presented.fields.reason
      : undefined;

  if (posted !== null) {
    return <PostedReturn reversal={posted} onDone={leave} />;
  }

  return (
    <Stack spacing={2}>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ alignItems: "baseline" }}>
        <Box sx={{ flexGrow: 1 }}>
          <Typography variant="h4" component="h1">
            Return sale {saleNumber}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Manager only. A return posts its own RET- document into the session that is open now;
            the original sale is not changed.
          </Typography>
        </Box>
        <Button onClick={() => setLeaveOpen(true)}>Leave return mode (Esc)</Button>
      </Stack>

      <ErrorPanel
        error={preview.error}
        onRefresh={refreshSale}
        emptyState={
          <Alert severity="warning">Sale {saleNumber} cannot be returned from here.</Alert>
        }
      />
      {preview.isPending ? (
        <Typography variant="body2" color="text.secondary" aria-busy="true">
          Loading the sale…
        </Typography>
      ) : preview.data ? (
        <>
          <Paper sx={{ p: 2 }} data-testid="return-preview">
            <Stack spacing={1.5}>
              <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
                <Typography variant="body2" data-testid="return-sale-number">
                  <strong>{sale.data?.number ?? preview.data.sale_reference}</strong>
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  {sale.data ? formatShopDateTime(sale.data.at) : "—"}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  {sale.data?.cashier ?? "—"}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  {sale.data?.customer ?? "Walk-in"}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  Session {sale.data?.session_ref ?? "—"}
                </Typography>
              </Stack>

              <Typography variant="caption" color="text.secondary">
                The return posts into {preview.data.session_reference}, the session open now.
              </Typography>

              <Divider />

              {overReturn ? <ErrorPanel error={posting.error} onRefresh={refreshSale} /> : null}

              <Table size="small" aria-label="Returnable lines">
                <TableHead>
                  <TableRow>
                    <TableCell>Item</TableCell>
                    <TableCell align="right">Sold</TableCell>
                    <TableCell align="right">Returned</TableCell>
                    <TableCell align="right">Remaining</TableCell>
                    <TableCell align="right">Return qty</TableCell>
                    <TableCell align="right">Return to stock</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {preview.data.lines.map((line) => {
                    const nothingLeft = hasNothingRemaining(line.qty_remaining);
                    const serverMessage =
                      overReturn?.lineId === line.line_id ? overReturn.message : undefined;
                    const message = serverMessage ?? quantityIssue(line, quantityOf(line)) ?? undefined;
                    return (
                      <TableRow key={line.line_id} data-testid={`return-line-${line.sku}`}>
                        <TableCell>
                          <Typography variant="body2">{line.name}</Typography>
                          <Typography variant="caption" color="text.secondary">
                            {line.sku}
                          </Typography>
                        </TableCell>
                        <TableCell align="right">{formatQuantity(line.qty_sold)}</TableCell>
                        <TableCell align="right">{formatQuantity(line.qty_returned)}</TableCell>
                        <TableCell align="right">
                          {formatQuantity(line.qty_remaining)}
                        </TableCell>
                        <TableCell align="right">
                          {nothingLeft ? (
                            // A fully returned line cannot be selected (PRD §10.2): no field and
                            // no toggle, because there is nothing left to send.
                            <Typography variant="body2" color="text.secondary">
                              Nothing left
                            </Typography>
                          ) : (
                            <TextField
                              id={`return-qty-${line.sku}`}
                              value={quantityOf(line)}
                              size="small"
                              variant="standard"
                              onChange={(event) => setQuantity(line, event.target.value)}
                              error={message !== undefined}
                              helperText={message}
                              slotProps={{
                                htmlInput: {
                                  inputMode: "decimal",
                                  "aria-label": `Return quantity for ${line.name}`,
                                },
                              }}
                              sx={{ width: 96 }}
                            />
                          )}
                        </TableCell>
                        <TableCell align="right">
                          <FormControlLabel
                            label="Return to stock"
                            sx={{ m: 0 }}
                            control={
                              <Switch
                                id={`restock-${line.sku}`}
                                size="small"
                                checked={restockOf(line)}
                                disabled={nothingLeft}
                                onChange={(event) =>
                                  setRestock(line, event.target.checked)
                                }
                                slotProps={{
                                  input: {
                                    "aria-label": `Return ${line.name} to stock`,
                                  },
                                }}
                              />
                            }
                          />
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </Stack>
          </Paper>

          <Paper sx={{ p: 2 }} data-testid="return-refunds">
            <Stack spacing={1.5}>
              <Typography variant="subtitle1" component="h2">
                Refund
              </Typography>
              <Typography variant="body2" color="text.secondary">
                The split mirrors the original tenders pro-rata; you may move any part of it to
                another method before posting.
              </Typography>

              {refundMismatch ? <ErrorPanel error={posting.error} /> : null}

              <Stack spacing={1}>
                {methods.map((method) => (
                  <Stack
                    key={method}
                    direction={{ xs: "column", sm: "row" }}
                    spacing={2}
                    sx={{ alignItems: { sm: "center" }, justifyContent: "space-between" }}
                  >
                    <Typography variant="body2">{TENDER_LABELS[method]}</Typography>
                    <TextField
                      id={`refund-${method}`}
                      value={inputs[method] ?? ""}
                      placeholder="0.00"
                      size="small"
                      variant="standard"
                      onChange={(event) => setRefund(method, event.target.value)}
                      error={refundMismatch !== null}
                      slotProps={{
                        htmlInput: {
                          inputMode: "decimal",
                          "aria-label": `Refund amount ${TENDER_LABELS[method]}`,
                        },
                      }}
                      sx={{ width: 140 }}
                    />
                  </Stack>
                ))}
                {methods.length === 0 ? (
                  <Typography variant="body2" color="text.secondary">
                    Nothing has been selected to refund yet.
                  </Typography>
                ) : null}
              </Stack>

              {methods.includes("ON_ACCOUNT") ? (
                <Typography variant="caption" color="text.secondary" data-testid="refund-credit">
                  On account reversals release credit only up to the customer&apos;s outstanding
                  balance; any excess is forced to cash and recorded with that explanation (PRD
                  §10.4).
                </Typography>
              ) : null}

              <Divider />

              <Stack direction="row" spacing={2} sx={{ justifyContent: "space-between" }}>
                <Typography variant="subtitle1">Returned value</Typography>
                <Typography variant="body1" data-testid="returned-value">
                  <Money amount={returned} />
                </Typography>
              </Stack>
              <Stack direction="row" spacing={2} sx={{ justifyContent: "space-between" }}>
                <Typography variant="subtitle1">Refund total</Typography>
                <Typography variant="body1" data-testid="refund-total">
                  <Money amount={total} />
                </Typography>
              </Stack>
              {total !== returned ? (
                <Typography variant="body2" color="error" data-testid="refund-difference">
                  The refunds do not match the returned lines yet — the server refuses a mismatch.
                </Typography>
              ) : null}
            </Stack>
          </Paper>

          <Card>
            <CardContent>
              <Stack spacing={2}>
                <Typography variant="subtitle1" component="h2">
                  Why is this being returned?
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  The reason is recorded on the RET- document and cannot be changed afterwards.
                </Typography>
                {presented && overReturn === null && refundMismatch === null ? (
                  <ErrorPanel error={posting.error} onRetry={post} onRefresh={refreshSale} />
                ) : null}
                {notice ? (
                  <Alert severity="warning" onClose={() => setNotice(null)}>
                    {notice}
                  </Alert>
                ) : null}
                <UppercaseTextField
                  name="reason"
                  label="Reason"
                  value={reason}
                  onValueChange={(value) => {
                    setReason(value);
                    setReasonError(null);
                    if (posting.isError) {
                      posting.reset();
                    }
                  }}
                  multiline
                  minRows={2}
                  error={reasonError !== null || reasonFieldMessage !== undefined}
                  helperText={reasonError ?? reasonFieldMessage ?? "Required."}
                  fullWidth
                />
                <Stack direction="row" spacing={2} sx={{ justifyContent: "flex-end" }}>
                  <Button onClick={() => setLeaveOpen(true)}>Back</Button>
                  <Button variant="contained" onClick={post} disabled={posting.isPending}>
                    Post return (Ctrl+Enter)
                  </Button>
                </Stack>
              </Stack>
            </CardContent>
          </Card>
        </>
      ) : null}

      <ConfirmDialog
        open={leaveOpen}
        title="Leave return mode?"
        message="Nothing has been returned and nothing has changed. The sale stays as it is."
        confirmLabel="Leave"
        onClose={() => setLeaveOpen(false)}
        onConfirm={() => {
          setLeaveOpen(false);
          leave();
        }}
      />

      <ShortcutsDialog open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
    </Stack>
  );
}

/** `"0.000"` → true. The remaining quantity is the server's 3dp string, never a JS number. */
function hasNothingRemaining(quantity: string): boolean {
  return /^0+(?:\.0+)?$/.test(quantity.trim());
}

/** The posted document, in place of the form: the RET- number, what went back and how (§10.5). */
function PostedReturn({
  reversal,
  onDone,
}: {
  reversal: ReturnReversal;
  onDone: () => void;
}) {
  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h4" component="h1">
          Return {reversal.reference} posted
        </Typography>
        <Typography variant="body2" color="text.secondary">
          The original sale is unchanged. Its &ldquo;partially returned&rdquo; state is read from
          this document.
        </Typography>
      </Box>

      <Alert severity="success" data-testid="return-posted">
        {reversal.reference} posted into {reversal.session_reference} —{" "}
        <Money amount={reversal.refund_total} /> refunded against sale{" "}
        {reversal.original_sale_reference}.
      </Alert>

      <Paper sx={{ p: 2 }} data-testid="return-posted-document">
        <Stack spacing={1.5}>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <Typography variant="body2" data-testid="return-posted-number">
              <strong>{reversal.reference}</strong>
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {formatShopDateTime(reversal.at)}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Original {reversal.original_sale_reference}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Session {reversal.session_reference}
            </Typography>
          </Stack>

          <Divider />

          <Typography variant="subtitle2" component="h2">
            Lines returned
          </Typography>
          <Table size="small" aria-label="Returned lines">
            <TableHead>
              <TableRow>
                <TableCell>Item</TableCell>
                <TableCell align="right">Qty</TableCell>
                <TableCell align="right">Unit cost</TableCell>
                <TableCell align="right">Stock</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {reversal.lines.map((line) => (
                <TableRow key={line.id} data-testid={`posted-line-${line.sku}`}>
                  <TableCell>
                    <Typography variant="body2">{line.name}</Typography>
                    <Typography variant="caption" color="text.secondary">
                      {line.sku}
                    </Typography>
                  </TableCell>
                  <TableCell align="right">{formatQuantity(line.qty)}</TableCell>
                  <TableCell align="right">
                    <Money amount={line.unit_cost} />
                  </TableCell>
                  <TableCell align="right">
                    {line.restock ? "Back to stock" : "Not restocked"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>

          <Divider />

          <Typography variant="subtitle2" component="h2">
            Money back
          </Typography>
          <Stack spacing={0.5} data-testid="return-posted-refunds">
            {reversal.refunds.map((refund) => (
              <Stack
                key={refund.id}
                direction="row"
                spacing={2}
                sx={{ justifyContent: "space-between" }}
              >
                <Typography variant="body2">
                  {TENDER_LABELS[refund.method as keyof typeof TENDER_LABELS] ?? refund.method}
                </Typography>
                <Typography variant="body2">
                  <Money amount={refund.amount} />
                </Typography>
              </Stack>
            ))}
          </Stack>

          {reversal.refunds.map((refund) =>
            refund.note === null ? null : (
              // PRD §10.4's own explanation, on the row that is about that money (decision S8).
              <Alert severity="info" key={`note-${refund.id}`} data-testid="refund-note">
                {refund.note}
              </Alert>
            ),
          )}

          <Stack direction="row" spacing={2} sx={{ justifyContent: "space-between" }}>
            <Typography variant="subtitle1">Refunded</Typography>
            <Typography variant="h5" component="p" data-testid="return-posted-total">
              <Money amount={reversal.refund_total} />
            </Typography>
          </Stack>

          <Typography variant="caption" color="text.secondary">
            Reason: {reversal.reason}
          </Typography>
        </Stack>
      </Paper>

      <Stack direction="row" spacing={2}>
        <Button component={Link} to={`/receipt/${reversal.original_sale_reference}`}>
          Open the original receipt
        </Button>
        <Button variant="contained" onClick={onDone}>
          Done — back to Sales manager
        </Button>
      </Stack>
    </Stack>
  );
}
