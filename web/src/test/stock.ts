/**
 * Fixtures for the stock-flow screens' tests, shaped exactly as `inventory.serializers` and
 * `suppliers.serializers` emit them.
 *
 * Money is a 2dp string, quantities are 3dp strings, timestamps carry the shop offset
 * (frontend.md §9). The plan's layers and costs are server output: the tests read them back and
 * assert the screen renders them, never that the screen worked them out.
 */

import type {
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
