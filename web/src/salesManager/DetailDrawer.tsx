/**
 * The Sales manager's drawer: one sale or one return document, read-only.
 *
 * The drawer is the screen's detail view (PRD §2): a sale shows its header, lines with the quantity
 * already returned, tenders, every return against it and its void record, plus the receipt tab that
 * re-displays the same document the customer was handed; a return shows its lines with restock
 * flags, its refunds, its reason, its operator and its approver.
 *
 * There is no editable control anywhere in here — no input, no toggle, no form. The only two
 * actions are the hand-offs of PRD §7, and they are navigations validated by the server:
 *
 * - **Void** is shown to every role for a sale in the open session and lands in `/sale?mode=void`.
 * - **Return** is manager/admin only. A posted sale with no session open renders it disabled with
 *   the server's sentence ("Open a trading session to record a return."); a cashier's payload never
 *   carries it, so nothing is rendered at all (spec §6: the refusal is absent from the DOM).
 *
 * If the session posts between the list loading and the click, the hand-off answers the till's own
 * `409 use_return`; the drawer says so — naming Return — and reloads the row and the probe, so the
 * action bar re-renders with Return rather than leaving a Void button that can no longer work
 * (PRD acceptance 12).
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Divider from "@mui/material/Divider";
import Drawer from "@mui/material/Drawer";
import IconButton from "@mui/material/IconButton";
import Stack from "@mui/material/Stack";
import Tab from "@mui/material/Tab";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Tabs from "@mui/material/Tabs";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import { IconX } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { Money } from "../money/Money";
import { formatQuantity } from "../quantity/quantity";
import { ReceiptDocument } from "../screens/ReceiptDocument";
import { useShopSettings } from "../settings/shopSettings";
import { formatShopDateTime } from "../time/time";
import {
  fetchHandoffAction,
  fetchHandoffProbe,
  fetchManagerReceipt,
  fetchReturnDetail,
  fetchSaleDetail,
  type ReturnDetail,
  type SaleDetail,
} from "./api";
import { handoffAction, isNegativeMoney, stateBadge } from "./ledger";

/** What the drawer is open on: a sale number or a `RET-` number, never both (PRD §1). */
export type DrawerTarget = { kind: "SALE" | "RETURN"; number: string };

function Fact({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <Stack direction="row" spacing={2} sx={{ justifyContent: "space-between" }}>
      <Typography variant="body2" color="text.secondary">
        {label}
      </Typography>
      <Typography variant="body2" component="div">
        {value}
      </Typography>
    </Stack>
  );
}

export function DetailDrawer({
  target,
  onClose,
  onRowChanged,
  onOpenSale,
}: {
  target: DrawerTarget | null;
  onClose: () => void;
  /** A hand-off was answered `409`: the list and the probe are stale (PRD acceptance 12). */
  onRowChanged: () => void;
  /** A return links to the sale it reverses (PRD §1). */
  onOpenSale: (number: string) => void;
}) {
  return (
    <Drawer
      anchor="right"
      open={target !== null}
      onClose={onClose}
      slotProps={{ paper: { sx: { width: { xs: "100%", md: 760 }, p: 3 } } }}
    >
      <Box data-testid="detail-drawer">
        {target === null ? null : target.kind === "SALE" ? (
          <SalePanel number={target.number} onClose={onClose} onRowChanged={onRowChanged} />
        ) : (
          <ReturnPanel number={target.number} onClose={onClose} onOpenSale={onOpenSale} />
        )}
      </Box>
    </Drawer>
  );
}

function PanelHeader({
  title,
  number,
  state,
  onClose,
}: {
  title: string;
  number: string;
  state: string;
  onClose: () => void;
}) {
  const badge = stateBadge(state);
  return (
    <Stack direction="row" spacing={1} sx={{ alignItems: "center", justifyContent: "space-between" }}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
        <Typography variant="h6" component="h2">
          {title}
        </Typography>
        <Typography
          variant="h6"
          component="span"
          sx={{ fontFamily: "monospace", fontVariantNumeric: "tabular-nums" }}
          data-testid="detail-number"
        >
          {number}
        </Typography>
        <Chip size="small" label={badge.label} color={badge.color} data-testid="detail-state" />
      </Stack>
      <IconButton onClick={onClose} aria-label="Close the detail">
        <IconX size={18} />
      </IconButton>
    </Stack>
  );
}

function SalePanel({
  number,
  onClose,
  onRowChanged,
}: {
  number: string;
  onClose: () => void;
  onRowChanged: () => void;
}) {
  const [tab, setTab] = useState<"sale" | "receipt">("sale");
  const sale = useResourceQuery("ledgerSale", () => fetchSaleDetail(number), { number });

  return (
    <Stack spacing={2}>
      <PanelHeader
        title="Sale"
        number={number}
        state={sale.data?.state ?? ""}
        onClose={onClose}
      />

      <Tabs value={tab} onChange={(_, value: "sale" | "receipt") => setTab(value)} aria-label="Sale detail">
        <Tab value="sale" label="Detail" />
        <Tab value="receipt" label="Receipt" />
      </Tabs>

      {sale.isPending ? (
        <Typography variant="body2" color="text.secondary" aria-busy="true">
          Loading the sale…
        </Typography>
      ) : sale.error ? (
        <ErrorPanel error={sale.error} onRetry={() => void sale.refetch()} />
      ) : sale.data ? (
        tab === "sale" ? (
          <SaleFacts sale={sale.data} onRowChanged={onRowChanged} />
        ) : (
          <SaleReceipt number={number} />
        )
      ) : null}
    </Stack>
  );
}

/** The sale's own document: header, lines, tenders, reversals, the void marker and the hand-off. */
function SaleFacts({ sale, onRowChanged }: { sale: SaleDetail; onRowChanged: () => void }) {
  const session = sale.session;
  return (
    <Stack spacing={2}>
      {sale.void === null ? null : (
        <Alert severity="warning" data-testid="detail-void">
          Voided {formatShopDateTime(sale.void.at)} by {sale.void.by} — {sale.void.reason}
        </Alert>
      )}

      <Stack spacing={1}>
        <Fact label="When" value={formatShopDateTime(sale.occurred_at)} />
        <Fact
          label="Session"
          value={
            <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
              <span>{session.ref}</span>
              <Chip size="small" label={session.state} data-testid="detail-session-state" />
            </Stack>
          }
        />
        <Fact label="Cashier" value={sale.cashier} />
        <Fact label="Customer" value={sale.customer ?? "Walk-in"} />
      </Stack>

      <Divider />

      <Table size="small" aria-label="Sale lines" sx={{ fontVariantNumeric: "tabular-nums" }}>
        <TableHead>
          <TableRow>
            <TableCell>Item</TableCell>
            <TableCell align="right">Qty</TableCell>
            <TableCell align="right">Unit price</TableCell>
            <TableCell align="right">Discount</TableCell>
            <TableCell align="right">Line total</TableCell>
            <TableCell align="right">Returned</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {sale.lines.map((line) => (
            <TableRow key={line.id} data-testid={`detail-line-${line.sku}`}>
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
                <Money amount={line.discount} />
              </TableCell>
              <TableCell align="right">
                <Money amount={line.line_total} />
              </TableCell>
              <TableCell align="right" data-testid={`detail-returned-${line.sku}`}>
                {line.returned_qty === "0.000" ? "—" : formatQuantity(line.returned_qty)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>

      <Divider />

      <Stack spacing={1} data-testid="detail-tenders">
        <Typography variant="subtitle2" component="h3">
          Tenders
        </Typography>
        {sale.tenders.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            No tender lines.
          </Typography>
        ) : (
          <Table size="small" aria-label="Sale tenders" sx={{ fontVariantNumeric: "tabular-nums" }}>
            <TableHead>
              <TableRow>
                <TableCell>Method</TableCell>
                <TableCell align="right">Amount</TableCell>
                <TableCell>At</TableCell>
                <TableCell>Cashier</TableCell>
                <TableCell align="right">Change due</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {sale.tenders.map((tender) => (
                <TableRow key={tender.id} data-testid={`detail-tender-${tender.id}`}>
                  <TableCell>{tender.method}</TableCell>
                  <TableCell align="right">
                    <Money amount={tender.amount} />
                  </TableCell>
                  <TableCell>{formatShopDateTime(tender.at)}</TableCell>
                  <TableCell>{tender.cashier}</TableCell>
                  <TableCell align="right">
                    {tender.change_due === null ? "—" : <Money amount={tender.change_due} />}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Stack>

      <Divider />

      <Stack spacing={1} data-testid="detail-reversals">
        <Typography variant="subtitle2" component="h3">
          Returns against this sale
        </Typography>
        {sale.reversals.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            Nothing has come back from this sale.
          </Typography>
        ) : (
          sale.reversals.map((reversal) => (
            <Stack
              key={reversal.number}
              direction="row"
              spacing={2}
              sx={{ justifyContent: "space-between" }}
              data-testid={`detail-reversal-${reversal.number}`}
            >
              <Typography variant="body2" sx={{ fontFamily: "monospace" }}>
                {reversal.number}
              </Typography>
              <Typography variant="body2" color="text.secondary">
                {formatShopDateTime(reversal.posted_at)} by {reversal.actor}
              </Typography>
              <Typography variant="body2">
                <Money amount={reversal.amount} />
              </Typography>
            </Stack>
          ))
        )}
      </Stack>

      <HandoffBar sale={sale} onRowChanged={onRowChanged} />
    </Stack>
  );
}

/** The two hand-offs, decided by the server and rendered by the role (PRD §7, spec §5.5, §6). */
function HandoffBar({ sale, onRowChanged }: { sale: SaleDetail; onRowChanged: () => void }) {
  const navigate = useNavigate();
  const session = useSession();
  const role = session.status === "authenticated" ? session.user.role : "";
  const probe = useResourceQuery(
    "handoff",
    () => fetchHandoffProbe(sale.number),
    { number: sale.number, action: "PROBE" },
  );
  const [conflict, setConflict] = useState<{ code: string; message: string } | null>(null);

  const handoff = useMutation({
    mutationFn: (action: "VOID" | "RETURN") => fetchHandoffAction(sale.number, action),
    onSuccess: (result) => {
      if (result.url !== null) {
        navigate(result.url);
      }
    },
    onError: (error) => {
      const presented = presentApiError(error);
      setConflict({ code: presented.code, message: presented.message });
      if (presented.kind === "conflict") {
        // The session posted (or reopened) under the list: re-read the row and the probe so the
        // action bar shows what the sale can do now, which for `use_return` means Return.
        onRowChanged();
        void probe.refetch();
      }
    },
  });

  if (probe.isPending || !probe.data) {
    return probe.error ? <ErrorPanel error={probe.error} onRetry={() => void probe.refetch()} /> : null;
  }

  const action = handoffAction(probe.data, role, sale.session.state);
  const busy = handoff.isPending;

  return (
    <Stack spacing={2} data-testid="detail-action-bar">
      {conflict === null ? null : (
        <Alert
          severity={conflict.code === "use_return" ? "warning" : "error"}
          data-testid="detail-conflict"
          action={
            <Button
              color="inherit"
              size="small"
              onClick={() => {
                setConflict(null);
                onRowChanged();
                void probe.refetch();
              }}
            >
              Refresh
            </Button>
          }
        >
          {conflict.message}
        </Alert>
      )}

      {action.kind === "NONE" ? (
        action.reason === null ? null : (
          <Typography variant="body2" color="text.secondary" data-testid="detail-no-action">
            {action.reason}
          </Typography>
        )
      ) : action.kind === "VOID" ? (
        <Box>
          <Button
            variant="contained"
            color="warning"
            disabled={busy}
            data-testid="detail-void-action"
            onClick={() => {
              setConflict(null);
              handoff.mutate("VOID");
            }}
          >
            Void this sale
          </Button>
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>
            Opens the till in void mode with this sale loaded.
          </Typography>
        </Box>
      ) : (
        <Box>
          <Tooltip title={action.disabled ? (action.reason ?? "") : ""}>
            <span>
              <Button
                variant="contained"
                disabled={busy || action.disabled}
                data-testid="detail-return-action"
                onClick={() => {
                  if (action.disabled) {
                    return;
                  }
                  setConflict(null);
                  handoff.mutate("RETURN");
                }}
              >
                Return this sale
              </Button>
            </span>
          </Tooltip>
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>
            {action.disabled
              ? (action.reason ?? "")
              : "Opens the till in return mode with this sale loaded."}
          </Typography>
        </Box>
      )}

      <ErrorPanel error={handoff.error} />
    </Stack>
  );
}

/** The receipt tab: the till's own component over the sales-manager receipt route (§5.4, §7). */
function SaleReceipt({ number }: { number: string }) {
  const shop = useShopSettings();
  const receipt = useResourceQuery(
    "receipt",
    () => fetchManagerReceipt(number),
    { number, source: "sales-manager" },
  );

  if (receipt.isPending) {
    return (
      <Typography variant="body2" color="text.secondary" aria-busy="true">
        Loading the receipt…
      </Typography>
    );
  }
  if (receipt.error) {
    return <ErrorPanel error={receipt.error} onRetry={() => void receipt.refetch()} />;
  }
  if (!receipt.data) {
    return null;
  }
  return (
    <Box data-testid="detail-receipt">
      <ReceiptDocument
        receipt={receipt.data}
        businessName={shop.data?.business_name ?? null}
      />
    </Box>
  );
}

function ReturnPanel({
  number,
  onClose,
  onOpenSale,
}: {
  number: string;
  onClose: () => void;
  onOpenSale: (number: string) => void;
}) {
  const detail = useResourceQuery("ledgerReturn", () => fetchReturnDetail(number), { number });

  return (
    <Stack spacing={2}>
      <PanelHeader title="Return" number={number} state="RETURN" onClose={onClose} />

      {detail.isPending ? (
        <Typography variant="body2" color="text.secondary" aria-busy="true">
          Loading the return…
        </Typography>
      ) : detail.error ? (
        <ErrorPanel error={detail.error} onRetry={() => void detail.refetch()} />
      ) : detail.data ? (
        <ReturnFacts detail={detail.data} onOpenSale={onOpenSale} />
      ) : null}
    </Stack>
  );
}

function ReturnFacts({
  detail,
  onOpenSale,
}: {
  detail: ReturnDetail;
  onOpenSale: (number: string) => void;
}) {
  return (
    <Stack spacing={2}>
      <Stack spacing={1}>
        <Fact label="Posted" value={formatShopDateTime(detail.posted_at)} />
        <Fact
          label="Session"
          value={
            <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
              <span>{detail.session.ref}</span>
              <Chip size="small" label={detail.session.state} data-testid="detail-session-state" />
            </Stack>
          }
        />
        <Fact
          label="Original sale"
          value={
            <Button
              size="small"
              onClick={() => onOpenSale(detail.original_sale)}
              data-testid="detail-original-sale"
            >
              {detail.original_sale}
            </Button>
          }
        />
        <Fact label="Operator" value={detail.actor} />
        <Fact label="Approver" value={detail.approver ?? "—"} />
        <Fact label="Reason" value={detail.reason} />
      </Stack>

      <Divider />

      <Table size="small" aria-label="Return lines" sx={{ fontVariantNumeric: "tabular-nums" }}>
        <TableHead>
          <TableRow>
            <TableCell>Item</TableCell>
            <TableCell align="right">Qty</TableCell>
            <TableCell align="right">Unit cost</TableCell>
            <TableCell>Restock</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {detail.lines.map((line) => (
            <TableRow key={line.id} data-testid={`detail-return-line-${line.sku}`}>
              <TableCell>
                <Typography variant="body2">{line.name}</Typography>
                <Typography variant="caption" color="text.secondary">
                  {line.sku}
                </Typography>
              </TableCell>
              <TableCell align="right">{formatQuantity(line.qty)}</TableCell>
              <TableCell align="right">
                <Money amount={line.unit_cost} />
              </TableCell>
              <TableCell data-testid={`detail-restock-${line.sku}`}>
                {line.restock ? "Back to stock" : "Not restocked"}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>

      <Divider />

      <Stack spacing={1} data-testid="detail-refunds">
        <Typography variant="subtitle2" component="h3">
          Refunds
        </Typography>
        {detail.refunds.map((refund) => (
          <Stack
            key={refund.id}
            direction="row"
            spacing={2}
            sx={{ justifyContent: "space-between" }}
            data-testid={`detail-refund-${refund.id}`}
          >
            <Typography variant="body2">{refund.method}</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ flexGrow: 1 }}>
              {refund.note ?? ""}
            </Typography>
            <Typography variant="body2" sx={isNegativeMoney(refund.amount) ? { color: "error.main" } : undefined}>
              <Money amount={refund.amount} />
            </Typography>
          </Stack>
        ))}
      </Stack>
    </Stack>
  );
}
