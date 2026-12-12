/**
 * `/receipt/:number` — the completed-sale receipt (PRD §8.1; frontend.md §2).
 *
 * The screen reads `GET /api/sales/{number}/receipt` and renders the shared `ReceiptDocument`: the
 * title (`RECEIPT` or `INVOICE`), the lines, the tax extracted from the tax-inclusive prices, the
 * discounts, the total and the tenders are all the server's figures. The Sales manager's drawer
 * renders the same payload through the same component, so the two cannot drift (sales-manager
 * spec §7). Completion navigates here with the payload's own padded number, so a refresh of this
 * URL re-reads the same document.
 *
 * The business name is the shop's, from `GET /api/shop` — the project's name never appears on a
 * customer-facing document (AGENTS.md §6).
 */

import Box from "@mui/material/Box";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { useParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import { fetchReceipt } from "../sale/api";
import { useShopSettings } from "../settings/shopSettings";
import { ReceiptDocument } from "./ReceiptDocument";

export function ReceiptScreen() {
  const { number } = useParams<{ number: string }>();
  const receiptNumber = number ?? "";
  const shop = useShopSettings();
  const query = useResourceQuery(
    "receipt",
    () => fetchReceipt(receiptNumber),
    { number: receiptNumber },
    { enabled: receiptNumber !== "" },
  );
  const receipt = query.data;

  return (
    <Box sx={{ display: "grid", placeItems: "start center" }}>
      <Paper sx={{ width: "100%", maxWidth: 720, p: { xs: 2, sm: 3 } }} data-testid="receipt">
        {query.isPending ? (
          <Typography variant="body2" color="text.secondary" aria-busy="true">
            Loading the receipt…
          </Typography>
        ) : query.error ? (
          <Stack spacing={2}>
            <ErrorPanel
              error={query.error}
              emptyState={
                <Stack spacing={1}>
                  <Typography variant="h5" component="h1">
                    Receipt not found
                  </Typography>
                  <Typography variant="body2" color="text.secondary">
                    No sale carries that number.
                  </Typography>
                </Stack>
              }
              onRetry={() => void query.refetch()}
            />
          </Stack>
        ) : receipt ? (
          <ReceiptDocument receipt={receipt} businessName={shop.data?.business_name ?? null} />
        ) : null}
      </Paper>
    </Box>
  );
}
