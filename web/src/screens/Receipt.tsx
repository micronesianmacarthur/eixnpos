/**
 * `/receipt/:number` — the completed-sale receipt (PRD §8.1, §8.3; frontend.md §2).
 *
 * The screen reads `GET /api/sales/{number}/receipt` and renders the shared `ReceiptDocument`: the
 * title (`RECEIPT` or `INVOICE`), the lines, the tax extracted from the tax-inclusive prices, the
 * discounts, the total and the tenders are all the server's figures. The Sales manager's drawer
 * renders the same payload through the same component, so the two cannot drift (sales-manager
 * spec §7). Completion navigates here with the payload's own padded number, so a refresh of this
 * URL re-reads the same document.
 *
 * Close is the screen's only action and it changes nothing (PRD §8.2, §8.3; sales spec §7). It
 * steps one history entry back, so the operator lands on whatever opened the receipt — the till
 * after a completion, a reversal flow, a customer's history or the sales manager. A receipt that
 * is the session's first entry has nothing behind it: a refresh, a bookmark or a pasted link has
 * `location.key === "default"`, and Close goes to the dashboard with `replace` instead. The
 * document itself stays read-only — the drawer's copy does not grow the action.
 *
 * The business name is the shop's, from `GET /api/shop` — the project's name never appears on a
 * customer-facing document (AGENTS.md §6).
 */

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { useLocation, useNavigate, useParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import { DASHBOARD_PATH } from "../auth/guards";
import { fetchReceipt } from "../sale/api";
import { useShopSettings } from "../settings/shopSettings";
import { ReceiptDocument } from "./ReceiptDocument";

export function ReceiptScreen() {
  const { number } = useParams<{ number: string }>();
  const receiptNumber = number ?? "";
  const location = useLocation();
  const navigate = useNavigate();
  const shop = useShopSettings();
  const query = useResourceQuery(
    "receipt",
    () => fetchReceipt(receiptNumber),
    { number: receiptNumber },
    { enabled: receiptNumber !== "" },
  );
  const receipt = query.data;

  // The router keys the session's first location "default": every push or replace after it carries
  // a key of its own, so a receipt reached from a screen has something to go back to (spec §7).
  function close() {
    if (location.key === "default") {
      navigate(DASHBOARD_PATH, { replace: true });
      return;
    }
    navigate(-1);
  }

  return (
    <Box sx={{ display: "grid", placeItems: "start center" }}>
      <Stack spacing={2} sx={{ width: "100%", maxWidth: 720 }}>
        <Stack
          direction="row"
          spacing={1}
          sx={{ justifyContent: "flex-end" }}
          data-testid="receipt-actions"
        >
          <Button variant="contained" onClick={close}>
            Close
          </Button>
        </Stack>
        <Paper sx={{ width: "100%", p: { xs: 2, sm: 3 } }} data-testid="receipt">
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
      </Stack>
    </Box>
  );
}
