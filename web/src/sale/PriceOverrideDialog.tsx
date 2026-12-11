/**
 * The line's price override (PRD §4.2: "Price override: replaces unit price; requires the
 * permission or supervisor approval").
 *
 * This dialog only replaces the figure on the line. The authorisation is not decided here: a
 * cashier's override is refused by the server unless the completion carries a `PRICE_OVERRIDE`
 * approval, which the till collects through `ApprovalDialog` before submitting (users PRD §4.1).
 * Keeping the two apart is what lets a manager override a price with no modal at all.
 */

import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import Big from "big.js";
import { useEffect, useState } from "react";

import { Money } from "../money/Money";
import { isMoneyString } from "../money/money";
import type { CartLine } from "./cart";

export function PriceOverrideDialog({
  line,
  onConfirm,
  onClose,
}: {
  /** The line being repriced, or `null` while the dialog is closed. */
  line: CartLine | null;
  onConfirm: (line: CartLine, price: string) => void;
  onClose: () => void;
}) {
  const [draft, setDraft] = useState("");
  const [invalid, setInvalid] = useState(false);

  useEffect(() => {
    setDraft(line?.unitPrice ?? "");
    setInvalid(false);
  }, [line]);

  if (line === null) {
    return null;
  }

  function commit() {
    const text = draft.trim();
    if (!isMoneyString(text) || new Big(text).lte(0)) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    onConfirm(line as CartLine, new Big(text).toFixed(2));
  }

  return (
    <Dialog
      open={line !== null}
      onClose={onClose}
      maxWidth="xs"
      fullWidth
      aria-labelledby="price-override-title"
    >
      <DialogTitle id="price-override-title">Override the price — {line.name}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2" color="text.secondary">
            Catalogue price <Money amount={line.cataloguePrice} />. The line is charged at the price
            you set; a cashier&apos;s override needs a manager&apos;s approval when the sale
            completes.
          </Typography>
          <TextField
            id="price-override"
            name="price-override"
            label="New unit price"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                commit();
              }
            }}
            autoFocus
            inputMode="decimal"
            slotProps={{ htmlInput: { inputMode: "decimal" } }}
            error={invalid}
            helperText={invalid ? "Enter a price like 4.50." : undefined}
            size="small"
            fullWidth
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={commit}>
          Set price
        </Button>
      </DialogActions>
    </Dialog>
  );
}
