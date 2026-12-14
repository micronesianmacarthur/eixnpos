/**
 * `/repack` — break-bulk and its inverse (inventory PRD §4.2-§4.7, spec §5, §8).
 *
 * Two columns above 1024 px: the left is what is about to happen, the right is what it costs, and
 * **nothing on the right is editable** (PRD §4.7). The preview is `POST /api/repacks/preview` —
 * the same code the execution runs (spec §5) — so the layers, the destination unit cost and the
 * resulting on-hand are read back, never computed here. A blocker disables Confirm and says why;
 * the operator confirms or cancels, and nothing else edits the numbers.
 *
 * The item is not "mapped": it is named by some number of edges, and a product in the middle of a
 * chain sits on both sides of two of them (PRD §4.2). `MappingPicker` lists every edge the item is
 * named by, the screen holds a **selected mapping id**, and the item's role in that edge names the
 * direction — parent ⇒ forward "open", child ⇒ reverse "assemble" (§4.7 item 2). Defining a mapping
 * is manager/admin work and stays available for an item that already parents one, so a chain is
 * extended without editing what is there (§4.2, §4.7). Executing is the same screen, and the audit
 * id the execution answers is what the confirmation reports (PRD §4.5).
 *
 * **Executing is open to every signed-in role** (PRD §4.5, spec §8): a cashier gets the directions,
 * the edge list, the quantity, the preview and Confirm. What a cashier does not get is a way to
 * define a mapping — **Add another mapping** and the inline form are manager/admin only, because a
 * definition is their authority (§4.2); the server refuses the write anyway, and hiding it is what
 * stops a refusal the operator cannot act on. An item a cashier has no edge for is a state, not an
 * error: the screen says a manager defines it, and offers nothing to click.
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import FormControlLabel from "@mui/material/FormControlLabel";
import MenuItem from "@mui/material/MenuItem";
import Paper from "@mui/material/Paper";
import Radio from "@mui/material/Radio";
import RadioGroup from "@mui/material/RadioGroup";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { ErrorPanel, ErrorSurface } from "../api/ErrorPanel";
import { presentApiError, type PresentedError } from "../api/errors";
import { newIntentKey, useIntentKey } from "../api/idempotency";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { useDebouncedValue } from "../sale/useDebouncedValue";
import { StockedProductSearch } from "./StockedProductSearch";
import { formatShopDateTime } from "../time/time";
import { fetchCategories, type Category, type Product } from "./api";
import { canWrite } from "./catalogue";
import {
  createRepackMapping,
  executeRepack,
  fetchRepackMappings,
  previewRepack,
  type RepackExecution,
  type RepackMapping,
  type RepackMappingPayload,
  type RepackPlan,
} from "./stockApi";
import {
  DIRECTIONS,
  directionForRole,
  directionLabel,
  directionOptionText,
  edgeRole,
  emptyMappingDraft,
  mappingPayload,
  movementLines,
  positiveQuantity,
  quantityForRequest,
  quantityLabel,
  showsRemainder,
  typedDirections,
  type Direction,
  type EdgeRole,
  type MappingDraft,
} from "./repackRules";

export function RepackScreen() {
  const queryClient = useQueryClient();
  const intent = useIntentKey("inventory.repack");
  const session = useSession();
  /** Defining a mapping is manager/admin work; executing is not (PRD §4.5, spec §8). */
  const staff = canWrite(session.status === "authenticated" ? session.user.role : undefined);

  const [direction, setDirection] = useState<Direction>("FORWARD");
  const [item, setItem] = useState<Product | null>(null);
  /** The edge the operator is working, by id — never "the item's mapping" (spec §8). */
  const [selectedMappingId, setSelectedMappingId] = useState<number | null>(null);
  const [qty, setQty] = useState("");
  const [staged, setStaged] = useState(false);
  const [execution, setExecution] = useState<RepackExecution | null>(null);

  // The inline mapping create (PRD §4.7 item 2).
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState<MappingDraft>(emptyMappingDraft);
  const [draftErrors, setDraftErrors] = useState<Record<string, string>>({});
  const mappingKey = useRef<string | null>(null);

  const mappings = useResourceQuery(
    "repackMappings",
    () =>
      item === null
        ? Promise.resolve({ count: 0, page: 1, page_size: 100, pages: 0, results: [] })
        : fetchRepackMappings(item.id),
    { product: item?.id ?? null },
    { enabled: item !== null },
  );
  const edges: readonly RepackMapping[] = mappings.data?.results ?? [];
  const mapping = edges.find((edge) => edge.id === selectedMappingId) ?? null;

  // One edge is always selected: the server's first for the item, once the item's edges land.
  // A selection that is already made is never overridden — the operator's click and the edge a
  // create just answered are both selections this effect must leave alone.
  useEffect(() => {
    const rows = mappings.data?.results ?? [];
    if (rows.length === 0) {
      setSelectedMappingId(null);
      return;
    }
    if (selectedMappingId === null) {
      setSelectedMappingId(rows[0]?.id ?? null);
    }
  }, [mappings.data, selectedMappingId]);

  const debouncedQty = useDebouncedValue(qty.trim(), 300);
  const preview = useResourceQuery(
    "repackPreview",
    () => {
      if (mapping === null) {
        throw new Error("A preview needs a mapping.");
      }
      return previewRepack({
        mapping_id: mapping.id,
        qty: quantityForRequest(debouncedQty),
        direction,
      });
    },
    { mapping_id: mapping?.id ?? null, qty: debouncedQty, direction },
    { enabled: mapping !== null && positiveQuantity(debouncedQty) },
  );
  const plan = preview.data ?? null;

  // The item's role in the selected edge is what the two directions mean for it: the parent's
  // edge is opened forward, the child's is assembled in reverse (PRD §4.7 item 2). A new edge
  // re-names the direction; flipping the toggle afterwards is the operator's call.
  const role: EdgeRole | null =
    item === null || mapping === null ? null : edgeRole(mapping, item.id);
  const directedEdge = useRef<number | null>(null);
  useEffect(() => {
    if (mapping === null) {
      return;
    }
    if (directedEdge.current === mapping.id) {
      return;
    }
    directedEdge.current = mapping.id;
    setDirection(directionForRole(role));
  }, [mapping, role]);

  const execute = useMutation({
    mutationFn: () => {
      if (mapping === null) {
        throw new Error("An execution needs a mapping.");
      }
      return executeRepack(
        { mapping_id: mapping.id, qty: quantityForRequest(qty), direction },
        intent.key(),
      );
    },
    onSuccess: (row) => {
      intent.end();
      setStaged(false);
      setExecution(row);
      setQty("");
      void invalidateResources(
        queryClient,
        "products",
        "product",
        "valuation",
        "productSearch",
        "repackMappings",
      );
    },
  });
  const executeError = execute.error ? presentApiError(execute.error) : null;

  const create = useMutation({
    mutationFn: (payload: RepackMappingPayload) =>
      createRepackMapping(payload, mappingKey.current ?? newIntentKey()),
    onSuccess: (created) => {
      mappingKey.current = null;
      setCreating(false);
      setDraft(emptyMappingDraft());
      setDraftErrors({});
      create.reset();
      // The new edge is what the operator just defined: select it rather than leaving the edge
      // that was there before. Nothing about that one was edited (PRD §4.2).
      setSelectedMappingId(created.id);
      void invalidateResources(queryClient, "repackMappings", "products", "product");
    },
  });
  const createError = create.error ? presentApiError(create.error) : null;

  const draftFields = createError?.surface === "fields" ? createError.fields : {};
  const draftErrorFor = (field: string): string | undefined =>
    draftErrors[field] ?? draftFields[field];

  function chooseItem(product: Product): void {
    setItem(product);
    setCreating(false);
    setDraft(emptyMappingDraft());
    setDraftErrors({});
    setQty("");
    setExecution(null);
    setSelectedMappingId(null);
    directedEdge.current = null;
  }

  function clearItem(): void {
    setItem(null);
    setCreating(false);
    setDraft(emptyMappingDraft());
    setQty("");
    setSelectedMappingId(null);
    directedEdge.current = null;
  }

  function openMappingForm(): void {
    mappingKey.current = newIntentKey();
    create.reset();
    setDraft(emptyMappingDraft());
    setDraftErrors({});
    setCreating(true);
  }

  function saveMapping(): void {
    if (item === null) {
      return;
    }
    const payload = mappingPayload(item.id, draft);
    if (payload === null) {
      setDraftErrors({
        ratio: draft.ratio.trim() === "" ? "Enter the ratio." : undefined,
        child:
          draft.child_id === null && draft.new_child.name.trim() === ""
            ? "Choose a child product or name a new one."
            : undefined,
      } as Record<string, string>);
      return;
    }
    setDraftErrors({});
    create.mutate(payload);
  }

  const blocked = plan === null || plan.blockers.length > 0;
  /** A blocker that names the quantity belongs beside the quantity input, not only in the list. */
  const qtyBlocker = plan?.blockers.find((blocker) => blocker.field === "qty");
  // The inline create's own draft names the child it is about to link, whether or not an edge is
  // already selected above it (a chain is extended from an item that parents one).
  const draftChildName =
    draft.new_child.name.trim() !== "" ? draft.new_child.name.trim() : "child";
  const typed = item === null ? null : typedDirections(item.name, draftChildName, draft.ratio);

  return (
    <Stack spacing={2}>
      <Stack spacing={0.5}>
        <Typography variant="h4" component="h1">
          Repack
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Convert stock between a bulk product and its sellable child without losing cost.
        </Typography>
      </Stack>

      {execution ? (
        <Alert severity="success" data-testid="repack-audit">
          Repack recorded — audit #{execution.id} · {execution.qty_parent} {execution.parent_name}{" "}
          → {execution.qty_child} {execution.child_name} ·{" "}
          {formatShopDateTime(execution.at)}
        </Alert>
      ) : null}

      <Box
        sx={{
          display: "grid",
          gridTemplateColumns: { xs: "1fr", md: "repeat(2, minmax(0, 1fr))" },
          gap: 2,
          alignItems: "start",
        }}
      >
        <Paper sx={{ p: 2 }} data-testid="repack-action">
          <Stack spacing={2}>
            <Typography variant="h6" component="h2">
              What is about to happen
            </Typography>

            <ToggleButtonGroup
              exclusive
              fullWidth
              value={direction}
              onChange={(_event, value: Direction | null) => value && setDirection(value)}
              size="small"
              aria-label="Direction"
            >
              {DIRECTIONS.map((option) => (
                <ToggleButton key={option} value={option} data-testid={`direction-${option}`}>
                  {directionOptionText(option, mapping)}
                </ToggleButton>
              ))}
            </ToggleButtonGroup>

            <Stack spacing={1}>
              <Typography variant="subtitle2" component="h3">
                Item
              </Typography>
              {item === null ? (
                <StockedProductSearch label="Item" onPick={chooseItem} />
              ) : (
                <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                  <Chip label={`${item.sku} ${item.name}`} data-testid="repack-item" />
                  <Button size="small" onClick={clearItem} data-testid="change-item">
                    Change item
                  </Button>
                </Stack>
              )}
            </Stack>

            {item === null ? null : (
              <Stack spacing={1.5}>
                {edges.length > 0 ? (
                  <MappingPicker
                    edges={edges}
                    itemId={item.id}
                    selectedId={mapping?.id ?? null}
                    onSelect={setSelectedMappingId}
                  />
                ) : null}

                {staff && creating ? (
                  <MappingForm
                    parent={item}
                    draft={draft}
                    onChange={(patch) => setDraft((current) => ({ ...current, ...patch }))}
                    typed={typed}
                    errorFor={draftErrorFor}
                    error={createError}
                    onCancel={() => {
                      setCreating(false);
                      setDraft(emptyMappingDraft());
                      setDraftErrors({});
                      create.reset();
                    }}
                    onSave={saveMapping}
                    saving={create.isPending}
                  />
                ) : edges.length > 0 ? (
                  staff ? (
                    <Box>
                      <Button
                        variant="outlined"
                        size="small"
                        onClick={openMappingForm}
                        data-testid="add-mapping"
                      >
                        Add another mapping
                      </Button>
                    </Box>
                  ) : null
                ) : (
                  <NoMappingYet
                    name={item.name}
                    canDefine={staff}
                    error={mappings.error}
                    onDefine={openMappingForm}
                  />
                )}
              </Stack>
            )}

            {item !== null && mapping !== null ? (
              <Stack direction={{ xs: "column", sm: "row" }} spacing={2} sx={{ alignItems: "center" }}>
                <TextField
                  label={quantityLabel(direction)}
                  size="small"
                  type="text"
                  inputMode="decimal"
                  value={qty}
                  onChange={(event) => setQty(event.target.value)}
                  error={Boolean(qtyBlocker)}
                  helperText={qtyBlocker?.message}
                  sx={{ minWidth: 180 }}
                  data-testid="repack-qty"
                />
                <Typography variant="body2" color="text.secondary" data-testid="repack-resulting-qty">
                  {plan === null
                    ? "The resulting amount comes from the preview."
                    : `= ${formatQuantity(plan.qty_parent)} packs · ${
                        plan.qty_child === null ? "—" : formatQuantity(plan.qty_child)
                      } pieces`}
                </Typography>
              </Stack>
            ) : null}

            {executeError && executeError.surface !== "fields" ? (
              <ErrorPanel error={execute.error} />
            ) : null}
            {executeError?.surface === "fields" ? (
              <Alert severity="error" role="alert">
                {executeError.message}
              </Alert>
            ) : null}

            <Stack direction="row" spacing={1}>
              <Button
                variant="contained"
                disabled={blocked || execute.isPending}
                onClick={() => {
                  execute.reset();
                  setStaged(true);
                }}
                data-testid="confirm-repack"
              >
                Confirm
              </Button>
              <Button
                onClick={() => {
                  setQty("");
                  setExecution(null);
                }}
                data-testid="cancel-repack"
              >
                Cancel
              </Button>
            </Stack>
          </Stack>
        </Paper>

        <RepackPreviewPanel
          plan={plan}
          mappingLabel={mapping === null ? null : directionOptionText(direction, mapping)}
          direction={direction}
          qtyEntered={qty.trim() !== ""}
          pending={preview.isFetching}
          error={preview.error}
          onRetry={() => void preview.refetch()}
        />
      </Box>

      <Dialog
        open={staged}
        onClose={() => setStaged(false)}
        aria-labelledby="confirm-repack-title"
        fullWidth
        maxWidth="sm"
        data-testid="confirm-repack-dialog"
      >
        <DialogTitle id="confirm-repack-title">Execute this repack?</DialogTitle>
        <DialogContent>
          <Typography variant="body2" component="p">
            This consumes FIFO layers and writes immutable stock movements; it cannot be undone.
          </Typography>
          <Stack spacing={0.5} sx={{ mt: 2 }}>
            <Typography variant="body2">
              {mapping === null ? "" : directionOptionText(direction, mapping)}
            </Typography>
            <Typography variant="body2" data-testid="confirm-repack-qty">
              Quantity: {qty} {direction === "FORWARD" ? "packs to open" : "packs to assemble"}
            </Typography>
            {plan?.destination_unit_cost ? (
              <Typography variant="body2" data-testid="confirm-repack-cost">
                Resulting unit cost: <Money amount={plan.destination_unit_cost} />
              </Typography>
            ) : null}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setStaged(false)}>Cancel</Button>
          <Button
            variant="contained"
            onClick={() => execute.mutate()}
            disabled={execute.isPending}
            data-testid="execute-repack"
          >
            Execute repack
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}

/**
 * The item's edges, one selectable row each (inventory spec §8, PRD §4.7 item 2).
 *
 * Every mapping the server names the item on **either side** of is here, with both readings of
 * its one ratio, so a product in the middle of a chain sees the edge it is the child of and the
 * edge it is the parent of. The operator selects the edge to work with — the screen holds a
 * mapping id, never "the item's mapping" — and the item's role in that edge is what the direction
 * toggle says out loud: parent ⇒ open, child ⇒ assemble.
 */
function MappingPicker({
  edges,
  itemId,
  selectedId,
  onSelect,
}: {
  edges: readonly RepackMapping[];
  itemId: number;
  selectedId: number | null;
  onSelect: (mappingId: number) => void;
}) {
  return (
    <Stack spacing={1} data-testid="mapping-picker">
      <Typography variant="subtitle2" component="h3">
        Mapping
      </Typography>
      <RadioGroup
        value={selectedId === null ? "" : String(selectedId)}
        onChange={(event) => onSelect(Number(event.target.value))}
        aria-label="Mapping"
      >
        {edges.map((edge) => {
          const role = edgeRole(edge, itemId);
          return (
            <FormControlLabel
              key={edge.id}
              value={String(edge.id)}
              data-testid={`mapping-edge-${edge.id}`}
              control={<Radio />}
              sx={{ alignItems: "flex-start" }}
              label={
                <Stack spacing={0.25} sx={{ py: 0.75 }}>
                  <Typography variant="body2">{edge.forward_label}</Typography>
                  <Typography variant="body2">{edge.reverse_label}</Typography>
                  {role === null ? null : (
                    <Typography variant="caption" color="text.secondary">
                      {role === "parent"
                        ? `This item is the parent — ${directionLabel("FORWARD").toLowerCase()}`
                        : `This item is the child — ${directionLabel("REVERSE").toLowerCase()}`}
                    </Typography>
                  )}
                </Stack>
              }
            />
          );
        })}
      </RadioGroup>
      <Typography variant="caption" color="text.secondary">
        Every edge the item belongs to is listed; select the one to work with. A product may be
        the child of one edge and the parent of another.
      </Typography>
    </Stack>
  );
}

/**
 * The state an item no edge names yet is in (PRD §4.7 item 2, spec §8).
 *
 * For a manager it is the way into the inline create. For a cashier it is a statement, not a
 * failure: defining a mapping is not their authority (PRD §4.5), so nothing here is clickable —
 * the item simply is not mapped yet, and a manager is who changes that. A read that failed is
 * still an error, shown beneath it for every role.
 */
function NoMappingYet({
  name,
  canDefine,
  error,
  onDefine,
}: {
  name: string;
  canDefine: boolean;
  error: unknown;
  onDefine: () => void;
}) {
  return (
    <Stack spacing={1} data-testid="no-mapping">
      <Typography variant="body2">{name} has no mapping yet.</Typography>
      {canDefine ? (
        <Box>
          <Button
            variant="outlined"
            size="small"
            onClick={onDefine}
            data-testid="define-mapping"
          >
            Define mapping
          </Button>
        </Box>
      ) : (
        <Typography variant="body2" color="text.secondary" data-testid="no-mapping-hint">
          A manager defines what a product becomes — ask one to map it. Once it is mapped, its
          edges, the quantity and the preview appear here.
        </Typography>
      )}
      {error ? <ErrorPanel error={error} /> : null}
    </Stack>
  );
}

/** The right column: the server's preview, rendered read-only (PRD §4.7). */
function RepackPreviewPanel({
  plan,
  mappingLabel,
  direction,
  qtyEntered,
  pending,
  error,
  onRetry,
}: {
  plan: RepackPlan | null;
  mappingLabel: string | null;
  direction: Direction;
  qtyEntered: boolean;
  pending: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  return (
    <Paper sx={{ p: 2 }} data-testid="repack-preview">
      <Stack spacing={2}>
        <Typography variant="h6" component="h2">
          The preview
        </Typography>

        {error ? <ErrorPanel error={error} onRetry={onRetry} /> : null}

        {plan === null ? (
          <Typography variant="body2" color="text.secondary" data-testid="preview-idle">
            {qtyEntered
              ? "Computing the preview…"
              : "A server-computed preview appears here once the quantity is entered."}
          </Typography>
        ) : (
          <Stack spacing={2}>
            <Typography variant="body2" data-testid="preview-direction">
              {mappingLabel ?? directionOptionText(direction, null)}
            </Typography>

            <Box data-testid="preview-on-hand">
              <Typography variant="subtitle2" component="h3" gutterBottom>
                On hand before
              </Typography>
              <Typography variant="body2">
                {plan.parent?.name ?? "Parent"}:{" "}
                {plan.parent ? formatQuantity(plan.parent.on_hand_qty) : "—"}
              </Typography>
              <Typography variant="body2">
                {plan.child?.name ?? "Child"}:{" "}
                {plan.child ? formatQuantity(plan.child.on_hand_qty) : "—"}
              </Typography>
            </Box>

            <Box data-testid="preview-movement">
              <Typography variant="subtitle2" component="h3" gutterBottom>
                The movement
              </Typography>
              {movementLines(plan).map((row) => (
                <Typography key={row.product} variant="body2">
                  {row.product} {row.sign}
                  {formatQuantity(row.qty)}
                </Typography>
              ))}
            </Box>

            <Box data-testid="preview-consumed">
              <Typography variant="subtitle2" component="h3" gutterBottom>
                Layers consumed, oldest first
              </Typography>
              {plan.consumed.length === 0 ? (
                <Typography variant="body2" color="text.secondary">
                  No layer can be consumed for this quantity.
                </Typography>
              ) : (
                <Table size="small">
                  <TableHead>
                    <TableRow>
                      <TableCell>Layer</TableCell>
                      <TableCell>Quantity</TableCell>
                      <TableCell>Unit cost</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {plan.consumed.map((layer) => (
                      <TableRow key={`${layer.layer_id}-${layer.qty}`}>
                        <TableCell>#{layer.layer_id ?? "—"}</TableCell>
                        <TableCell>{formatQuantity(layer.qty)}</TableCell>
                        <TableCell>
                          <Money amount={layer.unit_cost} />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </Box>

            <Box data-testid="preview-created">
              <Typography variant="subtitle2" component="h3" gutterBottom>
                Layer created
              </Typography>
              {plan.created === null ? (
                <Typography variant="body2" color="text.secondary">
                  Nothing is created while the preview is blocked.
                </Typography>
              ) : (
                <Typography variant="body2" data-testid="preview-created-cost">
                  {formatQuantity(plan.created.qty)} at{" "}
                  <Money amount={plan.created.unit_cost} /> per unit
                </Typography>
              )}
            </Box>

            <Box data-testid="preview-result">
              <Typography variant="subtitle2" component="h3" gutterBottom>
                Result
              </Typography>
              <Typography variant="body2">
                {plan.parent?.name ?? "Parent"} on hand after:{" "}
                {plan.parent_on_hand_after === null
                  ? "—"
                  : formatQuantity(plan.parent_on_hand_after)}
              </Typography>
              <Typography variant="body2">
                {plan.child?.name ?? "Child"} on hand after:{" "}
                {plan.child_on_hand_after === null
                  ? "—"
                  : formatQuantity(plan.child_on_hand_after)}
              </Typography>
              <Typography variant="body2" data-testid="preview-unit-cost">
                Resulting unit cost:{" "}
                {plan.destination_unit_cost === null ? (
                  "—"
                ) : (
                  <Money amount={plan.destination_unit_cost} />
                )}
              </Typography>
              <Typography variant="body2">
                Consumed cost:{" "}
                {plan.consumed_total_cost === null ? (
                  "—"
                ) : (
                  <Money amount={plan.consumed_total_cost} />
                )}
              </Typography>
              {showsRemainder(plan.remainder) ? (
                <Typography variant="caption" color="text.secondary">
                  Rounding remainder recorded on the movement: {plan.remainder}
                </Typography>
              ) : null}
              <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                The cost is a consequence of the mapping and the layers; it is never an input.
              </Typography>
            </Box>

            {plan.blockers.length > 0 ? (
              <Stack spacing={1} data-testid="preview-blockers">
                {plan.blockers.map((blocker) => (
                  <Alert severity="warning" key={blocker.code}>
                    {blocker.message}
                  </Alert>
                ))}
              </Stack>
            ) : null}

            {pending ? (
              <Typography variant="caption" color="text.secondary" aria-busy="true">
                Recomputing…
              </Typography>
            ) : null}
          </Stack>
        )}
      </Stack>
    </Paper>
  );
}

/** The inline mapping create: an existing or new child and the one stored ratio (§4.7 item 2). */
function MappingForm({
  parent,
  draft,
  onChange,
  typed,
  errorFor,
  error,
  onCancel,
  onSave,
  saving,
}: {
  parent: Product;
  draft: MappingDraft;
  onChange: (patch: Partial<MappingDraft>) => void;
  typed: { forward: string; reverse: string } | null;
  errorFor: (field: string) => string | undefined;
  /** The create's last refusal, shown as the server wrote it rather than swallowed. */
  error: PresentedError | null;
  onCancel: () => void;
  onSave: () => void;
  saving: boolean;
}) {
  const categories = useResourceQuery("categories", () => fetchCategories("active"), {
    status: "active",
  });
  // A product has at most one parent, so the child picker does not offer one that is already a
  // child of another edge (PRD §4.2). The rule is the server's; this read is what keeps the
  // operator from meeting it, and a stale list still gets the server's own refusal below.
  const allMappings = useResourceQuery("repackMappings", () => fetchRepackMappings(null), {
    product: "all",
  });
  const mappedChildren = (allMappings.data?.results ?? []).map((edge) => edge.child.id);
  const [newChild, setNewChild] = useState(false);

  return (
    <Stack spacing={1.5} data-testid="mapping-form">
      <Typography variant="subtitle2" component="h3">
        Define the mapping
      </Typography>

      {error === null ? null : <ErrorSurface presented={error} />}

      <Stack direction="row" spacing={1}>
        <Chip
          label={newChild ? "New child" : "Existing child"}
          onClick={() => setNewChild((current) => !current)}
          data-testid="child-mode"
        />
        <Typography variant="caption" color="text.secondary" sx={{ alignSelf: "center" }}>
          {newChild ? "Click to link an existing product instead." : "Click to create the child."}
        </Typography>
      </Stack>

      {newChild ? (
        <Stack spacing={1}>
          <UppercaseTextField
            name="child-name"
            label="Child product name"
            size="small"
            value={draft.new_child.name}
            onValueChange={(name) =>
              onChange({ new_child: { ...draft.new_child, name, }, child_id: null })
            }
            error={Boolean(errorFor("child"))}
            helperText={errorFor("child")}
            data-testid="child-name"
          />
          <TextField
            select
            label="Child category"
            size="small"
            value={draft.new_child.category === null ? "" : String(draft.new_child.category)}
            onChange={(event) =>
              onChange({
                new_child: {
                  ...draft.new_child,
                  category: event.target.value === "" ? null : Number(event.target.value),
                },
              })
            }
          >
            <MenuItem value="">No category</MenuItem>
            {(categories.data?.results ?? []).map((category: Category) => (
              <MenuItem key={category.id} value={String(category.id)}>
                {category.name}
              </MenuItem>
            ))}
          </TextField>
          <Stack direction="row" spacing={1}>
            <TextField
              label="Child cost price"
              size="small"
              type="text"
              inputMode="decimal"
              value={draft.new_child.cost_price}
              onChange={(event) =>
                onChange({ new_child: { ...draft.new_child, cost_price: event.target.value } })
              }
            />
            <TextField
              label="Child retail price"
              size="small"
              type="text"
              inputMode="decimal"
              value={draft.new_child.retail_price}
              onChange={(event) =>
                onChange({ new_child: { ...draft.new_child, retail_price: event.target.value } })
              }
            />
          </Stack>
        </Stack>
      ) : draft.child_id === null ? (
        <Stack spacing={1}>
          <StockedProductSearch
            label="Child product"
            excludeId={parent.id}
            excludeIds={mappedChildren}
            onPick={(product) =>
              onChange({
                child_id: product.id,
                new_child: { ...draft.new_child, name: product.name },
              })
            }
          />
          {draft.new_child.name ? (
            <Typography variant="body2" data-testid="chosen-child">
              Child: {draft.new_child.name}
            </Typography>
          ) : null}
          {errorFor("child") ? (
            <Typography variant="caption" color="error">
              {errorFor("child")}
            </Typography>
          ) : null}
        </Stack>
      ) : (
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <Chip label={`Child: ${draft.new_child.name}`} data-testid="chosen-child" />
          <Button
            size="small"
            onClick={() => onChange({ child_id: null, new_child: { ...draft.new_child, name: "" } })}
          >
            Change child
          </Button>
        </Stack>
      )}

      <TextField
        label={`Child units per 1 ${parent.name}`}
        size="small"
        type="text"
        inputMode="decimal"
        value={draft.ratio}
        onChange={(event) => onChange({ ratio: event.target.value })}
        error={Boolean(errorFor("ratio"))}
        helperText={errorFor("ratio")}
        data-testid="mapping-ratio"
      />

      {typed ? (
        <Stack spacing={0.5} data-testid="typed-directions">
          <Typography variant="body2">{typed.forward}</Typography>
          <Typography variant="body2">{typed.reverse}</Typography>
        </Stack>
      ) : (
        <Typography variant="caption" color="text.secondary">
          Both directions are shown as you type, so an ambiguous ratio cannot be saved.
        </Typography>
      )}

      <Stack direction="row" spacing={1}>
        <Button variant="contained" size="small" onClick={onSave} disabled={saving} data-testid="save-mapping">
          Save mapping
        </Button>
        <Button size="small" onClick={onCancel}>
          Cancel
        </Button>
      </Stack>
    </Stack>
  );
}
