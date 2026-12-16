/**
 * The product form's fields, shared by the create dialog and the detail screen's edit mode
 * (inventory PRD §1.2-§1.3, spec §8; frontend.md §7).
 *
 * There is **no tax-category control**: v1 keeps the band on the backend and has no user-facing
 * tax UI (PRD §1.2), so this component never renders one and `draftToPayload` never sends one.
 * Money is `type="text"` with `inputMode="decimal"` and validated as strings; the minimum stock is
 * a 3dp quantity and only offered for a stocked product. A pass-through token is a non-stock
 * product whose retail is its cost, so the retail input mirrors the cost and cannot drift. The
 * retail field also carries the server's **Suggested: $x** hint (PRD §1.3) — in its helper slot
 * only when that slot has no error, and never for a pass-through token, whose margin is zero by
 * rule (PRD §2.4).
 */

import Box from "@mui/material/Box";
import Checkbox from "@mui/material/Checkbox";
import FormControlLabel from "@mui/material/FormControlLabel";
import MenuItem from "@mui/material/MenuItem";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import type { Category, ProductDraft, SupplierOption, SupplierRow } from "./api";
import { RetailHint } from "./RetailHint";
import { UppercaseTextField } from "../input/UppercaseTextField";

/** Two columns above 1024 px, one below; the money row is three across on a wide screen. */
const TWO_COLUMNS = {
  display: "grid",
  gridTemplateColumns: { xs: "1fr", md: "repeat(2, minmax(0, 1fr))" },
  gap: 2,
} as const;

const THREE_COLUMNS = {
  display: "grid",
  gridTemplateColumns: { xs: "1fr", sm: "repeat(3, minmax(0, 1fr))" },
  gap: 2,
} as const;

export function ProductFields({
  draft,
  onChange,
  categories,
  suppliers,
  currentSupplier,
  errors,
  idPrefix = "product",
}: {
  draft: ProductDraft;
  onChange: (patch: Partial<ProductDraft>) => void;
  categories: Category[];
  suppliers: SupplierOption[];
  /** The row's stored supplier, which an archived one is absent from `suppliers`. */
  currentSupplier?: SupplierRow | null;
  errors: Record<string, string>;
  idPrefix?: string;
}) {
  const supplierOptions = withCurrentSupplier(suppliers, currentSupplier);
  const categoryOptions = withCurrentCategory(categories, draft.category);
  const passThrough = draft.kind === "NON_STOCK" && draft.is_pass_through;

  function changeKind(kind: ProductDraft["kind"]): void {
    if (kind === "STOCKED") {
      onChange({ kind, is_pass_through: false, min_stock_level: "" });
    } else {
      onChange({ kind });
    }
  }

  return (
    <Box data-testid={`${idPrefix}-fields`}>
      <Box sx={TWO_COLUMNS}>
        <UppercaseTextField
          name="name"
          label="Name"
          size="small"
          fullWidth
          required
          value={draft.name}
          onValueChange={(name) => onChange({ name })}
          error={Boolean(errors.name)}
          helperText={errors.name}
          data-testid={`${idPrefix}-name`}
        />

        <TextField
          select
          label="Kind"
          size="small"
          fullWidth
          value={draft.kind}
          onChange={(event) => changeKind(event.target.value as ProductDraft["kind"])}
          data-testid={`${idPrefix}-kind`}
        >
          <MenuItem value="STOCKED">Stocked</MenuItem>
          <MenuItem value="NON_STOCK">Non-stock</MenuItem>
        </TextField>

        <TextField
          select
          label="Category"
          size="small"
          fullWidth
          value={draft.category === null ? "" : String(draft.category)}
          onChange={(event) =>
            onChange({
              category: event.target.value === "" ? null : Number(event.target.value),
            })
          }
          error={Boolean(errors.category)}
          helperText={errors.category}
          data-testid={`${idPrefix}-category`}
        >
          <MenuItem value="">No category</MenuItem>
          {categoryOptions.map((category) => (
            <MenuItem key={category.id} value={String(category.id)}>
              {category.name}
              {category.is_archived ? " (archived)" : ""}
            </MenuItem>
          ))}
        </TextField>

        <TextField
          select
          label="Supplier"
          size="small"
          fullWidth
          value={draft.supplier === null ? "" : String(draft.supplier)}
          onChange={(event) =>
            onChange({ supplier: event.target.value === "" ? null : Number(event.target.value) })
          }
          error={Boolean(errors.supplier)}
          helperText={errors.supplier}
          data-testid={`${idPrefix}-supplier`}
        >
          <MenuItem value="">No supplier</MenuItem>
          {supplierOptions.map((supplier) => (
            <MenuItem key={supplier.id} value={String(supplier.id)}>
              {supplier.name}
              {supplier.archived ? " (archived)" : ""}
            </MenuItem>
          ))}
        </TextField>
      </Box>

      <Box sx={{ ...THREE_COLUMNS, mt: 2 }}>
        <TextField
          label="Cost price"
          size="small"
          fullWidth
          type="text"
          inputMode="decimal"
          value={draft.cost_price}
          onChange={(event) =>
            onChange({
              cost_price: event.target.value,
              ...(passThrough ? { retail_price: event.target.value } : {}),
            })
          }
          error={Boolean(errors.cost_price)}
          helperText={errors.cost_price}
          data-testid={`${idPrefix}-cost-price`}
        />

        <TextField
          label="Retail price"
          size="small"
          fullWidth
          type="text"
          inputMode="decimal"
          value={passThrough ? draft.cost_price : draft.retail_price}
          disabled={passThrough}
          onChange={(event) => onChange({ retail_price: event.target.value })}
          error={Boolean(errors.retail_price)}
          helperText={
            errors.retail_price ??
            (passThrough ? (
              "A pass-through token sells at cost — the price mirrors it."
            ) : (
              <RetailHint cost={draft.cost_price} />
            ))
          }
          data-testid={`${idPrefix}-retail-price`}
        />

        {draft.kind === "STOCKED" ? (
          <TextField
            label="Minimum stock"
            size="small"
            fullWidth
            type="text"
            inputMode="decimal"
            value={draft.min_stock_level}
            onChange={(event) => onChange({ min_stock_level: event.target.value })}
            error={Boolean(errors.min_stock_level)}
            helperText={errors.min_stock_level ?? "Used for the low-stock alert; three decimals."}
            data-testid={`${idPrefix}-min-stock`}
          />
        ) : (
          <Box sx={{ alignSelf: "center" }}>
            <Typography variant="body2" color="text.secondary" data-testid={`${idPrefix}-no-stock`}>
              A non-stock product tracks no quantity, so it has no minimum.
            </Typography>
          </Box>
        )}
      </Box>

      <Box sx={{ mt: 1 }}>
        <FormControlLabel
          control={
            <Checkbox
              checked={passThrough}
              disabled={draft.kind !== "NON_STOCK"}
              onChange={(event) =>
                onChange({
                  is_pass_through: event.target.checked,
                  ...(event.target.checked ? { retail_price: draft.cost_price } : {}),
                })
              }
            />
          }
          label="Pass-through token (sold at cost)"
        />
        {draft.kind === "STOCKED" ? (
          <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
            Only a non-stock product can be a pass-through token.
          </Typography>
        ) : null}
        {errors.is_pass_through ? (
          <Typography variant="caption" color="error" sx={{ display: "block" }}>
            {errors.is_pass_through}
          </Typography>
        ) : null}
      </Box>
    </Box>
  );
}

/** The selector's options plus the row's stored supplier, which may have been archived since. */
function withCurrentSupplier(
  suppliers: SupplierOption[],
  current: SupplierRow | null | undefined,
): (SupplierOption & { archived?: boolean })[] {
  if (!current || suppliers.some((supplier) => supplier.id === current.id)) {
    return suppliers;
  }
  return [...suppliers, { id: current.id, name: current.name, archived: !current.is_active }];
}

/**
 * The selector's active options plus the product's current category, archived or not. The screen
 * passes the row's own category in when it is no longer offered, so the current value renders with
 * its real name; the synthetic name is only a last resort.
 */
function withCurrentCategory(categories: Category[], currentId: number | null): Category[] {
  if (currentId === null || categories.some((category) => category.id === currentId)) {
    return categories;
  }
  return [...categories, { id: currentId, name: `Category #${currentId}`, is_archived: true }];
}
