/**
 * The cart and its sticky footer (PRD §2, §4; frontend.md §5).
 *
 * Every figure in the footer is a **display hint**: it is what the operator is about to ring, and
 * the authoritative figures come back from completion and are what the receipt prints. That is why
 * the caption says so out loud. The arithmetic is exact because the hint is `qty × price −
 * discount` (a tax-inclusive price), never a float (ADR 0013).
 *
 * A line's quantity and its one discount are edited in place; a quantity commits on Enter or when
 * the field is left, which is what PRD §11's "Enter confirms a qty edit" means. Removal asks first.
 */

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import IconButton from "@mui/material/IconButton";
import InputAdornment from "@mui/material/InputAdornment";
import MenuItem from "@mui/material/MenuItem";
import Paper from "@mui/material/Paper";
import Select from "@mui/material/Select";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableContainer from "@mui/material/TableContainer";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { IconPencil, IconTrash } from "@tabler/icons-react";
import Big from "big.js";
import { useEffect, useState, type KeyboardEvent, type RefObject } from "react";

import { isMoneyString } from "../money/money";
import { Money, useMoney } from "../money/Money";
import { isQuantityString, parseQuantity, toQuantitySubmission } from "../quantity/quantity";
import type { CustomerHit } from "./api";
import {
  isPriceOverridden,
  lineTotals,
  type CartLine,
  type CartTotals,
  type Discount,
  type DiscountKind,
} from "./cart";

type Props = {
  lines: readonly CartLine[];
  customer: CustomerHit | null;
  totals: CartTotals;
  /** What the tender split still owes — the cart and the panel share one settlement. */
  amountDue: string;
  /** The cash line's change: never anything for a card, cheque or on-account line. */
  changeDue: string;
  cashReceived: string;
  onCashReceivedChange: (value: string) => void;
  cashError: string | null;
  qtyError: (line: CartLine, index: number) => string | undefined;
  onQtyCommit: (key: string, qty: string) => void;
  onDiscountCommit: (key: string, discount: Discount) => void;
  onPriceOverride: (line: CartLine) => void;
  onRemove: (line: CartLine) => void;
  onOpenCustomer: () => void;
  onOpenTenders: () => void;
  onComplete: () => void;
  completing: boolean;
  registerQtyInput: (key: string, node: HTMLInputElement | null) => void;
  onFocusLine: (key: string) => void;
  /** `F5`'s target: the screen owns the shortcut, the panel owns the field (PRD §11). */
  cashInputRef: RefObject<HTMLInputElement | null>;
};

export function CartPanel({
  lines,
  customer,
  totals,
  amountDue,
  changeDue,
  cashReceived,
  onCashReceivedChange,
  cashError,
  qtyError,
  onQtyCommit,
  onDiscountCommit,
  onPriceOverride,
  onRemove,
  onOpenCustomer,
  onOpenTenders,
  onComplete,
  completing,
  registerQtyInput,
  onFocusLine,
  cashInputRef,
}: Props) {
  const { format } = useMoney();
  const cash = cashReceived.trim();
  const cashIsValid = cash === "" || isMoneyString(cash);

  return (
    <Paper sx={{ display: "flex", flexDirection: "column", minWidth: 0 }}>
      <Stack
        direction="row"
        spacing={1.5}
        sx={{ px: 2, py: 1.5, alignItems: "center", borderBottom: 1, borderColor: "divider" }}
      >
        <Box sx={{ flexGrow: 1 }}>
          <Typography variant="subtitle2" component="h2">
            Cart
          </Typography>
          <Typography variant="body2" color="text.secondary" data-testid="customer-summary">
            {customer === null ? (
              "Customer: Walk-in"
            ) : (
              <>
                Customer: {customer.name}
                {customer.credit_enabled ? (
                  <>
                    {" — credit balance "}
                    <Money amount={customer.credit_balance} />
                    {", "}
                    <Money amount={customer.available_credit} /> available
                  </>
                ) : (
                  " — no credit account"
                )}
              </>
            )}
          </Typography>
        </Box>
        <Button size="small" onClick={onOpenCustomer}>
          {customer === null ? "Add customer" : "Change customer"}
        </Button>
      </Stack>

      <TableContainer sx={{ flexGrow: 1 }}>
        <Table size="small" aria-label="Sale cart">
          <TableHead>
            <TableRow>
              <TableCell>SKU</TableCell>
              <TableCell>Item</TableCell>
              <TableCell align="right">Qty</TableCell>
              <TableCell align="right">Unit price</TableCell>
              <TableCell>Discount</TableCell>
              <TableCell align="right">Line total</TableCell>
              <TableCell />
            </TableRow>
          </TableHead>
          <TableBody>
            {lines.length === 0 ? (
              <TableRow>
                <TableCell colSpan={7}>
                  <Typography variant="body2" color="text.secondary" sx={{ py: 2 }}>
                    The cart is empty. Search for a product, or pick one from the recents.
                  </Typography>
                </TableCell>
              </TableRow>
            ) : (
              lines.map((line, index) => (
                <TableRow key={line.key} data-testid={`cart-line-${line.sku}`}>
                  <TableCell>{line.sku}</TableCell>
                  <TableCell>{line.name}</TableCell>
                  <TableCell align="right">
                    <QuantityCell
                      line={line}
                      error={qtyError(line, index)}
                      onCommit={(qty) => onQtyCommit(line.key, qty)}
                      registerInput={(node) => registerQtyInput(line.key, node)}
                      onFocus={() => onFocusLine(line.key)}
                    />
                  </TableCell>
                  <TableCell align="right">
                    <Stack
                      direction="row"
                      spacing={0.5}
                      sx={{ alignItems: "center", justifyContent: "flex-end" }}
                    >
                      <Money amount={line.unitPrice} />
                      <IconButton
                        size="small"
                        aria-label={`Override the price for ${line.name}`}
                        onClick={() => onPriceOverride(line)}
                      >
                        <IconPencil size={16} />
                      </IconButton>
                    </Stack>
                    {isPriceOverridden(line) ? (
                      <Typography variant="caption" color="warning.main" component="p">
                        overridden
                      </Typography>
                    ) : null}
                  </TableCell>
                  <TableCell>
                    <DiscountCell
                      line={line}
                      onCommit={(discount) => onDiscountCommit(line.key, discount)}
                    />
                  </TableCell>
                  <TableCell align="right" data-testid={`line-total-${line.sku}`}>
                    {format === null ? "…" : format(lineTotals(line).lineTotal)}
                  </TableCell>
                  <TableCell align="right">
                    <IconButton
                      size="small"
                      aria-label={`Remove ${line.name}`}
                      onClick={() => onRemove(line)}
                    >
                      <IconTrash size={18} />
                    </IconButton>
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </TableContainer>

      <Box
        data-testid="cart-footer"
        sx={{
          position: "sticky",
          bottom: 0,
          zIndex: 1,
          borderTop: 1,
          borderColor: "divider",
          bgcolor: "background.paper",
          p: 2,
        }}
      >
        <Stack spacing={1.5}>
          <Stack direction="row" sx={{ justifyContent: "space-between" }}>
            <Typography variant="body2" color="text.secondary">
              Subtotal (hint)
            </Typography>
            <Money amount={totals.subtotal} />
          </Stack>
          <Stack direction="row" sx={{ justifyContent: "space-between" }}>
            <Typography variant="body2" color="text.secondary">
              Discounts
            </Typography>
            <Money amount={totals.discounts} />
          </Stack>
          <Stack
            direction="row"
            sx={{ justifyContent: "space-between", alignItems: "baseline" }}
          >
            <Typography variant="subtitle1">Total (hint)</Typography>
            <Typography variant="h4" component="p" data-testid="cart-total">
              <Money amount={totals.total} />
            </Typography>
          </Stack>

          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <Stack spacing={1} sx={{ flexGrow: 1 }}>
              <TextField
                id="cash-received"
                label="Cash received"
                name="cash-received"
                inputMode="decimal"
                size="small"
                value={cashReceived}
                onChange={(event) => onCashReceivedChange(event.target.value)}
                error={cashError !== null || !cashIsValid}
                helperText={
                  cashError ??
                  (cashIsValid
                    ? "The cash line of the split. Leave blank to tender what is left."
                    : "Enter an amount like 20.00.")
                }
                slotProps={{ htmlInput: { inputMode: "decimal" } }}
                inputRef={cashInputRef}
                fullWidth
              />
              <Button size="small" variant="outlined" onClick={onOpenTenders}>
                Split the payment (F4)
              </Button>
            </Stack>
            <Stack sx={{ minWidth: 180 }}>
              <Typography variant="body2" color="text.secondary">
                Amount still due
              </Typography>
              <Typography variant="body1" data-testid="amount-due">
                <Money amount={amountDue} />
              </Typography>
              <Typography variant="body2" color="text.secondary">
                Change due
              </Typography>
              <Typography variant="body1" data-testid="change-due">
                <Money amount={changeDue} />
              </Typography>
            </Stack>
          </Stack>

          <Button
            variant="contained"
            size="large"
            onClick={onComplete}
            disabled={completing || lines.length === 0}
          >
            Complete sale (Ctrl+Enter)
          </Button>
          <Typography variant="caption" color="text.secondary">
            These totals are a guide. The sale&apos;s own figures come back from completion and are
            what the receipt states.
          </Typography>
        </Stack>
      </Box>
    </Paper>
  );
}

function QuantityCell({
  line,
  error,
  onCommit,
  registerInput,
  onFocus,
}: {
  line: CartLine;
  error: string | undefined;
  onCommit: (qty: string) => void;
  registerInput: (node: HTMLInputElement | null) => void;
  onFocus: () => void;
}) {
  const [draft, setDraft] = useState(line.qty);
  const [invalid, setInvalid] = useState(false);

  useEffect(() => {
    setDraft(line.qty);
    setInvalid(false);
  }, [line.qty]);

  function commit() {
    const text = draft.trim();
    if (!isQuantityString(text) || parseQuantity(text).lte(0)) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    onCommit(toQuantitySubmission(text));
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Enter") {
      // PRD §11: Enter confirms a qty edit and leaves the operator in the field.
      event.preventDefault();
      commit();
    }
  }

  const message = invalid ? "Enter a quantity above zero." : error;

  return (
    <TextField
      id={`qty-${line.key}`}
      value={draft}
      size="small"
      variant="standard"
      onChange={(event) => setDraft(event.target.value)}
      onBlur={commit}
      onKeyDown={onKeyDown}
      onFocus={onFocus}
      inputRef={registerInput}
      error={message !== undefined}
      helperText={message}
      slotProps={{
        htmlInput: {
          inputMode: "decimal",
          "aria-label": `Quantity for ${line.name}`,
        },
      }}
      sx={{ width: 88 }}
    />
  );
}

const DISCOUNT_NONE = "none";

function DiscountCell({
  line,
  onCommit,
}: {
  line: CartLine;
  onCommit: (discount: Discount) => void;
}) {
  const [kind, setKind] = useState<DiscountKind | typeof DISCOUNT_NONE>(
    line.discount?.kind ?? DISCOUNT_NONE,
  );
  const [value, setValue] = useState(line.discount?.value ?? "");
  const [invalid, setInvalid] = useState(false);

  useEffect(() => {
    setKind(line.discount?.kind ?? DISCOUNT_NONE);
    setValue(line.discount?.value ?? "");
    setInvalid(false);
  }, [line.discount]);

  function commit() {
    if (kind === DISCOUNT_NONE) {
      setInvalid(false);
      onCommit(null);
      return;
    }
    const text = value.trim();
    if (kind === "pct") {
      const percent = /^\d{1,3}(?:\.\d{1,2})?$/.test(text) ? new Big(text) : null;
      if (percent === null || percent.gt(100)) {
        setInvalid(true);
        return;
      }
      setInvalid(false);
      onCommit({ kind, value: percent.toFixed(2) });
      return;
    }
    if (!isMoneyString(text) || new Big(text).lte(0)) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    onCommit({ kind, value: new Big(text).toFixed(2) });
  }

  return (
    <Stack direction="row" spacing={1} sx={{ alignItems: "center", minWidth: 190 }}>
      <Select
        size="small"
        value={kind}
        onChange={(event) => {
          const next = event.target.value as DiscountKind | typeof DISCOUNT_NONE;
          setKind(next);
          setInvalid(false);
          if (next === DISCOUNT_NONE) {
            setValue("");
            onCommit(null);
          }
        }}
        inputProps={{ "aria-label": `Discount type for ${line.name}` }}
        sx={{ width: 110 }}
      >
        <MenuItem value={DISCOUNT_NONE}>None</MenuItem>
        <MenuItem value="pct">Percent</MenuItem>
        <MenuItem value="amount">Amount</MenuItem>
      </Select>
      {kind === DISCOUNT_NONE ? null : (
        <TextField
          id={`discount-${line.key}`}
          value={value}
          size="small"
          variant="standard"
          onChange={(event) => setValue(event.target.value)}
          onBlur={commit}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              commit();
            }
          }}
          error={invalid}
          helperText={invalid ? (kind === "pct" ? "0–100." : "An amount above zero.") : undefined}
          slotProps={{
            htmlInput: {
              inputMode: "decimal",
              "aria-label": `Discount value for ${line.name}`,
            },
            input: {
              endAdornment: (
                <InputAdornment position="end">{kind === "pct" ? "%" : ""}</InputAdornment>
              ),
            },
          }}
          sx={{ width: 90 }}
        />
      )}
    </Stack>
  );
}
