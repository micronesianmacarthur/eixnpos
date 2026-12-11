/**
 * The right-hand column: the product search and the two quick-picks (PRD §3.1, §3.2).
 *
 * Search is debounced and **inline** — never a modal — because the operator's hands stay on the
 * keyboard and the cart must stay visible. An empty term shows nothing at all: the PRD's
 * "no full catalogue dump" is a rendering rule, not just a server cap. Enter adds the highlighted
 * hit at quantity 1 and the catalogue price; a non-stock product (a token or a pass-through item)
 * asks for its quantity first, because "1" of a variable-weight line is rarely what was weighed.
 *
 * Recents are the last twenty products added in this visit of the screen and live in its memory —
 * no draft is persisted anywhere (ADR 0006). Category browse is the catalogue's own two reads:
 * `GET /api/categories` and `GET /api/products?category=`.
 */

import Accordion from "@mui/material/Accordion";
import AccordionDetails from "@mui/material/AccordionDetails";
import AccordionSummary from "@mui/material/AccordionSummary";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Divider from "@mui/material/Divider";
import List from "@mui/material/List";
import ListItemButton from "@mui/material/ListItemButton";
import ListItemText from "@mui/material/ListItemText";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { IconChevronDown } from "@tabler/icons-react";
import { useState, type KeyboardEvent, type RefObject } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import {
  fetchCategories,
  fetchProducts,
  searchProducts,
  type Category,
  type Productish,
} from "./api";
import { useDebouncedValue } from "./useDebouncedValue";

export function ProductSearchPanel({
  onAdd,
  searchInputRef,
  recent,
}: {
  onAdd: (product: Productish) => void;
  searchInputRef: RefObject<HTMLInputElement | null>;
  recent: readonly Productish[];
}) {
  const [term, setTerm] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const query = term.trim();
  const debounced = useDebouncedValue(query);
  const results = useResourceQuery(
    "productSearch",
    () => searchProducts(debounced),
    { q: debounced },
    { enabled: debounced !== "" },
  );
  const hits = results.data ?? [];

  function add(product: Productish) {
    onAdd(product);
    setTerm("");
    setActiveIndex(0);
  }

  function onSearchKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((index) => Math.min(index + 1, Math.max(hits.length - 1, 0)));
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex((index) => Math.max(index - 1, 0));
      return;
    }
    if (event.key === "Enter") {
      const hit = hits[activeIndex];
      if (hit) {
        event.preventDefault();
        add(hit);
      }
    }
  }

  return (
    <Stack spacing={2}>
      <Paper sx={{ p: 2 }}>
        <Stack spacing={1.5}>
          <UppercaseTextField
            name="product-search"
            label="Search products"
            placeholder="Name or SKU"
            value={term}
            onValueChange={(next) => {
              setTerm(next);
              setActiveIndex(0);
            }}
            onKeyDown={onSearchKeyDown}
            inputRef={searchInputRef}
            autoFocus
            fullWidth
            size="small"
          />

          {query !== "" ? (
            <Box>
              {results.isPending ? (
                <Typography variant="body2" color="text.secondary" aria-busy="true">
                  Searching…
                </Typography>
              ) : results.error ? (
                <ErrorPanel error={results.error} onRetry={() => void results.refetch()} />
              ) : hits.length === 0 ? (
                <Typography variant="body2" color="text.secondary">
                  No products match.
                </Typography>
              ) : (
                <List dense aria-label="Product results" data-testid="search-results">
                  {hits.map((hit, index) => (
                    <ListItemButton
                      key={hit.id}
                      selected={index === activeIndex}
                      onClick={() => add(hit)}
                      data-testid={`search-hit-${hit.sku}`}
                    >
                      <ListItemText
                        primary={hit.name}
                        secondary={`${hit.sku} · ${formatQuantity(hit.on_hand_qty)} on hand`}
                      />
                      <Typography variant="body2" sx={{ fontWeight: 600 }}>
                        {hit.retail_price === null ? (
                          "No price"
                        ) : (
                          <Money amount={hit.retail_price} />
                        )}
                      </Typography>
                    </ListItemButton>
                  ))}
                </List>
              )}
            </Box>
          ) : null}
        </Stack>
      </Paper>

      {recent.length > 0 ? (
        <Paper sx={{ p: 2 }}>
          <Typography variant="subtitle2" component="h2" gutterBottom>
            Recents
          </Typography>
          <Box sx={{ display: "flex", flexWrap: "wrap", gap: 1 }}>
            {recent.map((product) => (
              <Chip
                key={product.id}
                label={`${product.sku} ${product.name}`}
                onClick={() => onAdd(product)}
                data-testid={`recent-${product.sku}`}
              />
            ))}
          </Box>
        </Paper>
      ) : null}

      <CategoryBrowser onAdd={onAdd} />
    </Stack>
  );
}

function CategoryBrowser({ onAdd }: { onAdd: (product: Productish) => void }) {
  const categories = useResourceQuery("categories", fetchCategories);
  const [expanded, setExpanded] = useState<number | null>(null);

  if (categories.error) {
    return (
      <Paper sx={{ p: 2 }}>
        <ErrorPanel error={categories.error} onRetry={() => void categories.refetch()} />
      </Paper>
    );
  }
  if (categories.isPending) {
    return (
      <Paper sx={{ p: 2 }}>
        <Typography variant="body2" color="text.secondary" aria-busy="true">
          Loading categories…
        </Typography>
      </Paper>
    );
  }

  const rows: Category[] = categories.data?.results ?? [];
  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="subtitle2" component="h2" gutterBottom>
        Categories
      </Typography>
      {rows.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          No categories yet.
        </Typography>
      ) : (
        rows.map((category) => (
          <Accordion
            key={category.id}
            disableGutters
            expanded={expanded === category.id}
            onChange={(_, isExpanded) => setExpanded(isExpanded ? category.id : null)}
          >
            <AccordionSummary expandIcon={<IconChevronDown size={18} />}>
              <Typography variant="body2">{category.name}</Typography>
            </AccordionSummary>
            <AccordionDetails sx={{ p: 0 }}>
              {expanded === category.id ? (
                <CategoryProducts categoryId={category.id} onAdd={onAdd} />
              ) : null}
            </AccordionDetails>
          </Accordion>
        ))
      )}
    </Paper>
  );
}

function CategoryProducts({
  categoryId,
  onAdd,
}: {
  categoryId: number;
  onAdd: (product: Productish) => void;
}) {
  const [page, setPage] = useState(1);
  const products = useResourceQuery(
    "products",
    () => fetchProducts(categoryId, page),
    { category: categoryId, page },
    { enabled: true },
  );
  const rows = products.data?.results ?? [];
  const pages = products.data?.pages ?? 1;

  return (
    <Box sx={{ pb: 1 }}>
      {products.error ? (
        <ErrorPanel error={products.error} onRetry={() => void products.refetch()} />
      ) : products.isPending ? (
        <Typography variant="body2" color="text.secondary" sx={{ p: 1 }} aria-busy="true">
          Loading products…
        </Typography>
      ) : rows.length === 0 ? (
        <Typography variant="body2" color="text.secondary" sx={{ p: 1 }}>
          No products in this category.
        </Typography>
      ) : (
        <List dense aria-label={`${categoryId} products`}>
          {rows.map((product) => (
            <ListItemButton
              key={product.id}
              onClick={() => onAdd(product)}
              disabled={product.retail_price === null}
              data-testid={`category-hit-${product.sku}`}
            >
              <ListItemText
                primary={product.name}
                secondary={`${product.sku} · ${formatQuantity(product.on_hand_qty)} on hand`}
              />
              <Typography variant="body2">
                {product.retail_price === null ? (
                  "No price"
                ) : (
                  <Money amount={product.retail_price} />
                )}
              </Typography>
            </ListItemButton>
          ))}
        </List>
      )}
      {pages > 1 ? (
        <>
          <Divider />
          <Stack direction="row" spacing={1} sx={{ p: 1, alignItems: "center" }}>
            <Button size="small" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              Previous
            </Button>
            <Typography variant="body2" color="text.secondary">
              Page {page} of {pages}
            </Typography>
            <Button size="small" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}>
              Next
            </Button>
          </Stack>
        </>
      ) : null}
    </Box>
  );
}
