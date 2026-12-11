/**
 * The quantity prompt a non-stock product opens (PRD §3.2: "the qty prompt is available for
 * variable-weight and token products").
 *
 * A stocked product adds at 1; a weighed or token product rarely does, so the till asks before the
 * line exists rather than after. The value is validated as a 3dp quantity string and is never a
 * JS number (frontend.md §5).
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import TextField from "@mui/material/TextField";
import { useEffect, useState } from "react";

import { isQuantityString, parseQuantity, toQuantitySubmission } from "../quantity/quantity";
import type { SearchHit } from "./api";

export function QuantityPromptDialog({
  product,
  onConfirm,
  onClose,
}: {
  product: SearchHit | null;
  onConfirm: (qty: string) => void;
  onClose: () => void;
}) {
  const [value, setValue] = useState("1");
  const [invalid, setInvalid] = useState(false);

  useEffect(() => {
    if (product) {
      setValue("1");
      setInvalid(false);
    }
  }, [product]);

  if (product === null) {
    return null;
  }

  function confirm() {
    const text = value.trim();
    if (!isQuantityString(text) || parseQuantity(text).lte(0)) {
      setInvalid(true);
      return;
    }
    onConfirm(toQuantitySubmission(text));
  }

  return (
    <Dialog open onClose={onClose} maxWidth="xs" fullWidth aria-labelledby="qty-prompt-title">
      <DialogTitle id="qty-prompt-title">{product.name}</DialogTitle>
      <DialogContent>
        <Alert severity="info" sx={{ mb: 2 }}>
          {product.sku} is not a unit item — enter the quantity being sold.
        </Alert>
        <TextField
          id="quantity-prompt"
          label="Quantity"
          name="quantity"
          value={value}
          autoFocus
          fullWidth
          onChange={(event) => {
            setValue(event.target.value);
            setInvalid(false);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              confirm();
            }
          }}
          error={invalid}
          helperText={invalid ? "Enter a quantity above zero." : "Up to three decimal places."}
          slotProps={{ htmlInput: { inputMode: "decimal" } }}
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={confirm}>
          Add to cart
        </Button>
      </DialogActions>
    </Dialog>
  );
}
