/**
 * A searchable select over **active stocked** products (inventory PRD §4.7 item 1, §5).
 *
 * The catalogue list is asked with the server's own filters (`kind=STOCKED`, `status=active`,
 * `search`), so a non-stock product is never offered — a service tracks no stock and cannot be
 * repacked or opened (PRD §1.1). `excludeId` keeps a product out of its own child list and
 * `excludeIds` keeps the products a rule already took out of it — a child that already has a
 * parent, say (PRD §4.2). Every business rule is still the server's.
 */

import Button from "@mui/material/Button";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { formatQuantity } from "../quantity/quantity";
import { useDebouncedValue } from "../sale/useDebouncedValue";
import { fetchProducts, type Product } from "./api";

export function StockedProductSearch({
  label,
  excludeId,
  excludeIds,
  onPick,
  showOnHand = true,
}: {
  label: string;
  excludeId?: number;
  /** Products a rule already ruled out, on top of `excludeId` (e.g. a child with a parent). */
  excludeIds?: readonly number[];
  onPick: (product: Product) => void;
  /**
   * Whether a hit shows `on hand`. The count sheet passes `false`: while a sheet is `OPEN` no
   * expected figure may appear on it (ADR 0024), and on-hand at the moment of the search is the
   * very figure the count is measured against.
   */
  showOnHand?: boolean;
}) {
  const [term, setTerm] = useState("");
  const debounced = useDebouncedValue(term.trim(), 300);
  const results = useResourceQuery(
    "products",
    () =>
      fetchProducts({
        search: debounced === "" ? undefined : debounced,
        kind: "STOCKED",
        status: "active",
        page_size: 10,
      }),
    { search: debounced, kind: "STOCKED", status: "active" },
  );
  const hits = (results.data?.results ?? []).filter(
    (hit) => hit.id !== excludeId && !excludeIds?.includes(hit.id),
  );

  return (
    <Stack spacing={1}>
      <UppercaseTextField
        name="stocked-product"
        label={label}
        placeholder="Search active stocked products"
        size="small"
        value={term}
        onValueChange={setTerm}
        fullWidth
        data-testid={`${label.toLowerCase().replace(/\s+/g, "-")}-search`}
      />
      {results.error ? (
        <ErrorPanel error={results.error} onRetry={() => void results.refetch()} />
      ) : null}
      {hits.length > 0 ? (
        <Stack spacing={0.5} data-testid="stocked-results">
          {hits.map((hit) => (
            <Button
              key={hit.id}
              onClick={() => {
                onPick(hit);
                setTerm("");
              }}
              sx={{ justifyContent: "space-between" }}
              size="small"
              data-testid={`stocked-hit-${hit.sku}`}
            >
              <span>
                {hit.name} · {hit.sku}
              </span>
              {showOnHand ? <span>{formatQuantity(hit.on_hand_qty)} on hand</span> : null}
            </Button>
          ))}
        </Stack>
      ) : results.data && results.data.results.length === 0 ? (
        <Typography variant="caption" color="text.secondary">
          No active stocked products match.
        </Typography>
      ) : null}
    </Stack>
  );
}
