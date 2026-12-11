/**
 * `/receipt/:number` — the completed-sale receipt (PRD §8.1; frontend.md §2).
 *
 * The screen renders `GET /api/sales/{number}/receipt` and nothing else: the title (`RECEIPT` or
 * `INVOICE`), the lines, the tax extracted from the tax-inclusive prices, the discounts, the total
 * and the tenders are all the server's figures. Completion navigates here with the payload's own
 * padded number, so a refresh of this URL re-reads the same document.
 *
 * The business name is the shop's, from `GET /api/shop` — the project's name never appears on a
 * customer-facing document (AGENTS.md §6).
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Divider from "@mui/material/Divider";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Typography from "@mui/material/Typography";
import { useParams } from "react-router";
import type { ReactNode } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { fetchReceipt } from "../sale/api";
import { useShopSettings } from "../settings/shopSettings";
import { formatShopDateTime } from "../time/time";

function Field({ label, value }: { label: string; value: ReactNode }) {
  return (
    <Stack direction="row" spacing={2} sx={{ justifyContent: "space-between" }}>
      <Typography variant="body2" color="text.secondary">
        {label}
      </Typography>
      <Typography variant="body2">{value}</Typography>
    </Stack>
  );
}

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
          <Stack spacing={2}>
            <Stack spacing={0.5}>
              {shop.data?.business_name ? (
                <Typography variant="subtitle1" data-testid="receipt-business">
                  {shop.data.business_name}
                </Typography>
              ) : null}
              <Typography variant="h4" component="h1" data-testid="receipt-title">
                {receipt.documents.length > 1
                  ? receipt.documents.map((document) => document.title).join(" + ")
                  : receipt.title}
              </Typography>
              <Typography variant="h6" component="p" data-testid="receipt-number">
                {receipt.number}
              </Typography>
            </Stack>

            {receipt.voided ? (
              <Alert severity="warning" data-testid="receipt-voided">
                Voided {formatShopDateTime(receipt.voided.at)} by {receipt.voided.by} —{" "}
                {receipt.voided.reason}
              </Alert>
            ) : null}

            <Divider />

            <Stack spacing={1}>
              <Field label="When" value={formatShopDateTime(receipt.at)} />
              <Field label="Session" value={receipt.session_ref} />
              <Field label="Cashier" value={receipt.cashier} />
              <Field label="Customer" value={receipt.customer ?? "Walk-in"} />
            </Stack>

            <Divider />

            <Table size="small" aria-label="Receipt lines">
              <TableHead>
                <TableRow>
                  <TableCell>Item</TableCell>
                  <TableCell align="right">Qty</TableCell>
                  <TableCell align="right">Unit price</TableCell>
                  <TableCell align="right">Line total</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {receipt.lines.map((line) => (
                  <TableRow
                    key={`${line.sku}-${line.name}`}
                    data-testid={`receipt-line-${line.sku}`}
                  >
                    <TableCell>
                      <Typography variant="body2">{line.name}</Typography>
                      <Typography variant="caption" color="text.secondary">
                        {line.sku}
                      </Typography>
                    </TableCell>
                    <TableCell align="right">{formatQuantity(line.qty)}</TableCell>
                    <TableCell align="right">
                      <Money amount={line.unit_price} />
                    </TableCell>
                    <TableCell align="right">
                      <Money amount={line.line_total} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>

            <Divider />

            <Stack spacing={1}>
              <Field label="Subtotal" value={<Money amount={receipt.subtotal} />} />
              <Field label="Tax included" value={<Money amount={receipt.tax_included} />} />
              <Field label="Discounts" value={<Money amount={receipt.discounts} />} />
              <Stack direction="row" spacing={2} sx={{ justifyContent: "space-between" }}>
                <Typography variant="subtitle1">Total</Typography>
                <Typography variant="h5" component="p" data-testid="receipt-total">
                  <Money amount={receipt.total} />
                </Typography>
              </Stack>
            </Stack>

            <Divider />

            <Stack spacing={1} data-testid="receipt-tenders">
              <Typography variant="subtitle2" component="h2">
                Tenders
              </Typography>
              {receipt.tenders.map((tender) => (
                <Stack
                  key={`${tender.method}-${tender.amount}`}
                  direction="row"
                  spacing={2}
                  sx={{ justifyContent: "space-between" }}
                >
                  <Typography variant="body2">{tender.label}</Typography>
                  <Typography variant="body2">
                    <Money amount={tender.amount} />
                    {tender.change_due === null ? null : (
                      <>
                        {" — change "}
                        <Money amount={tender.change_due} />
                      </>
                    )}
                  </Typography>
                </Stack>
              ))}
              {receipt.change_due !== "0.00" ? (
                <Field label="Change due" value={<Money amount={receipt.change_due} />} />
              ) : null}
            </Stack>

            <Divider />

            {/* A fully paid sale is one RECEIPT; a mixed sale prints the money taken and the
                amount charged to the account as two documents under the same number (PRD §8.1). */}
            <Stack spacing={1} data-testid="receipt-documents">
              <Typography variant="subtitle2" component="h2">
                Documents
              </Typography>
              {receipt.documents.map((document) => (
                <Stack
                  key={`${document.title}-${document.total}`}
                  direction="row"
                  spacing={2}
                  sx={{ justifyContent: "space-between" }}
                  data-testid={`receipt-document-${document.title}`}
                >
                  <Typography variant="body2">{document.title}</Typography>
                  <Typography variant="body2">
                    <Money amount={document.total} />
                  </Typography>
                </Stack>
              ))}
            </Stack>
          </Stack>
        ) : null}
      </Paper>
    </Box>
  );
}
