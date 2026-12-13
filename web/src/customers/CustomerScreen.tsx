/**
 * `/customers/:id` — the customer detail (customers PRD §6; spec §4).
 *
 * One header plus the PRD's tabs: the credit profile, the account-activity ledger, the payments
 * and their receipts, the owner panel (only while the flag is set), the audit trail (manager/admin
 * only) and the purchase history (served by the sales manager's surface, not a customers route).
 * The tab lives in the URL (`?tab=`), so a panel is linkable and the back button works; an
 * unavailable tab falls back to the credit card rather than drawing an affordance the role or the
 * record does not have.
 *
 * The header's actions are manager/admin only — Edit, Archive/Restore and Set/Clear owner — and a
 * cashier's detail has none of them. Record payments stays available to both roles through the
 * payments tab (PRD §4.1), which is the one write a cashier may make here.
 */

import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Tab from "@mui/material/Tab";
import Tabs from "@mui/material/Tabs";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { formatShopDateTime } from "../time/time";
import {
  archiveCustomer,
  fetchCustomer,
  fetchDefaults,
  restoreCustomer,
  setOwnerFlag,
} from "./api";
import { ActivityPanel } from "./ActivityPanel";
import { AuditPanel } from "./AuditPanel";
import { CreditPanel } from "./CreditPanel";
import { canWrite, onAccountEligible } from "./customerRules";
import { CustomerFormDialog } from "./CustomerFormDialog";
import { CustomerReasonDialog } from "./CustomerReasonDialog";
import { OwnerFlagDialog } from "./OwnerFlagDialog";
import { OwnerPanel } from "./OwnerPanel";
import { PaymentsPanel } from "./PaymentsPanel";
import { PurchasesPanel } from "./PurchasesPanel";

type TabKey = "credit" | "activity" | "payments" | "owner" | "audit" | "purchases";

export function CustomerScreen() {
  const { id } = useParams();
  const customerId = Number.parseInt(id ?? "", 10);
  const validId = Number.isFinite(customerId) && customerId > 0;
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const queryClient = useQueryClient();
  const session = useSession();
  const staff = canWrite(session.status === "authenticated" ? session.user.role : undefined);

  const customer = useResourceQuery(
    "customer",
    () => fetchCustomer(customerId),
    { id: customerId },
    { enabled: validId },
  );
  const row = customer.data ?? null;

  const defaults = useResourceQuery("settingsDefaults", () => fetchDefaults(), undefined, {
    enabled: staff && params.get("edit") === "1",
  });

  const editing = staff && row !== null && params.get("edit") === "1";
  const [statusAction, setStatusAction] = useState<"archive" | "restore" | null>(null);
  const [ownerAction, setOwnerAction] = useState<"set" | "clear" | null>(null);
  const statusReason = useRef<string | null>(null);
  const ownerReason = useRef<string | null>(null);

  const change = useMutation({
    mutationFn: (chosen: { id: number; action: "archive" | "restore" }) =>
      chosen.action === "archive"
        ? archiveCustomer(chosen.id, statusReason.current ?? "")
        : restoreCustomer(chosen.id, statusReason.current ?? ""),
    onSuccess: () => {
      statusReason.current = null;
      setStatusAction(null);
      invalidateCustomer(queryClient);
    },
  });
  const changeError = change.error ? presentApiError(change.error) : null;

  const flag = useMutation({
    mutationFn: (chosen: { id: number; owner: boolean }) =>
      setOwnerFlag(chosen.id, chosen.owner, ownerReason.current ?? ""),
    onSuccess: () => {
      ownerReason.current = null;
      setOwnerAction(null);
      invalidateCustomer(queryClient);
    },
  });
  const flagError = flag.error ? presentApiError(flag.error) : null;

  if (!validId) {
    return <MissingCustomer />;
  }
  if (customer.isPending) {
    return (
      <Paper sx={{ p: 2 }} data-testid="customer-loading">
        <Skeleton height={40} />
        <Skeleton height={120} />
      </Paper>
    );
  }
  if (customer.isError || row === null) {
    return (
      <ErrorPanel
        error={customer.error}
        emptyState={<MissingCustomer />}
        onRetry={() => void customer.refetch()}
      />
    );
  }

  const availableTabs: { key: TabKey; label: string }[] = [
    { key: "credit", label: "Credit" },
    ...(row.credit_enabled ? [{ key: "activity" as const, label: "Activity" }] : []),
    { key: "payments", label: "Payments" },
    ...(row.is_owner ? [{ key: "owner" as const, label: "Owner account" }] : []),
    ...(staff ? [{ key: "audit" as const, label: "Audit" }] : []),
    { key: "purchases", label: "Purchases" },
  ];
  const requested = (params.get("tab") ?? "credit") as TabKey;
  const active = availableTabs.some((tab) => tab.key === requested) ? requested : "credit";

  const duplicateWarning = (
    location.state as { duplicateWarning?: string } | null
  )?.duplicateWarning;

  function setTab(key: string): void {
    const next = new URLSearchParams(params);
    if (key === "credit") {
      next.delete("tab");
    } else {
      next.set("tab", key);
    }
    setParams(next);
  }

  function openEdit(): void {
    const next = new URLSearchParams(params);
    next.set("edit", "1");
    setParams(next);
  }

  function closeEdit(): void {
    const next = new URLSearchParams(params);
    next.delete("edit");
    setParams(next);
  }

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", md: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between" }}
      >
        <Stack spacing={1}>
          <Button component={Link} to="/customers" size="small">
            ← Customers
          </Button>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
            <Typography variant="h4" component="h1">
              {row.name}
            </Typography>
            {row.is_owner ? <Chip size="small" label="OWNER" color="primary" /> : null}
            <Chip
              size="small"
              label={row.is_active ? "Active" : "Archived"}
              color={row.is_active ? "success" : "default"}
              data-testid="customer-status"
            />
            <Chip
              size="small"
              label={
                onAccountEligible(row) ? "On Account available" : "On Account unavailable"
              }
              color={onAccountEligible(row) ? "info" : "default"}
            />
          </Stack>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
            {row.email === null ? null : (
              <Typography variant="body2">
                <strong>Email:</strong> {row.email}
              </Typography>
            )}
            {row.phone === null ? null : (
              <Typography variant="body2">
                <strong>Phone:</strong> {row.phone}
              </Typography>
            )}
            <Typography variant="body2" color="text.secondary">
              Created {formatShopDateTime(row.created_at)} · Updated{" "}
              {formatShopDateTime(row.updated_at)}
            </Typography>
          </Stack>
        </Stack>
        {staff ? (
          <Stack direction="row" spacing={1} sx={{ alignItems: "flex-start", flexWrap: "wrap", rowGap: 1 }}>
            <Button variant="contained" onClick={openEdit} data-testid="edit-customer">
              Edit
            </Button>
            {row.is_active ? (
              <Button
                color="error"
                onClick={() => {
                  change.reset();
                  setStatusAction("archive");
                }}
                data-testid="archive-customer"
              >
                Archive
              </Button>
            ) : (
              <Button
                onClick={() => {
                  change.reset();
                  setStatusAction("restore");
                }}
                data-testid="restore-customer"
              >
                Restore
              </Button>
            )}
            {row.is_active ? (
              <Button
                onClick={() => {
                  flag.reset();
                  setOwnerAction(row.is_owner ? "clear" : "set");
                }}
                data-testid={row.is_owner ? "clear-owner" : "set-owner"}
              >
                {row.is_owner ? "Clear owner flag" : "Set owner flag"}
              </Button>
            ) : null}
          </Stack>
        ) : null}
      </Stack>

      {duplicateWarning === undefined ? null : (
        <Card variant="outlined" data-testid="duplicate-warning">
          <CardContent>
            <Typography variant="body2">
              {duplicateWarning} Another customer may share this name; the record was saved.
            </Typography>
          </CardContent>
        </Card>
      )}

      <Tabs
        value={active}
        onChange={(_event, key: string) => setTab(key)}
        variant="scrollable"
        aria-label="Customer sections"
      >
        {availableTabs.map((tab) => (
          <Tab key={tab.key} value={tab.key} label={tab.label} data-testid={`tab-${tab.key}`} />
        ))}
      </Tabs>

      {active === "credit" ? <CreditPanel customer={row} /> : null}
      {active === "activity" ? <ActivityPanel customerId={row.id} /> : null}
      {active === "payments" ? <PaymentsPanel customer={row} staff={staff} /> : null}
      {active === "owner" ? <OwnerPanel customerId={row.id} staff={staff} /> : null}
      {active === "audit" ? <AuditPanel customerId={row.id} /> : null}
      {active === "purchases" ? <PurchasesPanel customerId={row.id} /> : null}

      <CustomerFormDialog
        open={editing}
        detail={row}
        defaultCreditLimit={defaults.data?.default_credit_limit ?? null}
        onClose={closeEdit}
        onSaved={() => {
          closeEdit();
          invalidateCustomer(queryClient);
        }}
        onRefresh={() => void customer.refetch()}
      />

      {statusAction !== null ? (
        <CustomerReasonDialog
          open
          action={statusAction}
          name={row.name}
          pending={change.isPending}
          error={changeError}
          onConfirm={(text) => {
            statusReason.current = text;
            change.mutate({ id: row.id, action: statusAction });
          }}
          onClose={() => {
            change.reset();
            setStatusAction(null);
          }}
        />
      ) : null}

      {ownerAction !== null ? (
        <OwnerFlagDialog
          open
          action={ownerAction}
          name={row.name}
          pending={flag.isPending}
          error={flagError}
          onConfirm={(text) => {
            ownerReason.current = text;
            flag.mutate({ id: row.id, owner: ownerAction === "set" });
          }}
          onClose={() => {
            flag.reset();
            setOwnerAction(null);
          }}
        />
      ) : null}
    </Stack>
  );
}

/**
 * Everything a customer write moves: the record, the list, the panel and both ledgers.
 */
function invalidateCustomer(queryClient: ReturnType<typeof useQueryClient>): void {
  void invalidateResources(
    queryClient,
    "customer",
    "customers",
    "customerOwner",
    "customerActivity",
    "customerPayments",
    "customerAudit",
  );
}

function MissingCustomer() {
  return (
    <Paper sx={{ p: 3 }} data-testid="customer-missing">
      <Typography variant="h6">Customer not found</Typography>
      <Typography variant="body2" color="text.secondary">
        The address names a customer that does not exist.{" "}
        <Link to="/customers">Back to customers</Link>
      </Typography>
    </Paper>
  );
}
