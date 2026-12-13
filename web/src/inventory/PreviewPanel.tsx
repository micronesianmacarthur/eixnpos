/**
 * The posting confirmation (inventory-adjustments PRD §1.3, §3, §4; spec §3, §8).
 *
 * `POST …/preview` is the one read that reveals expected, counted, difference, the cost hint and
 * the value — the blind sheet is not inverted here, a separate manager-only endpoint answers it
 * (ADR 0024 §3). This panel is the confirmation §1.3 asks for: it names how many lines will post,
 * the net quantity and the net value, and it warns about every blocker before anyone commits.
 *
 * A gain needs a stated cost (ADR 0020). The server prefills the newest layer's cost as
 * `unit_cost_hint`; saving it re-counts that one line with the same measurement plus the cost —
 * the only route that writes a line — and the preview is re-read. A blocked post (`422
 * adjustment_blocked`) is rendered against the rows that caused it, while the sheet stays open on
 * the same screen (PRD §3).
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources } from "../api/query";
import { Money, useMoney } from "../money/Money";
import { formatQuantity, parseQuantity } from "../quantity/quantity";
import { coverageLabel } from "./adjustmentRules";
import {
  blockersFrom,
  countAdjustmentLine,
  postAdjustment,
  type AdjustmentBlocker,
  type AdjustmentLine,
  type AdjustmentPreview,
  type AdjustmentPreviewLine,
} from "./adjustmentsApi";

export function PreviewPanel({
  adjustmentId,
  lines,
  preview,
  previewError,
  onRetry,
  onClose,
  onPosted,
  openPost,
}: {
  adjustmentId: number;
  /** The sheet's own rows, for the write payload a cost change re-sends (the blind fields stay unread). */
  lines: readonly AdjustmentLine[];
  preview: AdjustmentPreview | null;
  previewError: unknown;
  onRetry: () => void;
  onClose: () => void;
  onPosted: () => void;
  /** A `?mode=post` deep link opens the confirmation with the post action in reach. */
  openPost: boolean;
}) {
  const queryClient = useQueryClient();
  const intent = useIntentKey("inventory.adjustment");
  const { format } = useMoney();
  const [costs, setCosts] = useState<Record<number, string>>({});

  const refresh = (): void => {
    void invalidateResources(
      queryClient,
      "adjustmentPreview",
      "adjustment",
      "adjustments",
    );
  };

  const saveCost = useMutation({
    mutationFn: ({ line, cost }: { line: AdjustmentPreviewLine; cost: string }) => {
      const source = lines.find((row) => row.id === line.line_id);
      if (source === undefined || source.counted_qty === null) {
        throw new Error("A cost needs the line it belongs to.");
      }
      return countAdjustmentLine(adjustmentId, {
        product_id: source.product_id,
        counted_qty: source.counted_qty,
        ...(source.cause_code === null ? {} : { cause_code: source.cause_code }),
        ...(source.note === null ? {} : { note: source.note }),
        unit_cost: cost.trim(),
      });
    },
    onSuccess: (_body, variables) => {
      setCosts((current) => {
        const next = { ...current };
        delete next[variables.line.line_id];
        return next;
      });
      refresh();
    },
  });

  const post = useMutation({
    mutationFn: () => postAdjustment(adjustmentId, intent.key()),
    onSuccess: () => {
      intent.end();
      refresh();
      onPosted();
    },
  });

  const presented = post.error ? presentApiError(post.error) : null;
  const refused = post.error ? blockersFrom(post.error) : [];
  const blocked = refused.length > 0;

  // A fresh preview supersedes a refusal: the lines it named have been re-measured or re-costed,
  // so the previous post's blockers must not stay bound to the old figures.
  useEffect(() => {
    post.reset();
    // `preview` is the only input: it changes when a count, a reset or a cost save re-reads it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preview]);
  const panelBlockers: AdjustmentBlocker[] = preview?.blockers ?? [];
  const headerBlockers = [...panelBlockers, ...refused].filter((row) => row.line_id === null);

  const money = (amount: string | null): string =>
    amount === null ? "—" : format === null ? "…" : format(amount);

  return (
    <Paper sx={{ p: 2 }} data-testid="preview-panel">
      <Stack spacing={2}>
        <Stack
          direction={{ xs: "column", md: "row" }}
          spacing={2}
          sx={{ justifyContent: "space-between", alignItems: { md: "flex-start" } }}
        >
          <Stack spacing={0.5}>
            <Typography variant="h6" component="h2">
              Posting confirmation
            </Typography>
            <Typography variant="body2" color="text.secondary">
              The figures below are what posting will apply. Nobody has posted anything yet.
            </Typography>
            {preview === null ? null : (
              <Stack direction="row" spacing={3} data-testid="preview-totals">
                <Typography variant="body2">
                  {preview.counted} counted · {preview.not_counted} not counted
                </Typography>
                <Typography variant="body2" data-testid="preview-net-qty">
                  Net quantity: {formatQuantity(preview.net_qty)}
                </Typography>
                <Typography variant="body2" data-testid="preview-net-value">
                  Net value: {preview.net_value === null ? "—" : <Money amount={preview.net_value} />}
                </Typography>
              </Stack>
            )}
          </Stack>
          <Stack direction="row" spacing={1}>
            <Button onClick={onClose} disabled={post.isPending} data-testid="close-preview">
              Back to the sheet
            </Button>
            <Button
              variant="contained"
              onClick={() => post.mutate()}
              disabled={
                post.isPending ||
                preview === null ||
                preview.counted === 0 ||
                panelBlockers.length > 0
              }
              autoFocus={openPost}
              data-testid="post-count"
            >
              {post.isPending ? "Posting…" : "Post count"}
            </Button>
          </Stack>
        </Stack>

        {presented === null ? null : (
          <Alert severity="error" data-testid="post-error">
            {presented.message}
          </Alert>
        )}
        {headerBlockers.length === 0 ? null : (
          <Stack spacing={1} data-testid="preview-blocker-header">
            {headerBlockers.map((blocker) => (
              <Alert severity="error" key={`${blocker.code}-${blocker.message}`}>
                {blocker.message}
              </Alert>
            ))}
          </Stack>
        )}

        {previewError ? (
          <ErrorPanel error={previewError} onRetry={onRetry} />
        ) : preview === null ? (
          <Stack spacing={1} data-testid="preview-loading">
            <Skeleton height={32} />
            <Skeleton height={32} />
            <Skeleton height={32} />
          </Stack>
        ) : (
          <Table size="small" aria-label="Posting confirmation" sx={{ fontVariantNumeric: "tabular-nums" }}>
            <TableHead>
              <TableRow>
                <TableCell>Product</TableCell>
                <TableCell align="right">Expected</TableCell>
                <TableCell align="right">Counted</TableCell>
                <TableCell align="right">Difference</TableCell>
                <TableCell align="right">Unit cost</TableCell>
                <TableCell align="right">Value</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {preview.lines.map((line) => {
                const counted = line.state === "COUNTED";
                const gain = counted && line.difference_qty !== null && parseQuantity(line.difference_qty).gt(0);
                return (
                  <TableRow key={line.line_id} data-testid={`preview-line-${line.line_id}`}>
                    <TableCell>
                      {line.name} · {line.sku}
                    </TableCell>
                    <TableCell align="right">
                      {line.expected_qty === null ? "—" : formatQuantity(line.expected_qty)}
                    </TableCell>
                    <TableCell align="right">
                      {line.counted_qty === null ? "Not counted" : formatQuantity(line.counted_qty)}
                    </TableCell>
                    <TableCell align="right">
                      {line.difference_qty === null ? "—" : formatQuantity(line.difference_qty)}
                    </TableCell>
                    <TableCell align="right">
                      {gain ? (
                        <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end", alignItems: "center" }}>
                          <TextField
                            size="small"
                            type="text"
                            inputMode="decimal"
                            label="Cost"
                            value={costs[line.line_id] ?? line.unit_cost ?? line.unit_cost_hint ?? ""}
                            onChange={(event) =>
                              setCosts((current) => ({
                                ...current,
                                [line.line_id]: event.target.value,
                              }))
                            }
                            slotProps={{ inputLabel: { shrink: true } }}
                            sx={{ width: 110 }}
                            data-testid={`cost-${line.line_id}`}
                          />
                          <Button
                            size="small"
                            onClick={() =>
                              saveCost.mutate({
                                line,
                                cost: costs[line.line_id] ?? line.unit_cost ?? line.unit_cost_hint ?? "",
                              })
                            }
                            disabled={saveCost.isPending}
                            data-testid={`save-cost-${line.line_id}`}
                          >
                            Save cost
                          </Button>
                        </Stack>
                      ) : line.unit_cost === null ? (
                        "—"
                      ) : (
                        money(line.unit_cost)
                      )}
                    </TableCell>
                    <TableCell align="right">{money(line.value)}</TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}

        {preview === null ? null : (
          <Stack spacing={1}>
            {preview.lines
              .filter(
                (line) =>
                  line.blockers.length > 0 ||
                  refused.some((row) => row.line_id === line.line_id),
              )
              .map((line) => (
                <Stack
                  key={`blockers-${line.line_id}`}
                  spacing={0.5}
                  data-testid={`preview-blocker-${line.line_id}`}
                >
                  {[...line.blockers, ...refused.filter((row) => row.line_id === line.line_id)].map(
                    (blocker) => (
                      <Alert severity="error" key={`${line.line_id}-${blocker.code}-${blocker.message}`}>
                        {blocker.message}
                      </Alert>
                    ),
                  )}
                </Stack>
              ))}
          </Stack>
        )}

        {saveCost.error ? <ErrorPanel error={saveCost.error} /> : null}

        {preview === null ? null : (
          <Box>
            <Typography variant="caption" color="text.secondary" data-testid="preview-coverage">
              {coverageLabel(preview.counted, preview.lines.length)} · posting writes the counted
              lines only.
            </Typography>
          </Box>
        )}
        {blocked ? (
          <Typography variant="body2" color="error" data-testid="post-blocked-note">
            Nothing was posted. Correct the lines above and post again.
          </Typography>
        ) : null}
      </Stack>
    </Paper>
  );
}
