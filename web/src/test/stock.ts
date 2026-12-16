/**
 * Fixtures for the stock-flow screens' tests, shaped exactly as `inventory.serializers` and
 * `suppliers.serializers` emit them.
 *
 * Money is a 2dp string, quantities are 3dp strings, timestamps carry the shop offset
 * (frontend.md §9). The plan's layers and costs are server output: the tests read them back and
 * assert the screen renders them, never that the screen worked them out.
 */

import type {
  OpeningStockCommit,
  OpeningStockPreview,
  OpeningStockResult,
  ReceivingDetail,
  RepackExecution,
  RepackMapping,
  RepackPlan,
} from "../inventory/stockApi";
import type { Product } from "../inventory/api";
import { product } from "./inventory";

/** The parent half of the carton → bottle mapping, with stock to open. */
export const CARTON: Product = product({
  id: 50,
  sku: "pck-0050",
  name: "CARTON OF WATER",
  category: { id: 1, name: "BEVERAGES" },
  cost_price: "24.00",
  retail_price: "36.00",
  min_stock_level: "2.000",
  on_hand_qty: "12.000",
  version: 7,
});

/** The child half: the bottle the carton breaks into. */
export const BOTTLE: Product = product({
  id: 42,
  sku: "bvr-0042",
  name: "BOTTLED WATER",
  on_hand_qty: "24.000",
});

export const MAPPING: RepackMapping = {
  id: 7,
  parent: { id: 50, sku: "pck-0050", name: "CARTON OF WATER" },
  child: { id: 42, sku: "bvr-0042", name: "BOTTLED WATER" },
  ratio: "20.000",
  forward_label: "1 CARTON OF WATER = 20 BOTTLED WATER",
  reverse_label: "20 BOTTLED WATER = 1 CARTON OF WATER",
};

/** The middle of a chain: the pack a carton opens into, and the parent of the pieces. */
export const PACK: Product = product({
  id: 51,
  sku: "pck-0051",
  name: "PACK OF WATER",
  cost_price: "2.40",
  retail_price: "3.60",
  min_stock_level: "4.000",
  on_hand_qty: "40.000",
  version: 2,
});

/** The end of that chain. */
export const PIECE: Product = product({
  id: 52,
  sku: "pce-0052",
  name: "PIECE OF WATER",
  cost_price: "0.12",
  retail_price: "0.20",
  min_stock_level: null,
  on_hand_qty: "800.000",
  version: 1,
});

/** A second pack size the same carton is broken into (PRD §4.2: a parent may have many children). */
export const PACK_OF_SIX: Product = product({
  id: 53,
  sku: "pck-0053",
  name: "PACK OF SIX",
  cost_price: "5.00",
  retail_price: "7.50",
  on_hand_qty: "0.000",
  version: 1,
});

/** `CARTON → PACK`: the edge above a middle product (PRD §4.2's chain). */
export const CARTON_PACK: RepackMapping = {
  id: 70,
  parent: { id: 50, sku: "pck-0050", name: "CARTON OF WATER" },
  child: { id: 51, sku: "pck-0051", name: "PACK OF WATER" },
  ratio: "10.000",
  forward_label: "1 CARTON OF WATER = 10 PACK OF WATER",
  reverse_label: "10 PACK OF WATER = 1 CARTON OF WATER",
};

/** `PACK → PIECE`: the edge below it — the same pack is now the parent. */
export const PACK_PIECE: RepackMapping = {
  id: 71,
  parent: { id: 51, sku: "pck-0051", name: "PACK OF WATER" },
  child: { id: 52, sku: "pce-0052", name: "PIECE OF WATER" },
  ratio: "20.000",
  forward_label: "1 PACK OF WATER = 20 PIECE OF WATER",
  reverse_label: "20 PIECE OF WATER = 1 PACK OF WATER",
};

/** The edge a chain is extended with: the middle product as the parent of a second pack size. */
export const PACK_SIX: RepackMapping = {
  id: 72,
  parent: { id: 51, sku: "pck-0051", name: "PACK OF WATER" },
  child: { id: 53, sku: "pck-0053", name: "PACK OF SIX" },
  ratio: "6.000",
  forward_label: "1 PACK OF WATER = 6 PACK OF SIX",
  reverse_label: "6 PACK OF SIX = 1 PACK OF WATER",
};

/** A clean forward preview: 12 cartons out, 240 bottles in. */
export const PLAN: RepackPlan = {
  direction: "FORWARD",
  mapping_id: 7,
  parent: CARTON,
  child: BOTTLE,
  ratio: "20.000",
  qty_parent: "12.000",
  qty_child: "240.000",
  source_qty: "12.000",
  destination_qty: "240.000",
  source_available: "12.000",
  consumed: [
    { layer_id: 900, qty: "10.000", unit_cost: "24.00" },
    { layer_id: 901, qty: "2.000", unit_cost: "25.40" },
  ],
  created: { layer_id: null, qty: "240.000", unit_cost: "1.21" },
  consumed_total_cost: "290.80",
  destination_unit_cost: "1.21",
  remainder: "0.4",
  parent_on_hand_after: "0.000",
  child_on_hand_after: "264.000",
  blockers: [],
};

/** The same mapping read backwards: 12 cartons assembled, 240 bottles out. */
export const REVERSE_PLAN: RepackPlan = {
  ...PLAN,
  direction: "REVERSE",
  parent: CARTON,
  child: BOTTLE,
  qty_parent: "12.000",
  qty_child: "240.000",
  source_qty: "240.000",
  destination_qty: "12.000",
  source_available: "264.000",
  parent_on_hand_after: "24.000",
  child_on_hand_after: "24.000",
};

/** A preview the server refuses to let confirm: the layers cannot cover the quantity. */
export const BLOCKED_PLAN: RepackPlan = {
  ...PLAN,
  consumed: [],
  created: null,
  consumed_total_cost: null,
  destination_unit_cost: null,
  remainder: null,
  parent_on_hand_after: "0.000",
  child_on_hand_after: "24.000",
  blockers: [
    {
      code: "insufficient_stock",
      message:
        "pck-0050 CARTON OF WATER has 12 on hand; 8 short of the 20 requested.",
      field: "qty",
      product_id: 50,
    },
  ],
};

export const EXECUTION: RepackExecution = {
  id: 1234,
  direction: "FORWARD",
  mapping_id: 7,
  parent_id: 50,
  parent_name: "CARTON OF WATER",
  child_id: 42,
  child_name: "BOTTLED WATER",
  ratio: "20.000",
  qty_parent: "12.000",
  qty_child: "240.000",
  consumed: PLAN.consumed,
  consumed_total_cost: "290.80",
  destination_unit_cost: "1.21",
  remainder: "0.4",
  operator_id: 2,
  operator_name: "Mary Manager",
  at: "2026-12-12T14:32:00+11:00",
};

export const RECEIVING: ReceivingDetail = {
  id: 12,
  at: "2026-12-12T14:32:00+11:00",
  supplier_id: 4,
  supplier_name: "ACME SUPPLY",
  supplier_ref: "INV-77",
  operator_id: 2,
  operator_name: "Mary Manager",
  owner_contribution_amount: null,
  total_cost: "38.40",
  lines: [
    {
      id: 501,
      product_id: 42,
      sku: "bvr-0042",
      name: "BOTTLED WATER",
      qty: "12.000",
      unit_cost: "1.20",
      retail_price: "2.00",
      line_cost: "14.40",
      update_master: true,
    },
    {
      id: 502,
      product_id: 43,
      sku: "sna-0043",
      name: "SALTED CRACKERS",
      qty: "3.000",
      unit_cost: "8.00",
      retail_price: "10.00",
      line_cost: "24.00",
      update_master: false,
    },
  ],
};

export const OPENING_RESULT: OpeningStockResult = {
  product: product({ on_hand_qty: "36.000" }),
  layer: {
    id: 77,
    product_id: 42,
    qty: "12.000",
    unit_cost: "1.20",
    at: "2026-12-12T14:32:00+11:00",
    source_type: "OPENING_STOCK",
  },
};

/**
 * A clean dry run, as `services.opening_stock_import` answers it: the row's own cells and no
 * errors, both categories already in the catalogue so nothing is added (PRD §5). `line` is the
 * 1-based data row, so it matches the spreadsheet.
 */
export const OPENING_PREVIEW: OpeningStockPreview = {
  rows: [
    {
      line: 1,
      values: {
        name: "Green Tea",
        category: "BEVERAGES",
        cost: "1.20",
        qty: "10",
        price: "2.00",
        min_stock: "3",
      },
      errors: [],
      new_category: null,
      similar_to: null,
    },
    {
      line: 2,
      values: {
        name: "Crisps",
        category: "BEVERAGES",
        cost: "0.75",
        qty: "4",
        price: "1.50",
        min_stock: "0",
      },
      errors: [],
      new_category: null,
      similar_to: null,
    },
  ],
  new_categories: [],
  ok_count: 2,
  error_count: 0,
};

/**
 * A file that adds two categories, one of them a near neighbour of an existing one (PRD §5): the
 * server names both, warns about `BEVERAGES`, and still counts every row ready.
 */
export const OPENING_PREVIEW_NEW: OpeningStockPreview = {
  rows: [
    {
      line: 1,
      values: {
        name: "Green Tea",
        category: "BEVERAGES",
        cost: "1.20",
        qty: "10",
        price: "2.00",
        min_stock: "3",
      },
      errors: [],
      new_category: "BEVERAGES",
      similar_to: "BEVERAGE",
    },
    {
      line: 2,
      values: {
        name: "Crisps",
        category: "SNACKS",
        cost: "0.75",
        qty: "4",
        price: "1.50",
        min_stock: "0",
      },
      errors: [],
      new_category: "SNACKS",
      similar_to: null,
    },
  ],
  new_categories: [{ name: "BEVERAGES", similar_to: "BEVERAGE" }, { name: "SNACKS" }],
  ok_count: 2,
  error_count: 0,
};

/** The same file with one refused row: the preview names the row and the column at fault. */
export const OPENING_PREVIEW_DIRTY: OpeningStockPreview = {
  rows: [
    OPENING_PREVIEW.rows[0]!,
    {
      line: 2,
      values: {
        name: "Mystery Item",
        category: "BEVERAGES",
        cost: "abc",
        qty: "1",
        price: "2.00",
        min_stock: "0",
      },
      errors: [
        {
          field: "cost",
          message: "Enter a number.",
        },
      ],
      new_category: null,
      similar_to: null,
    },
  ],
  new_categories: [],
  ok_count: 1,
  error_count: 1,
};

/** The batch a commit reports: the two products, their quantities and the batch's total cost. */
export const OPENING_COMMIT: OpeningStockCommit = {
  rows: OPENING_PREVIEW.rows,
  new_categories: OPENING_PREVIEW.new_categories,
  ok_count: 2,
  error_count: 0,
  committed: true,
  replayed: false,
  lines: [
    {
      id: 61,
      sku: "bvr-0061",
      name: "GREEN TEA",
      qty: "10.000",
      cost: "1.20",
      line_cost: "12.00",
    },
    {
      id: 62,
      sku: "bvr-0062",
      name: "CRISPS",
      qty: "4.000",
      cost: "0.75",
      line_cost: "3.00",
    },
  ],
  line_count: 2,
  total_cost: "15.00",
};
