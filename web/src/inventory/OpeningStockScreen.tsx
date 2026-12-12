/**
 * `/opening-stock` — the manual migration path (inventory PRD §5, spec §6).
 *
 * One batch on an **existing active stocked** product: `POST /api/products/{id}/opening-stock`
 * writes one `OPENING_STOCK` FIFO layer at the entered cost, its movement and the on-hand
 * increment, under the product's row lock. It creates no catalogue row and refuses an archived
 * or non-stock product — both are the server's refusals, bound here to the field or shown beside
 * the form.
 *
 * The bulk path is an **ops command**, not a screen (PRD §5: CSV import is create-only): the
 * footnote names the command and its columns, and v1 has no upload widget.
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ErrorPanel, ErrorSurface } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources } from "../api/query";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { Money } from "../money/Money";
import { formatQuantity, isQuantityString, toQuantitySubmission } from "../quantity/quantity";
import { formatShopDateTime } from "../time/time";
import { StockedProductSearch } from "./StockedProductSearch";
import type { Product } from "./api";
import { addOpeningStock, type OpeningStockResult } from "./stockApi";

export function OpeningStockScreen() {
  const queryClient = useQueryClient();
  const intent = useIntentKey("inventory.opening_stock");

  const [item, setItem] = useState<Product | null>(null);
  const [qty, setQty] = useState("");
  const [cost, setCost] = useState("");
  const [note, setNote] = useState("");
  const [result, setResult] = useState<OpeningStockResult | null>(null);

  const post = useMutation({
    mutationFn: () => {
      if (item === null) {
        throw new Error("Opening stock needs a product.");
      }
      const quantity = qty.trim();
      return addOpeningStock(
        item.id,
        {
          qty: isQuantityString(quantity) ? toQuantitySubmission(quantity) : quantity,
          unit_cost: cost.trim(),
          ...(note.trim() === "" ? {} : { note: note.trim() }),
        },
        intent.key(),
      );
    },
    onSuccess: (answer) => {
      intent.end();
      setResult(answer);
      setQty("");
      setCost("");
      setNote("");
      void invalidateResources(queryClient, "products", "product", "valuation", "productSearch");
    },
  });

  const presented = post.error ? presentApiError(post.error) : null;
  const fields = presented?.surface === "fields" ? presented.fields : {};
  const fieldError = (name: string): string | undefined => fields[name];

  return (
    <Stack spacing={2}>
      <Stack spacing={0.5}>
        <Typography variant="h4" component="h1">
          Opening stock
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Opening balance for a product already in the catalogue. It is reported separately from
          supplier receiving.
        </Typography>
      </Stack>

      {result ? (
        <Alert severity="success" data-testid="opening-stock-result">
          Opening stock added — {formatQuantity(result.layer.qty)} of {result.product.name} at{" "}
          <Money amount={result.layer.unit_cost} /> · layer #{result.layer.id} · on hand now{" "}
          {formatQuantity(result.product.on_hand_qty)} ·{" "}
          {formatShopDateTime(result.layer.at)}
        </Alert>
      ) : null}

      <Paper sx={{ p: 2 }} data-testid="opening-stock-form">
        <Stack spacing={2} sx={{ maxWidth: 720 }}>
          <Typography variant="h6" component="h2">
            Add a batch
          </Typography>

          {item === null ? (
            <StockedProductSearch label="Product" onPick={setItem} />
          ) : (
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Chip label={`${item.sku} ${item.name}`} data-testid="opening-stock-product" />
              <Typography variant="body2" color="text.secondary">
                On hand: {formatQuantity(item.on_hand_qty)}
              </Typography>
              <Button size="small" onClick={() => setItem(null)} data-testid="change-opening-product">
                Change
              </Button>
            </Stack>
          )}

          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            <TextField
              label="Quantity"
              size="small"
              type="text"
              inputMode="decimal"
              value={qty}
              onChange={(event) => setQty(event.target.value)}
              error={Boolean(fieldError("qty"))}
              helperText={fieldError("qty") ?? "Three decimals."}
              data-testid="opening-qty"
            />
            <TextField
              label="Unit cost"
              size="small"
              type="text"
              inputMode="decimal"
              value={cost}
              onChange={(event) => setCost(event.target.value)}
              error={Boolean(fieldError("unit_cost"))}
              helperText={fieldError("unit_cost") ?? "The cost the opening FIFO layer carries."}
              data-testid="opening-cost"
            />
          </Stack>

          <UppercaseTextField
            name="note"
            label="Note"
            size="small"
            value={note}
            onValueChange={setNote}
            slotProps={{ htmlInput: { maxLength: 200 } }}
            error={Boolean(fieldError("note"))}
            helperText={fieldError("note") ?? "Optional, up to 200 characters; carried on the movement."}
            data-testid="opening-note"
          />

          {presented && presented.surface !== "fields" ? <ErrorPanel error={post.error} /> : null}
          {/* A 422 carries the field map; a state refusal (archived, non-stock) has none, so the
              message is what the form shows while every typed value stays where it is (§4). */}
          {presented?.surface === "fields" ? <ErrorSurface presented={presented} /> : null}

          <Box>
            <Button
              variant="contained"
              onClick={() => post.mutate()}
              disabled={item === null || post.isPending}
              data-testid="add-opening-stock"
            >
              Add opening stock
            </Button>
          </Box>
        </Stack>
      </Paper>

      <Paper sx={{ p: 2 }} data-testid="opening-stock-footnote">
        <Typography variant="subtitle2" component="h2" gutterBottom>
          Bulk migration
        </Typography>
        <Typography variant="body2" color="text.secondary">
          A whole catalogue is loaded by the ops command, not by this screen (there is no upload
          widget in v1): <code>uv run python manage.py import_opening_stock --csv &lt;file&gt; --operator &lt;username&gt;</code>.
          Its columns are <code>name,category,cost,qty,price,min_stock</code>; each row creates a
          new stocked product and its opening layer, and a bad row commits nothing.
        </Typography>
      </Paper>
    </Stack>
  );
}
