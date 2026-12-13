/**
 * A posted or cancelled count document (inventory-adjustments PRD §7, §8; spec §2, §8).
 *
 * The same route as the sheet, read-only: a final document publishes expected, counted,
 * difference and the unit cost a gain carried, and it opens on **differences only** — a zero
 * difference is a confirmation and a `NOT COUNTED` line is a skip, so neither is a variance
 * (ADR 0023). The two wider views (`not counted`, `all`) are one control each and live in the URL,
 * so the opening view is also the bookmarkable one.
 *
 * Nothing here writes: a posted adjustment is immutable and a cancelled one is final (PRD §1.4).
 */

import Chip from "@mui/material/Chip";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import Typography from "@mui/material/Typography";
import { Link as RouterLink } from "react-router";
import Button from "@mui/material/Button";

import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { formatShopDateTime } from "../time/time";
import {
  causeLabel,
  coverageLabel,
  linesForShow,
  scopeLabel,
  stateBadge,
  type DocumentShow,
} from "./adjustmentRules";
import type { AdjustmentDetail, AdjustmentLine } from "./adjustmentsApi";

export function DocumentView({
  detail,
  categoryName,
  show,
  onShow,
}: {
  detail: AdjustmentDetail;
  categoryName: string | null;
  show: DocumentShow;
  onShow: (show: DocumentShow) => void;
}) {
  const adjustment = detail.adjustment;
  const badge = stateBadge(adjustment.state);
  const visible = linesForShow(detail.lines, show);

  return (
    <Stack spacing={2} data-testid="count-document">
      <Paper sx={{ p: 2 }}>
        <Stack
          direction={{ xs: "column", md: "row" }}
          spacing={2}
          sx={{ justifyContent: "space-between", alignItems: { md: "flex-start" } }}
        >
          <Stack spacing={0.5}>
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Typography variant="h5" component="h2" sx={{ fontFamily: "monospace" }}>
                {adjustment.reference ?? "Stock count"}
              </Typography>
              <Chip size="small" label={badge.label} color={badge.color} />
            </Stack>
            <Typography variant="body2" color="text.secondary">
              {scopeLabel(adjustment.scope_kind, categoryName)} · default cause{" "}
              {causeLabel(adjustment.default_cause)} · started by {adjustment.started_by_name} on{" "}
              {formatShopDateTime(adjustment.started_at)}
            </Typography>
            {adjustment.posted_at === null ? null : (
              <Typography variant="body2" color="text.secondary" data-testid="posted-meta">
                Posted by {adjustment.posted_by_name} on {formatShopDateTime(adjustment.posted_at)}
              </Typography>
            )}
            {adjustment.cancelled_at === null ? null : (
              <Typography variant="body2" color="text.secondary" data-testid="cancelled-meta">
                Cancelled on {formatShopDateTime(adjustment.cancelled_at)}
                {adjustment.cancel_reason === null ? "" : ` · ${adjustment.cancel_reason}`}
              </Typography>
            )}
            <Typography variant="body2" data-testid="document-coverage">
              {coverageLabel(adjustment.counted, adjustment.lines)}
            </Typography>
            {adjustment.note === null ? null : (
              <Typography variant="body2" color="text.secondary" data-testid="document-note">
                Note: {adjustment.note}
              </Typography>
            )}
          </Stack>
          <Button
            component={RouterLink}
            to="/inventory/adjustments/report"
            data-testid="document-report"
          >
            Variance report
          </Button>
        </Stack>
      </Paper>

      <Paper sx={{ p: 2 }} data-testid="document-filters">
        <ToggleButtonGroup
          size="small"
          exclusive
          value={show}
          onChange={(_event, next: DocumentShow | null) => {
            if (next !== null) {
              onShow(next);
            }
          }}
          aria-label="Which lines to show"
        >
          <ToggleButton value="differences" data-testid="show-differences">
            Differences
          </ToggleButton>
          <ToggleButton value="not_counted" data-testid="show-not-counted">
            Not counted
          </ToggleButton>
          <ToggleButton value="all" data-testid="show-all">
            All
          </ToggleButton>
        </ToggleButtonGroup>
      </Paper>

      <Paper data-testid="document-lines">
        <Table size="small" aria-label="Document lines" sx={{ fontVariantNumeric: "tabular-nums" }}>
          <TableHead>
            <TableRow>
              <TableCell>Product</TableCell>
              <TableCell align="right">Expected</TableCell>
              <TableCell align="right">Counted</TableCell>
              <TableCell align="right">Difference</TableCell>
              <TableCell align="right">Unit cost</TableCell>
              <TableCell>Cause</TableCell>
              <TableCell>Note</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {visible.map((line) => (
              <DocumentRow key={line.id} line={line} />
            ))}
          </TableBody>
        </Table>
        {visible.length === 0 ? (
          <Typography
            variant="body2"
            color="text.secondary"
            sx={{ p: 3 }}
            data-testid="document-empty"
          >
            {show === "differences"
              ? "No line differed on this sheet."
              : show === "not_counted"
                ? "Every line on this sheet was counted."
                : "This sheet has no lines."}
          </Typography>
        ) : null}
      </Paper>
    </Stack>
  );
}

function DocumentRow({ line }: { line: AdjustmentLine }) {
  const counted = line.state === "COUNTED";
  return (
    <TableRow data-testid={`document-line-${line.id}`}>
      <TableCell>
        {line.name} · {line.sku}
        {line.is_archived ? " (archived)" : ""}
      </TableCell>
      <TableCell align="right">
        {line.expected_qty == null ? "—" : formatQuantity(line.expected_qty)}
      </TableCell>
      <TableCell align="right">
        {counted && line.counted_qty !== null ? formatQuantity(line.counted_qty) : "Not counted"}
      </TableCell>
      <TableCell align="right">
        {line.difference_qty == null ? "—" : formatQuantity(line.difference_qty)}
      </TableCell>
      <TableCell align="right">
        {line.unit_cost == null ? "—" : <Money amount={line.unit_cost} />}
      </TableCell>
      <TableCell>{causeLabel(line.cause_code)}</TableCell>
      <TableCell>{line.note ?? "—"}</TableCell>
    </TableRow>
  );
}
