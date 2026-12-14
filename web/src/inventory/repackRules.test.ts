import { describe, expect, it } from "vitest";

import {
  BLOCKED_PLAN,
  CARTON_PACK,
  MAPPING,
  PACK_PIECE,
  PLAN,
  REVERSE_PLAN,
} from "../test/stock";
import {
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
} from "./repackRules";

/**
 * The repack screen's wording and request shaping (PRD §4.6, §4.7). The numbers themselves are
 * the server's; what these tests pin is that the screen names both directions from one ratio,
 * labels the quantity by direction, reads the item's role off the edge rather than off the item,
 * and sends exactly one of the two child shapes.
 */

describe("the item's role in an edge", () => {
  it("is the side of the edge the item is on, for an item on either side", () => {
    // The pack is the child above and the parent below — one item, two roles (PRD §4.2).
    expect(edgeRole(CARTON_PACK, 51)).toBe("child");
    expect(edgeRole(PACK_PIECE, 51)).toBe("parent");
    expect(edgeRole(MAPPING, 50)).toBe("parent");
    expect(edgeRole(MAPPING, 42)).toBe("child");
    // An edge that does not name the item at all names no role.
    expect(edgeRole(MAPPING, 99)).toBeNull();
  });

  it("starts the direction from that role: the parent opens, the child assembles", () => {
    expect(directionForRole("parent")).toBe("FORWARD");
    expect(directionForRole("child")).toBe("REVERSE");
  });
});

describe("the direction in words", () => {
  it("names the two directions and shows the ratio in each direction's order once mapped", () => {
    expect(directionLabel("FORWARD")).toBe("Open a pack");
    expect(directionLabel("REVERSE")).toBe("Assemble packs");

    expect(directionOptionText("FORWARD", MAPPING)).toBe(
      "Open a pack — 1 CARTON OF WATER = 20 BOTTLED WATER",
    );
    expect(directionOptionText("REVERSE", MAPPING)).toBe(
      "Assemble packs — 20 BOTTLED WATER = 1 CARTON OF WATER",
    );
    // Before a mapping exists there is no ratio to state, only the direction.
    expect(directionOptionText("FORWARD", null)).toBe("Open a pack");
  });

  it("labels the quantity by direction — the input is always the packs figure", () => {
    expect(quantityLabel("FORWARD")).toBe("Packs to open");
    expect(quantityLabel("REVERSE")).toBe("Packs to assemble");
  });
});

describe("the movement", () => {
  it("takes from the parent and gives to the child forward", () => {
    expect(movementLines(PLAN)).toEqual([
      { product: "CARTON OF WATER", sign: "-", qty: "12.000" },
      { product: "BOTTLED WATER", sign: "+", qty: "240.000" },
    ]);
  });

  it("is the mirror image in reverse", () => {
    expect(movementLines(REVERSE_PLAN)).toEqual([
      { product: "CARTON OF WATER", sign: "+", qty: "12.000" },
      { product: "BOTTLED WATER", sign: "-", qty: "240.000" },
    ]);
  });

  it("still names a movement when the preview is blocked", () => {
    // A blocked plan keeps the quantities it was asked for; only the layers and cost are absent.
    expect(movementLines(BLOCKED_PLAN)).toEqual([
      { product: "CARTON OF WATER", sign: "-", qty: "12.000" },
      { product: "BOTTLED WATER", sign: "+", qty: "240.000" },
    ]);
  });
});

describe("the quantity", () => {
  it("is previewable only as a positive 3dp number", () => {
    expect(positiveQuantity("12")).toBe(true);
    expect(positiveQuantity("0.001")).toBe(true);
    expect(positiveQuantity("0")).toBe(false);
    expect(positiveQuantity("0.000")).toBe(false);
    expect(positiveQuantity("")).toBe(false);
    expect(positiveQuantity("twelve")).toBe(false);
  });

  it("goes to the wire at 3dp, or as typed so the server can refuse it", () => {
    expect(quantityForRequest("12")).toBe("12.000");
    expect(quantityForRequest(" 1.5 ")).toBe("1.500");
    expect(quantityForRequest("twelve")).toBe("twelve");
  });
});

describe("the rounding remainder", () => {
  it("is shown only when the split did not come out exact", () => {
    expect(showsRemainder("0.4")).toBe(true);
    expect(showsRemainder("0.0013")).toBe(true);
    expect(showsRemainder("0")).toBe(false);
    expect(showsRemainder("0.0000")).toBe(false);
    expect(showsRemainder(null)).toBe(false);
  });
});

describe("the mapping definition's body", () => {
  it("links an existing child by id and never sends a new-child object", () => {
    const draft = { ...emptyMappingDraft(), child_id: 42, ratio: "20" };

    expect(mappingPayload(50, draft)).toEqual({ parent: 50, ratio: "20", child_id: 42 });
  });

  it("creates a child from a name and category, omitting blank prices", () => {
    const draft = {
      ...emptyMappingDraft(),
      ratio: "20",
      new_child: { name: "bottled water", category: 1, cost_price: "", retail_price: "2.00" },
    };

    expect(mappingPayload(50, draft)).toEqual({
      parent: 50,
      ratio: "20",
      child: { name: "bottled water", category: 1, retail_price: "2.00" },
    });
  });

  it("answers null until there is a ratio and a child", () => {
    expect(mappingPayload(50, emptyMappingDraft())).toBeNull();
    expect(mappingPayload(50, { ...emptyMappingDraft(), ratio: "20" })).toBeNull();
  });
});

describe("the typed directions", () => {
  it("renders both readings as typed, so an ambiguous ratio cannot be saved", () => {
    expect(typedDirections("CARTON OF WATER", "BOTTLED WATER", "20")).toEqual({
      forward: "1 CARTON OF WATER = 20 BOTTLED WATER",
      reverse: "20 BOTTLED WATER = 1 CARTON OF WATER",
    });
    expect(typedDirections("CARTON OF WATER", "BOTTLED WATER", "")).toBeNull();
    expect(typedDirections("CARTON OF WATER", "", "20")).toBeNull();
  });
});
