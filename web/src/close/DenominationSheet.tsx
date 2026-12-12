/**
 * The count sheet, drawn from reference data (PRD §2, §3, §18): one row per denomination, coins
 * first, a quantity field, the row's subtotal and the running total underneath.
 *
 * The same component serves step 1 (what is in the drawer) and step 2 (what leaves it), because the
 * PRD says the second step "shows the same denomination shape as step 1, with the counted
 * quantities as context". `mode` only changes the field's id, label and test id; nothing else about
 * the sheet differs, so the two steps cannot drift apart.
 *
 * The total is local arithmetic and nothing more (frontend.md §5): it is never submitted and never
 * compared with an expected figure — the server's summary is the only authority on that, and it is
 * a later step (PRD §2, §UI "blind count").
 */

import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";

import { Money } from "../money/Money";
import type { SheetDenomination } from "./api";
import { parseCount, quantityText, rowAmount } from "./close";

export function DenominationSheet({
  rows,
  quantities,
  onChange,
  mode,
  counted,
  totalLabel,
  total,
  totalTestId,
  errors,
  onBack,
}: {
  rows: SheetDenomination[];
  quantities: Record<number, string>;
  onChange: (denomination: number, value: string) => void;
  /** `count` is step 1's sheet, `remove` is step 2's (PRD §2-§3). */
  mode: "count" | "remove";
  /** Step 2 renders the counted quantity as context beside the removal (PRD §3). */
  counted?: Record<number, string>;
  totalLabel: string;
  total: string;
  totalTestId: string;
  /** Server `fields` errors, by denomination id (the `removal_exceeds_count` binding). */
  errors?: Record<number, string>;
  /** Shift+Enter: back one step (PRD §UI). Step 1 has nowhere back to, so it passes nothing. */
  onBack?: () => void;
}) {
  // Enter walks the sheet: one tab stop per denomination, Enter moving to the next row (PRD §UI).
  // The ids are deterministic (`count-12`, `remove-12`), so the next field is found by id rather
  // than by collecting refs the field would have to hand back.
  const noun = mode === "count" ? "Counted quantity" : "Removal quantity";
  const column = mode === "count" ? "Count" : "Remove";

  return (
    <Paper sx={{ p: 2 }} data-testid={`${mode}-sheet`}>
      <Stack spacing={1.5}>
        <Table size="small" aria-label={mode === "count" ? "Cash count sheet" : "Cash removal sheet"}>
          <TableHead>
            <TableRow>
              <TableCell>Denomination</TableCell>
              {counted ? <TableCell align="right">Counted</TableCell> : null}
              <TableCell align="right">{column}</TableCell>
              <TableCell align="right">Amount</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row, index) => {
              const value = quantityText(quantities, row.id);
              const message = errors?.[row.id];
              return (
                <TableRow key={row.id} data-testid={`${mode}-row-${row.id}`}>
                  <TableCell>
                    <Typography variant="body2">{row.label}</Typography>
                  </TableCell>
                  {counted ? (
                    <TableCell align="right" data-testid={`${mode}-counted-${row.id}`}>
                      {quantityText(counted, row.id)}
                    </TableCell>
                  ) : null}
                  <TableCell align="right">
                    <TextField
                      id={`${mode}-${row.id}`}
                      value={value}
                      size="small"
                      variant="standard"
                      onChange={(event) => {
                        // Whole numbers only: no sign, no decimal point, no pasted letters (§2).
                        onChange(row.id, event.target.value.replace(/[^0-9]/g, ""));
                      }}
                      error={message !== undefined}
                      helperText={message}
                      onKeyDown={(event) => {
                        if (event.key !== "Enter") {
                          return;
                        }
                        event.preventDefault();
                        if (event.shiftKey) {
                          onBack?.();
                          return;
                        }
                        const nextRow = rows[index + 1];
                        const next = nextRow
                          ? document.getElementById(`${mode}-${nextRow.id}`)
                          : document.getElementById(`${mode}-continue`);
                        next?.focus();
                      }}
                      slotProps={{
                        htmlInput: {
                          inputMode: "numeric",
                          "aria-label": `${noun} for ${row.label}`,
                        },
                      }}
                      sx={{ width: 96 }}
                    />
                  </TableCell>
                  <TableCell align="right" sx={{ fontVariantNumeric: "tabular-nums" }}>
                    <Money amount={rowAmount(row, value)} />
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>

        <Stack direction="row" spacing={2} sx={{ alignItems: "baseline", justifyContent: "space-between" }}>
          <Typography variant="subtitle1">{totalLabel}</Typography>
          <Typography
            variant="h4"
            component="p"
            data-testid={totalTestId}
            aria-live="polite"
            sx={{ fontVariantNumeric: "tabular-nums" }}
          >
            <Money amount={total} />
          </Typography>
        </Stack>

        {rows.some((row) => parseCount(quantityText(quantities, row.id)) === null) ? (
          <Typography variant="caption" color="error">
            Quantities are whole numbers — an empty field counts as zero.
          </Typography>
        ) : null}
      </Stack>
    </Paper>
  );
}
