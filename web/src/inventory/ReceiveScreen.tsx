/**
 * `/inventory/receive` — the receiving flow (inventory PRD §2.2-§2.8; spec §4, §8).
 *
 * One page, three stacked cards, no wizard: the header (Card A), the product search (Card B) and
 * the lines (Card C). The operator works top to bottom once and confirms.
 *
 * Two rules shape the code more than the layout does:
 *
 * - **The server is the control.** The supplier's activity, `qty > 0`, a cost of zero or more,
 *   and the owner contribution's cap at the delivery total are all decided server-side (spec §4,
 *   PRD §6.3). The amount input therefore never refuses a figure by comparing it with the
 *   client's own total; a refusal comes back bound to `owner_contribution_amount`.
 * - **A failed post rehydrates.** Rows live in local state keyed by a client id; a refusal is
 *   addressed at the row's position in the *submitted* array (`lines[1].qty`), so the screen maps
 *   that position back to the row and binds the message to its field. Nothing is reset (PRD §2.8).
 */

import Autocomplete from "@mui/material/Autocomplete";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Checkbox from "@mui/material/Checkbox";
import Chip from "@mui/material/Chip";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import FormControlLabel from "@mui/material/FormControlLabel";
import List from "@mui/material/List";
import ListItemButton from "@mui/material/ListItemButton";
import ListItemText from "@mui/material/ListItemText";
import MenuItem from "@mui/material/MenuItem";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import useMediaQuery from "@mui/material/useMediaQuery";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type KeyboardEvent } from "react";

import { ErrorPanel, ErrorSurface } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources, useResourceQuery } from "../api/query";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { isMoneyString } from "../money/money";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { useDebouncedValue } from "../sale/useDebouncedValue";
import { formatShopDateTime } from "../time/time";
import { fetchSupplierOptions } from "../suppliers/api";
import { SupplierQuickCreate } from "../suppliers/SupplierQuickCreate";
import { CategoryQuickCreate } from "./CategoryQuickCreate";
import {
  fetchCategories,
  searchProducts,
  fetchRetailPrefill,
  type Category,
  type CategoryOption,
  type Product,
} from "./api";
import {
  buildReceiving,
  emptyHeader,
  headerIssues,
  isBlankLine,
  lineIssues,
  newLine,
  totalCostHint,
  type ReceiveHeader,
  type ReceiveLine,
  type ReceivingSubmission,
} from "./receiveRules";
import { postReceiving, type ReceivingDetail } from "./stockApi";

export function ReceiveScreen() {
  const queryClient = useQueryClient();
  const intent = useIntentKey("inventory.receive");
  const suppliers = useResourceQuery("supplierOptions", fetchSupplierOptions);
  const categories = useResourceQuery("categories", () => fetchCategories("active"), {
    status: "active",
  });

  const [header, setHeader] = useState<ReceiveHeader>(emptyHeader);
  const [lines, setLines] = useState<ReceiveLine[]>(() => [newLine()]);
  const [localErrors, setLocalErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [staged, setStaged] = useState<ReceivingSubmission | null>(null);
  const [summary, setSummary] = useState<ReceivingDetail | null>(null);
  const [quickOpen, setQuickOpen] = useState(false);
  /** The client id of the new-product line whose **+ Category** dialog is open, if any. */
  const [categoryFor, setCategoryFor] = useState<string | null>(null);
  /** The lines are a table at 1024 px and a stack of cards below it (PRD §2.6). */
  const wide = useMediaQuery("(min-width: 1024px)");
  /** The client ids of the last submission, in the order they were sent (spec §4's indexes). */
  const submitted = useRef<string[]>([]);

  const post = useMutation({
    mutationFn: (submission: ReceivingSubmission) =>
      postReceiving(submission.payload, intent.key()),
    onSuccess: (detail) => {
      intent.end();
      submitted.current = [];
      setStaged(null);
      setSummary(detail);
      setHeader(emptyHeader());
      setLines([newLine()]);
      setLocalErrors({});
      setFormError(null);
      void invalidateResources(queryClient, "products", "product", "valuation", "productSearch");
    },
  });

  const presented = post.error ? presentApiError(post.error) : null;
  const serverHeader =
    presented?.surface === "fields" ? headerIssues(presented.fields).header : {};
  const serverForm = presented?.surface === "fields" ? headerIssues(presented.fields).form : null;
  const fieldErrors = { ...localErrors, ...serverHeader };
  const rowIssues =
    presented?.surface === "fields" ? lineIssues(presented.fields, submitted.current) : [];

  const supplierOptions = suppliers.data ?? [];
  const selectedSupplier =
    supplierOptions.find((supplier) => supplier.id === header.supplier) ?? null;
  const itemCount = lines.filter((line) => !isBlankLine(line)).length;
  /**
   * The supplier control's message: a validation refusal names `supplier`, and an archived
   * supplier's `422 supplier_inactive` names the row in words only — it still belongs beside the
   * picker, which is the control the operator has to change (suppliers spec §9).
   */
  const supplierMessage =
    fieldErrors.supplier ??
    (presented?.code === "supplier_inactive" ? presented.message : undefined);

  function updateLine(key: string, patch: Partial<ReceiveLine>): void {
    setLines((current) =>
      current.map((line) => (line.key === key ? { ...line, ...patch } : line)),
    );
  }

  function setLineMode(line: ReceiveLine, isNew: boolean): void {
    updateLine(line.key, {
      mode: isNew ? "new" : "existing",
      product: isNew ? null : line.product,
      name: isNew ? line.name : "",
      category: isNew ? line.category : "",
    });
  }

  /**
   * A search hit fills the form: a single untouched row is replaced rather than left behind, and
   * from the second product on every hit appends a row (PRD §2.6 "adds a line"). The row keeps its
   * client id when it is the one being filled, so a later refusal binds to it as usual.
   */
  function addProduct(product: Product): void {
    setLines((current) => {
      const [only] = current;
      if (current.length === 1 && only !== undefined && isBlankLine(only)) {
        return [{ ...newLine(product), key: only.key }];
      }
      return [...current, newLine(product)];
    });
  }

  function addBlankLine(): void {
    setLines((current) => [...current, newLine()]);
  }

  function removeLine(key: string): void {
    setLines((current) => current.filter((line) => line.key !== key));
  }

  function startPost(): void {
    setLocalErrors({});
    setFormError(null);
    post.reset();
    const submission = buildReceiving(header, lines);
    if (submission === null) {
      setFormError("Add at least one line.");
      return;
    }
    if (header.owner_funded && header.owner_amount.trim() === "") {
      // PRD §2.3: the amount is required when the toggle is on. The cap itself is the server's.
      setLocalErrors({ owner_contribution_amount: "Enter the amount the owner contributed." });
      return;
    }
    submitted.current = submission.submitted;
    setStaged(submission);
  }

  function confirmPost(): void {
    if (staged === null) {
      return;
    }
    post.mutate(staged);
    setStaged(null);
  }

  return (
    <Stack spacing={2}>
      <Stack spacing={0.5}>
        <Typography variant="h4" component="h1">
          Receive stock
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Record goods arriving from a supplier. A posted receiving record is immutable.
        </Typography>
      </Stack>

      {summary ? <ReceivingSummary detail={summary} onDismiss={() => setSummary(null)} /> : null}

      <Paper sx={{ p: 2 }} data-testid="receive-header">
        <Stack spacing={2}>
          <Typography variant="h6" component="h2">
            Receiving record
          </Typography>
          <Box
            sx={{
              display: "grid",
              gridTemplateColumns: { xs: "1fr", md: "repeat(2, minmax(0, 1fr))" },
              gap: 2,
            }}
          >
            <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ alignItems: "stretch" }}>
              <Autocomplete
                options={supplierOptions}
                value={selectedSupplier}
                onChange={(_event, value) =>
                  setHeader((current) => ({ ...current, supplier: value?.id ?? null }))
                }
                getOptionLabel={(option) => option.name}
                isOptionEqualToValue={(option, value) => option.id === value.id}
                size="small"
                sx={{ flexGrow: 1, minWidth: 200 }}
                renderInput={(params) => (
                  <TextField
                    {...params}
                    label="Supplier"
                    error={Boolean(supplierMessage)}
                    helperText={supplierMessage}
                  />
                )}
              />
              <Button onClick={() => setQuickOpen(true)} data-testid="new-supplier">
                New supplier
              </Button>
            </Stack>

            <UppercaseTextField
              name="supplier_ref"
              label="Supplier reference number"
              size="small"
              value={header.supplier_ref}
              onValueChange={(supplier_ref) =>
                setHeader((current) => ({ ...current, supplier_ref }))
              }
              slotProps={{ htmlInput: { maxLength: 100 } }}
              error={Boolean(fieldErrors.supplier_ref)}
              helperText={fieldErrors.supplier_ref ?? "The supplier's own invoice or delivery number."}
            />
          </Box>

          {suppliers.error ? (
            <ErrorPanel error={suppliers.error} onRetry={() => void suppliers.refetch()} />
          ) : null}

          <Box>
            <FormControlLabel
              control={
                <Checkbox
                  checked={header.owner_funded}
                  onChange={(event) =>
                    setHeader((current) => ({
                      ...current,
                      owner_funded: event.target.checked,
                      owner_amount: event.target.checked ? current.owner_amount : "",
                    }))
                  }
                  data-testid="owner-funded"
                />
              }
              label="Owner contributed to this purchase"
            />
            {header.owner_funded ? (
              <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ alignItems: "center", mt: 1 }}>
                <TextField
                  label="Owner contribution amount"
                  size="small"
                  type="text"
                  inputMode="decimal"
                  value={header.owner_amount}
                  onChange={(event) =>
                    setHeader((current) => ({ ...current, owner_amount: event.target.value }))
                  }
                  error={Boolean(fieldErrors.owner_contribution_amount)}
                  helperText={
                    fieldErrors.owner_contribution_amount ??
                    "Recorded against this receiving record; the server caps it at the total."
                  }
                  sx={{ minWidth: 220 }}
                />
              </Stack>
            ) : null}
          </Box>
        </Stack>
      </Paper>

      <ProductSearchCard onAdd={addProduct} />

      <Paper sx={{ p: 2 }} data-testid="receive-lines-card">
        <Stack spacing={1.5}>
          <Stack direction="row" spacing={1} sx={{ alignItems: "baseline" }}>
            <Typography variant="h6" component="h2">
              Items
            </Typography>
            <Typography variant="body2" color="text.secondary" data-testid="item-count">
              {itemCount} {itemCount === 1 ? "item" : "items"}
            </Typography>
          </Stack>

          {wide ? (
            <Table size="small" data-testid="receive-lines">
              <TableHead>
                <TableRow>
                  <TableCell>Product</TableCell>
                  <TableCell>Quantity</TableCell>
                  <TableCell>Cost price</TableCell>
                  <TableCell>Retail price</TableCell>
                  <TableCell>Minimum stock level</TableCell>
                  <TableCell>Update master</TableCell>
                  <TableCell align="right">Remove</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {lines.map((line, index) => (
                  <LineRow
                    key={line.key}
                    wide
                    line={line}
                    index={index}
                    categories={categories.data?.results ?? []}
                    issues={rowIssues.filter((issue) => issue.key === line.key)}
                    canRemove={lines.length > 1}
                    onChange={(patch) => updateLine(line.key, patch)}
                    onMode={(isNew) => setLineMode(line, isNew)}
                    onQuickCategory={() => setCategoryFor(line.key)}
                    onRemove={() => removeLine(line.key)}
                  />
                ))}
              </TableBody>
            </Table>
          ) : (
            <Stack spacing={2} data-testid="receive-lines">
              {lines.map((line, index) => (
                <LineRow
                  key={line.key}
                  wide={false}
                  line={line}
                  index={index}
                  categories={categories.data?.results ?? []}
                  issues={rowIssues.filter((issue) => issue.key === line.key)}
                  canRemove={lines.length > 1}
                  onChange={(patch) => updateLine(line.key, patch)}
                  onMode={(isNew) => setLineMode(line, isNew)}
                  onQuickCategory={() => setCategoryFor(line.key)}
                  onRemove={() => removeLine(line.key)}
                />
              ))}
            </Stack>
          )}

          {formError ?? serverForm ? (
            <Alert severity="error" role="alert">
              {formError ?? serverForm}
            </Alert>
          ) : null}
          {presented && presented.surface !== "fields" ? <ErrorPanel error={post.error} /> : null}
          {/* A 422's field map binds per input; a state refusal with no field of its own is the
              one message this alert carries. `supplier_inactive` is bound to the picker above,
              so it is not repeated here. */}
          {presented?.surface === "fields" && presented.code !== "supplier_inactive" ? (
            <ErrorSurface presented={presented} />
          ) : null}

          <Stack
            direction={{ xs: "column", sm: "row" }}
            spacing={2}
            sx={{ alignItems: { sm: "center" }, justifyContent: "space-between" }}
          >
            <Button onClick={addBlankLine} data-testid="add-line">
              Add line
            </Button>
            <Stack direction="row" spacing={2} sx={{ alignItems: "center" }}>
              <Typography variant="body2" data-testid="total-cost">
                Total cost: <Money amount={totalCostHint(lines)} />
              </Typography>
              <Button
                variant="contained"
                onClick={startPost}
                disabled={post.isPending}
                data-testid="post-receive"
              >
                Receive
              </Button>
            </Stack>
          </Stack>
        </Stack>
      </Paper>

      <SupplierQuickCreate
        open={quickOpen}
        onClose={() => setQuickOpen(false)}
        onCreated={(supplier) => {
          // Select it in the header and re-read the picker's options so the new supplier is
          // offered, not merely displayed (suppliers spec §8 "Quick-create visibility").
          setHeader((current) => ({ ...current, supplier: supplier.id }));
          void invalidateResources(queryClient, "supplierOptions");
        }}
      />

      <CategoryQuickCreate
        open={categoryFor !== null}
        onClose={() => setCategoryFor(null)}
        onCreated={(category: CategoryOption) => {
          // Select it on the line that opened the dialog, and re-read the select's options so
          // every line offers the category from now on (spec §8).
          if (categoryFor !== null) {
            updateLine(categoryFor, { category: String(category.id) });
          }
          void invalidateResources(queryClient, "categories");
        }}
      />

      <Dialog
        open={staged !== null}
        onClose={() => setStaged(null)}
        aria-labelledby="confirm-receive-title"
        fullWidth
        maxWidth="sm"
        data-testid="confirm-receive"
      >
        <DialogTitle id="confirm-receive-title">Post this receiving record?</DialogTitle>
        <DialogContent>
          <Typography variant="body2" component="p">
            A posted receiving record cannot be edited, voided or deleted (PRD §2.2).
          </Typography>
          <Stack spacing={0.5} sx={{ mt: 2 }}>
            <Typography variant="body2" data-testid="confirm-supplier">
              Supplier: {selectedSupplier?.name ?? "—"}
            </Typography>
            <Typography variant="body2" data-testid="confirm-lines">
              Lines: {staged?.submitted.length ?? 0}
            </Typography>
            <Typography variant="body2" data-testid="confirm-total">
              Total cost: <Money amount={totalCostHint(lines)} />
            </Typography>
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setStaged(null)}>Cancel</Button>
          <Button variant="contained" onClick={confirmPost} data-testid="confirm-receive-post">
            Post receiving
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}

/** Card B — one server search, debounced 300 ms, ≤ 15 hits, click or Enter appends (PRD §2.6). */
function ProductSearchCard({ onAdd }: { onAdd: (product: Product) => void }) {
  const [term, setTerm] = useState("");
  const searchRef = useRef<HTMLInputElement | null>(null);
  const debounced = useDebouncedValue(term.trim(), 300);
  const results = useResourceQuery(
    "productSearch",
    () => searchProducts(debounced),
    { search: debounced },
    { enabled: debounced.length >= 2 },
  );
  const hits = results.data ?? [];

  function add(product: Product): void {
    onAdd(product);
    setTerm("");
    searchRef.current?.focus();
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>): void {
    if (event.key !== "Enter") {
      return;
    }
    const [first] = hits;
    if (first) {
      event.preventDefault();
      add(first);
    }
  }

  return (
    <Paper sx={{ p: 2 }} data-testid="product-search-card">
      <Stack spacing={1.5}>
        <Typography variant="h6" component="h2">
          Add a product
        </Typography>
        <UppercaseTextField
          name="product-search"
          label="Search products"
          placeholder="Search products by name or SKU"
          size="small"
          value={term}
          onValueChange={setTerm}
          onKeyDown={onKeyDown}
          inputRef={searchRef}
          fullWidth
          data-testid="product-search"
        />
        {debounced.length >= 2 ? (
          results.error ? (
            <ErrorPanel error={results.error} onRetry={() => void results.refetch()} />
          ) : results.isPending ? (
            <Typography variant="body2" color="text.secondary" aria-busy="true">
              Searching…
            </Typography>
          ) : hits.length === 0 ? (
            <Typography variant="body2" color="text.secondary" data-testid="no-products">
              No products found.
            </Typography>
          ) : (
            <List dense aria-label="Product results" data-testid="search-results">
              {hits.map((hit) => (
                <ListItemButton
                  key={hit.id}
                  onClick={() => add(hit)}
                  data-testid={`search-hit-${hit.sku}`}
                >
                  <ListItemText
                    primary={hit.name}
                    secondary={`${hit.sku} · ${formatQuantity(hit.on_hand_qty)} · min ${
                      hit.min_stock_level === null ? "—" : formatQuantity(hit.min_stock_level)
                    }`}
                  />
                  <Typography variant="body2" sx={{ mr: 2 }}>
                    {hit.cost_price === null ? "No cost" : <Money amount={hit.cost_price} />}
                  </Typography>
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>
                    {hit.retail_price === null ? "No price" : <Money amount={hit.retail_price} />}
                  </Typography>
                </ListItemButton>
              ))}
            </List>
          )
        ) : null}
      </Stack>
    </Paper>
  );
}

/**
 * Card C's row editor. One set of leaves, two layouts: a table row at 1024 px and above, and a
 * stacked card below it — the PRD's "cards stack below 1024 px without clipping controls" (§2.6,
 * spec §8). The testids and labels are the same in both, so a test does not care which is drawn.
 */
function LineRow({
  line,
  index,
  categories,
  issues,
  canRemove,
  wide,
  onChange,
  onMode,
  onQuickCategory,
  onRemove,
}: {
  line: ReceiveLine;
  index: number;
  categories: Category[];
  issues: { field: string; message: string }[];
  canRemove: boolean;
  wide: boolean;
  onChange: (patch: Partial<ReceiveLine>) => void;
  onMode: (isNew: boolean) => void;
  onQuickCategory: () => void;
  onRemove: () => void;
}) {
  const errorFor = (field: string): string | undefined =>
    issues.find((issue) => issue.field === field)?.message;

  const product = (
    <ProductCell
      line={line}
      index={index}
      categories={categories}
      errorFor={errorFor}
      onChange={onChange}
      onMode={onMode}
      onQuickCategory={onQuickCategory}
    />
  );

  const fields = {
    qty: (
      <NumberField
        label="Quantity"
        index={index}
        field="qty"
        value={line.qty}
        error={errorFor("qty")}
        onChange={onChange}
      />
    ),
    cost: (
      <NumberField
        label="Cost price"
        index={index}
        field="unit_cost"
        value={line.unit_cost}
        error={errorFor("unit_cost")}
        onChange={onChange}
      />
    ),
    retail: (
      <TextField
        label="Retail price"
        size="small"
        type="text"
        inputMode="decimal"
        value={line.retail_price}
        onChange={(event) => onChange({ retail_price: event.target.value })}
        error={Boolean(errorFor("retail_price"))}
        helperText={errorFor("retail_price") ?? <RetailHint cost={line.unit_cost} />}
        data-testid={`line-retail-${index}`}
      />
    ),
    min: (
      <NumberField
        label="Minimum stock level"
        index={index}
        field="min_stock_level"
        value={line.min_stock_level}
        error={errorFor("min_stock_level")}
        onChange={onChange}
      />
    ),
    master:
      line.mode === "existing" ? (
        <FormControlLabel
          control={
            <Checkbox
              checked={line.update_master}
              onChange={(event) => onChange({ update_master: event.target.checked })}
              size={wide ? "medium" : "small"}
              slotProps={{ input: { "aria-label": "Update master" } }}
              data-testid={`line-update-master-${index}`}
            />
          }
          label="Update master"
        />
      ) : (
        <Typography variant="caption" color="text.secondary">
          A new product establishes its master.
        </Typography>
      ),
    remove: (
      <Button
        size="small"
        color="error"
        onClick={onRemove}
        disabled={!canRemove}
        data-testid={`line-remove-${index}`}
      >
        Remove
      </Button>
    ),
  };

  if (!wide) {
    return (
      <Paper variant="outlined" sx={{ p: 2 }} data-testid={`receive-line-${index}`}>
        <Stack spacing={2}>
          {product}
          <Box
            sx={{
              display: "grid",
              gridTemplateColumns: { xs: "1fr", sm: "repeat(2, minmax(0, 1fr))" },
              gap: 2,
            }}
          >
            {fields.qty}
            {fields.cost}
            {fields.retail}
            {fields.min}
          </Box>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", justifyContent: "space-between" }}>
            {fields.master}
            {fields.remove}
          </Stack>
        </Stack>
      </Paper>
    );
  }

  return (
    <TableRow data-testid={`receive-line-${index}`}>
      <TableCell sx={{ minWidth: 220 }}>{product}</TableCell>
      <TableCell sx={{ minWidth: 100 }}>{fields.qty}</TableCell>
      <TableCell sx={{ minWidth: 110 }}>{fields.cost}</TableCell>
      <TableCell sx={{ minWidth: 130 }}>{fields.retail}</TableCell>
      <TableCell sx={{ minWidth: 110 }}>{fields.min}</TableCell>
      <TableCell>{fields.master}</TableCell>
      <TableCell align="right">{fields.remove}</TableCell>
    </TableRow>
  );
}

/** The product half of a line: a chosen product, a per-row search, or a new product's fields. */
function ProductCell({
  line,
  index,
  categories,
  errorFor,
  onChange,
  onMode,
  onQuickCategory,
}: {
  line: ReceiveLine;
  index: number;
  categories: Category[];
  errorFor: (field: string) => string | undefined;
  onChange: (patch: Partial<ReceiveLine>) => void;
  onMode: (isNew: boolean) => void;
  onQuickCategory: () => void;
}) {
  return (
    <Stack spacing={0.5}>
      {line.mode === "new" ? (
        <>
          <UppercaseTextField
            name="name"
            label="Product name"
            size="small"
            value={line.name}
            onValueChange={(name) => onChange({ name })}
            error={Boolean(errorFor("name"))}
            helperText={errorFor("name")}
            data-testid={`line-name-${index}`}
          />
          <Stack direction="row" spacing={1} sx={{ alignItems: "flex-start" }}>
            <TextField
              select
              label="Category"
              size="small"
              value={line.category}
              onChange={(event) => onChange({ category: event.target.value })}
              error={Boolean(errorFor("category"))}
              helperText={errorFor("category")}
              sx={{ flexGrow: 1, minWidth: 140 }}
              data-testid={`line-category-${index}`}
            >
              <MenuItem value="">No category</MenuItem>
              {categories.map((category) => (
                <MenuItem key={category.id} value={String(category.id)}>
                  {category.name}
                </MenuItem>
              ))}
            </TextField>
            <Button
              size="small"
              onClick={onQuickCategory}
              sx={{ flexShrink: 0, mt: 0.5 }}
              data-testid={`line-category-quick-${index}`}
            >
              + Category
            </Button>
          </Stack>
        </>
      ) : line.product ? (
        <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
          <Chip
            label={`${line.product.sku} ${line.product.name}`}
            data-testid={`line-product-chip-${index}`}
          />
          <Button size="small" onClick={() => onChange({ product: null })}>
            Change
          </Button>
        </Stack>
      ) : (
        <LineProductSearch
          index={index}
          error={errorFor("product")}
          onPick={(product) => onChange({ product })}
        />
      )}
      <FormControlLabel
        control={
          <Checkbox
            checked={line.mode === "new"}
            onChange={(event) => onMode(event.target.checked)}
            size="small"
            data-testid={`line-new-${index}`}
          />
        }
        label="New product"
      />
      {line.mode === "new" ? (
        <Typography variant="caption" color="text.secondary">
          A received product is always stocked: non-stock goods never create a layer (§2.4).
        </Typography>
      ) : null}
      {errorFor("") ? (
        <Typography variant="caption" color="error">
          {errorFor("")}
        </Typography>
      ) : null}
    </Stack>
  );
}

/** One decimal input of a line — quantity, cost or minimum — with its bound refusal. */
function NumberField({
  label,
  index,
  field,
  value,
  error,
  onChange,
}: {
  label: string;
  index: number;
  field: "qty" | "unit_cost" | "min_stock_level";
  value: string;
  error: string | undefined;
  onChange: (patch: Partial<ReceiveLine>) => void;
}) {
  return (
    <TextField
      label={label}
      size="small"
      type="text"
      inputMode="decimal"
      value={value}
      onChange={(event) => onChange({ [field]: event.target.value })}
      error={Boolean(error)}
      helperText={error}
      data-testid={`line-${field === "unit_cost" ? "cost" : field === "min_stock_level" ? "min" : "qty"}-${index}`}
    />
  );
}

/** The per-row product search: a hit sets the row's product, never a full-catalogue select. */
function LineProductSearch({
  index,
  error,
  onPick,
}: {
  index: number;
  error: string | undefined;
  onPick: (product: Product) => void;
}) {
  const [term, setTerm] = useState("");
  const debounced = useDebouncedValue(term.trim(), 300);
  const results = useResourceQuery(
    "productSearch",
    () => searchProducts(debounced),
    { search: debounced },
    { enabled: debounced.length >= 2 },
  );
  const hits = results.data ?? [];

  return (
    <Stack spacing={0.5}>
      <UppercaseTextField
        name="line-product"
        label="Product"
        size="small"
        value={term}
        onValueChange={setTerm}
        error={Boolean(error)}
        helperText={error}
        data-testid={`line-product-${index}`}
      />
      {debounced.length >= 2 && hits.length > 0 ? (
        <List dense aria-label={`Products for line ${index + 1}`} data-testid={`line-results-${index}`}>
          {hits.map((hit) => (
            <ListItemButton
              key={hit.id}
              onClick={() => {
                onPick(hit);
                setTerm("");
              }}
              data-testid={`line-hit-${index}-${hit.sku}`}
            >
              <ListItemText primary={hit.name} secondary={hit.sku} />
            </ListItemButton>
          ))}
        </List>
      ) : null}
    </Stack>
  );
}

/** The default margin's suggestion, from the server, beside the retail input (PRD §2.6). */
function RetailHint({ cost }: { cost: string }) {
  const debounced = useDebouncedValue(cost.trim(), 300);
  const hint = useResourceQuery(
    "retailPrefill",
    () => fetchRetailPrefill(debounced),
    { cost: debounced },
    { enabled: isMoneyString(debounced) },
  );
  if (!hint.data) {
    return null;
  }
  return (
    <span data-testid="retail-suggestion">
      Suggested: <Money amount={hint.data.retail_price} />
    </span>
  );
}

/** The immutable record a successful post answers, rendered as the confirmation (PRD §2.2). */
function ReceivingSummary({ detail, onDismiss }: { detail: ReceivingDetail; onDismiss: () => void }) {
  return (
    <Paper sx={{ p: 2 }} data-testid="receiving-summary">
      <Stack spacing={1.5}>
        <Stack direction="row" spacing={2} sx={{ alignItems: "center", justifyContent: "space-between" }}>
          <Typography variant="h6" component="h2">
            Receiving recorded
          </Typography>
          <Button onClick={onDismiss} data-testid="dismiss-summary">
            Dismiss
          </Button>
        </Stack>
        <Typography variant="body2">
          Record #{detail.id} · {detail.supplier_name}
          {detail.supplier_ref ? ` · ${detail.supplier_ref}` : ""} · {detail.operator_name} ·{" "}
          {formatShopDateTime(detail.at)}
        </Typography>
        <Typography variant="body2" data-testid="summary-total">
          Total cost: <Money amount={detail.total_cost} />
        </Typography>
        {detail.owner_contribution_amount === null ? null : (
          <Typography variant="body2">
            Owner contribution: <Money amount={detail.owner_contribution_amount} />
          </Typography>
        )}
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Product</TableCell>
              <TableCell>Quantity</TableCell>
              <TableCell>Unit cost</TableCell>
              <TableCell>Retail price</TableCell>
              <TableCell>Line cost</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {detail.lines.map((line) => (
              <TableRow key={line.id}>
                <TableCell>
                  {line.sku} {line.name}
                </TableCell>
                <TableCell>{formatQuantity(line.qty)}</TableCell>
                <TableCell>
                  <Money amount={line.unit_cost} />
                </TableCell>
                <TableCell>
                  <Money amount={line.retail_price} />
                </TableCell>
                <TableCell>
                  <Money amount={line.line_cost} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Stack>
    </Paper>
  );
}
