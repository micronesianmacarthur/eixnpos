# ADR 0020 — Found stock enters at a cost the manager states, prefilled from the newest layer

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md), [`0018-adjustment-posts-measured-difference.md`](0018-adjustment-posts-measured-difference.md), [`0013-money-storage.md`](0013-money-storage.md)

## Context

A negative difference is self-costing: it consumes FIFO layers and the value removed is what those layers cost. A positive difference has no such basis — units are on the shelf that the ledger never recorded, so there is no layer, no receipt and no supplier price behind them.

Two automatic answers were considered: the newest remaining layer's unit cost, and the weighted average of the remaining layers. Both write a price the shop never paid on those particular units. The first assumes the found stock was bought at the latest price, which is exactly the case a count cannot know; the second invents a unit cost no invoice contains, and every later "value on hand" figure inherits it. A product can also have no layers at all — counted stock for something never received in this ledger — leaving both answers undefined.

## Decision

1. Every **positive** line carries `unit_cost`, entered by the manager who posts, prefilled with the **newest remaining layer's** `unit_cost`; when the product has no layers, prefilled from `Product.cost_price`; when that is empty too, the field is blank and required.
2. The prefill is a hint only. **The stored value is whatever the line carried at posting**, and the FIFO layer created for that line carries the same cost.
3. The line records the cost as money at 2dp, rounded half-up at the boundary ([ADR 0013](0013-money-storage.md)), and the posting manager is the actor on the movement.
4. **A positive line with no cost cannot post**: the error names the product and asks for a cost. There is no implicit zero.
5. **Negative lines carry no entered cost**; their value is what the consumed layers cost, computed by the FIFO service.

## Consequences

- Valuation of found stock is **attributable**: the quantity, the value and the name of the person who stated the cost are all on the document, so a later question about where the extra value came from has one answer.
- The cost is an assertion the manager can get wrong, in either direction. The controls are the prefill (the ordinary case is one keystroke), the actor on the movement, and the variance report showing value alongside quantity. There is no second approver ([ADR 0016](0016-stock-adjustments-are-manager-posted.md)).
- **A product with neither a layer nor a catalog cost cannot be adjusted upward** until a cost is supplied. That is deliberate: the alternative is inventing one.
- Upward adjustments move valuation in a way that is visible as value appearing, not only units. The reporting must show the two separately or the number looks like a gain.
