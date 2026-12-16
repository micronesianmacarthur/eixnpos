/**
 * The default margin's suggestion beside a retail input (inventory PRD §1.3, §2.6; spec §8).
 *
 * One implementation for every surface that shows it: the receiving row and, through
 * `ProductFields`, the new-product dialog and the product edit form. The figure is the server's —
 * the browser never applies a margin itself (frontend.md §5) — and it is a label, never a write:
 * nothing here touches the retail field. A cost that is not yet a money string asks nothing, so
 * the hint is absent while the operator is mid-word.
 */

import Typography from "@mui/material/Typography";

import { useResourceQuery } from "../api/query";
import { isMoneyString } from "../money/money";
import { Money } from "../money/Money";
import { useDebouncedValue } from "../sale/useDebouncedValue";
import { fetchRetailPrefill } from "./api";

export function RetailHint({ cost }: { cost: string }) {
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
    <Typography
      component="span"
      variant="caption"
      color="text.secondary"
      data-testid="retail-suggestion"
    >
      Suggested: <Money amount={hint.data.retail_price} />
    </Typography>
  );
}
