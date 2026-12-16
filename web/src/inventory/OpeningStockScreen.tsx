/**
 * `/opening-stock` — the two migration paths (inventory PRD §5, spec §6, §8).
 *
 * **Add a batch** is the manual path: one batch on an **existing active stocked** product.
 * `POST /api/products/{id}/opening-stock` writes one `OPENING_STOCK` FIFO layer at the entered
 * cost, its movement and the on-hand increment, under the product's row lock. It creates no
 * catalogue row and refuses an archived or non-stock product — both are the server's refusals,
 * bound here to the field or shown beside the form.
 *
 * **Import from CSV** is the bulk path, and it is a screen, not a command (PRD §5). The client
 * parses nothing: choosing a file posts it to `?dry_run=1`, and the table below is the server's
 * own per-row verdict — row number, the cells as typed, and the column that failed. Above the
 * table the preview lists **New categories**: the distinct names the file will add, each with
 * "similar to BEVERAGE" beside it when the server found a near neighbour. A name that resembles
 * an existing category is a **warning** — it never disables Commit; only a refusal does. **Commit**
 * posts the same file to the same route and is disabled while any row has an error, so a file
 * that previewed clean is the only one that can be committed. A refused commit answers with the
 * same rows, so the preview survives it.
 *
 * The **Download CSV template** link is a plain `<a download>` to the server's template — the
 * header generated from the parser's own column list, never a file this screen builds. The
 * required columns and one example line are stated beside it as text: an example row *inside*
 * the template would import a fake product the first time somebody filled the file in.
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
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
import {
  OPENING_STOCK_TEMPLATE_URL,
  addOpeningStock,
  commitOpeningStockCsv,
  previewOpeningStockCsv,
  refusedOpeningStockPreview,
  type OpeningStockCommit,
  type OpeningStockPreview,
  type OpeningStockResult,
  type OpeningStockRowVerdict,
} from "./stockApi";

export function OpeningStockScreen() {
  return (
    <Stack spacing={2}>
      <Stack spacing={0.5}>
        <Typography variant="h4" component="h1">
          Opening stock
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Opening balance for stock that was on the shelf before the app. It is reported
          separately from supplier receiving.
        </Typography>
      </Stack>

      <ManualBatch />

      <ImportFromCsv />
    </Stack>
  );
}

function ManualBatch() {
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
    <Paper sx={{ p: 2 }} data-testid="opening-stock-form">
      <Stack spacing={2} sx={{ maxWidth: 720 }}>
        <Typography variant="h6" component="h2">
          Add a batch
        </Typography>

        {result ? (
          <Alert severity="success" data-testid="opening-stock-result">
            Opening stock added — {formatQuantity(result.layer.qty)} of {result.product.name} at{" "}
            <Money amount={result.layer.unit_cost} /> · layer #{result.layer.id} · on hand now{" "}
            {formatQuantity(result.product.on_hand_qty)} · {formatShopDateTime(result.layer.at)}
          </Alert>
        ) : null}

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
  );
}

function ImportFromCsv() {
  const queryClient = useQueryClient();
  const intent = useIntentKey("inventory.opening_stock");

  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<OpeningStockPreview | null>(null);
  const [result, setResult] = useState<OpeningStockCommit | null>(null);

  const dryRun = useMutation({
    mutationFn: (chosen: File) => previewOpeningStockCsv(chosen),
    onSuccess: (answer) => {
      setPreview(answer);
      setResult(null);
    },
    onError: () => setPreview(null),
  });

  const commit = useMutation({
    mutationFn: (chosen: File) => commitOpeningStockCsv(chosen, intent.key()),
    onSuccess: (answer) => {
      intent.end();
      setResult(answer);
      setPreview({
        rows: answer.rows,
        new_categories: answer.new_categories,
        ok_count: answer.ok_count,
        error_count: answer.error_count,
      });
      void invalidateResources(queryClient, "products", "product", "valuation", "productSearch");
    },
    onError: (error) => {
      // A refused commit carries the same verdicts the preview showed; keep them, so the operator
      // fixes the file rather than losing the table. Any other failure goes through the §4 table.
      const refused = refusedOpeningStockPreview(error);
      if (refused !== null) {
        setPreview(refused);
        intent.end();
      }
    },
  });

  const choose = (chosen: File | null): void => {
    setFile(chosen);
    setPreview(null);
    setResult(null);
    // A new file is a new intent: drop the refusal and the key the old one held.
    dryRun.reset();
    commit.reset();
    intent.end();
    if (chosen !== null) {
      dryRun.mutate(chosen);
    }
  };

  const commitRefusal = commit.error !== null ? refusedOpeningStockPreview(commit.error) : null;
  const dryRunPresented = dryRun.error !== null ? presentApiError(dryRun.error) : null;
  // A header the parser refuses is a field error on the file: show the server's own sentence,
  // not the table's generic "Some values need fixing." (§4's `fields` surface, §7's 400).
  const fileError =
    dryRunPresented?.surface === "fields" ? dryRunPresented.fields["file"] : undefined;
  // Only a refusal blocks the commit, and the server decides which rows are refusals: a
  // similarity warning is text in a verdict and never a reason to disable this button (PRD §5).
  const blocked = preview === null || preview.error_count > 0;

  return (
    <Paper sx={{ p: 2 }} data-testid="opening-stock-import">
      <Stack spacing={2}>
        <Typography variant="h6" component="h2">
          Import from CSV
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Each row creates a new stocked product and its opening layer, all in one batch. A file
          with one bad row commits nothing.
        </Typography>

        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={2}
          sx={{ alignItems: { xs: "flex-start", sm: "center" } }}
        >
          <Button component="label" variant="outlined" size="small">
            Choose CSV file
            <input
              type="file"
              hidden
              accept=".csv,text/csv"
              onChange={(event) => {
                const input = event.currentTarget;
                const chosen = input.files?.[0] ?? null;
                // Clearing the input lets the operator re-pick the same file after fixing it.
                input.value = "";
                choose(chosen);
              }}
              data-testid="opening-import-file"
            />
          </Button>
          <Typography variant="body2" color="text.secondary">
            {file === null ? "No file chosen" : file.name}
          </Typography>
        </Stack>

        <Stack spacing={0.5} data-testid="opening-import-template-help">
          <Typography variant="body2">
            Required columns, in this order:{" "}
            <code>name, category, cost, qty, price, min_stock</code>
          </Typography>
          <Typography variant="body2" color="text.secondary">
            One line looks like <code>Green Tea,BEVERAGES,1.20,10,2.00,3</code> — a category the
            catalogue does not have is created with the batch, once per name; an archived one is
            refused.
          </Typography>
          <Box>
            {/* A plain download link: the header comes from the importer's own column list, so the
                template and the parser cannot drift apart (spec §8). */}
            <a href={OPENING_STOCK_TEMPLATE_URL} download data-testid="opening-import-template">
              Download CSV template
            </a>
          </Box>
        </Stack>

        {dryRun.isPending ? (
          <Typography variant="body2" color="text.secondary" data-testid="opening-import-checking">
            Checking the file…
          </Typography>
        ) : null}

        {preview !== null ? <PreviewTable preview={preview} testId="opening-import-preview" /> : null}

        {commitRefusal !== null ? (
          <Alert severity="error" data-testid="opening-import-refused">
            {commit.error instanceof Error ? commit.error.message : "The import was refused."}
          </Alert>
        ) : null}
        {commit.error !== null && commitRefusal === null ? <ErrorPanel error={commit.error} /> : null}
        {fileError !== undefined ? (
          <Alert severity="error" data-testid="opening-import-file-error">
            {fileError}
          </Alert>
        ) : null}
        {dryRunPresented !== null && dryRunPresented.surface !== "fields" ? (
          <ErrorPanel error={dryRun.error} />
        ) : null}

        {result !== null ? (
          <Alert
            severity={result.replayed ? "info" : "success"}
            data-testid="opening-import-result"
          >
            {result.replayed ? (
              "This file was already imported — nothing was changed."
            ) : (
              <>
                Imported {result.line_count} {result.line_count === 1 ? "product" : "products"} and
                their opening layers — total cost <Money amount={result.total_cost} />.
              </>
            )}
          </Alert>
        ) : null}

        <Box>
          <Button
            variant="contained"
            onClick={() => {
              if (file !== null) {
                commit.mutate(file);
              }
            }}
            disabled={blocked || file === null || commit.isPending}
            data-testid="opening-import-commit"
          >
            Commit
          </Button>
        </Box>
      </Stack>
    </Paper>
  );
}

/**
 * The dry run's table: row, the file's own cells and the verdict (spec §8).
 *
 * Quantity and cost are the cells as typed, printed as text — the server has not accepted them
 * yet, so they are not money the shop earned or spent and `<Money>` would be a claim the preview
 * cannot make. A refused row names the column at fault, never colour alone.
 */
function PreviewTable({ preview, testId }: { preview: OpeningStockPreview; testId: string }) {
  return (
    <Stack spacing={1}>
      <Typography variant="body2" data-testid={`${testId}-summary`}>
        {preview.ok_count} ready · {preview.error_count} to fix
      </Typography>
      <NewCategoryList preview={preview} testId={testId} />
      <Table size="small" data-testid={testId}>
        <TableHead>
          <TableRow>
            <TableCell>Row</TableCell>
            <TableCell>Name</TableCell>
            <TableCell>Category</TableCell>
            <TableCell>Quantity</TableCell>
            <TableCell>Cost</TableCell>
            <TableCell>Verdict</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {preview.rows.map((row) => (
            <TableRow key={row.line} data-testid={`${testId}-row-${row.line}`}>
              <TableCell>{row.line}</TableCell>
              <TableCell>{row.values.name || "—"}</TableCell>
              <TableCell>{row.values.category || "—"}</TableCell>
              <TableCell>{row.values.qty || "—"}</TableCell>
              <TableCell>{row.values.cost || "—"}</TableCell>
              <TableCell>{verdict(row)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Stack>
  );
}

/** "Ready", the category the row adds, or every refusal with the column it belongs to. */
function verdict(row: OpeningStockRowVerdict): string {
  if (row.errors.length > 0) {
    return row.errors
      .map((error) => (error.field === null ? error.message : `${error.field}: ${error.message}`))
      .join(" ");
  }
  if (row.new_category === null) {
    return "Ready";
  }
  return row.similar_to === null
    ? `Ready — adds category ${row.new_category}`
    : `Ready — adds category ${row.new_category}, similar to ${row.similar_to}`;
}

/**
 * The categories the file will add, above the table (spec §8, PRD §5).
 *
 * The one thing the operator cannot otherwise see is the catalogue the file is about to create,
 * so it is its own block rather than a column: each name once, in the server's first-appearance
 * order, and a name with a near neighbour says so — "similar to BEVERAGE" — because nothing
 * merges two categories afterwards. The warning is text, never colour alone, and it never
 * disables Commit: only a refusal does.
 */
function NewCategoryList({ preview, testId }: { preview: OpeningStockPreview; testId: string }) {
  if (preview.new_categories.length === 0) {
    return null;
  }
  return (
    <Box data-testid={`${testId}-new-categories`}>
      <Typography variant="body2" sx={{ fontWeight: 500 }}>
        New categories
      </Typography>
      <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", rowGap: 1 }}>
        {preview.new_categories.map((category) => (
          <Chip
            key={category.name}
            size="small"
            variant="outlined"
            color={category.similar_to === undefined ? "default" : "warning"}
            label={
              category.similar_to === undefined
                ? category.name
                : `${category.name} · similar to ${category.similar_to}`
            }
            data-testid={`${testId}-new-category-${category.name}`}
          />
        ))}
      </Stack>
    </Box>
  );
}
