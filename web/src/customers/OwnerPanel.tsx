/**
 * The owner account panel (customers PRD §3.5, §3.6, §6.3).
 *
 * Read by every role: the owner charge balance, the unapplied contribution remainder, the
 * contributions and the settlement history. **Apply settlement** is manager/admin only — a cashier
 * sees the same figures and rows with no write affordance — and the server refuses the caller too
 * (PRD "Users and permissions", §3.5).
 *
 * Every figure is the service's: the panel's `owner_charge_balance` and
 * `unapplied_contribution_total` are printed as they arrive, and each contribution's `remaining`
 * is the server's number. Applying a settlement is `POST /api/contributions/{id}/settle` on the
 * inventory surface (spec §4), which is where the row lock and the ceiling live.
 */

import Button from "@mui/material/Button";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Typography from "@mui/material/Typography";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { invalidateResources, useResourceQuery } from "../api/query";
import { Money } from "../money/Money";
import { formatShopDateTime } from "../time/time";
import { fetchOwnerPanel, type OwnerContribution } from "./api";
import { hasRemainder } from "./customerRules";
import { SettlementDialog } from "./SettlementDialog";

export function OwnerPanel({
  customerId,
  staff,
}: {
  customerId: number;
  /** Manager/admin: the settlement action (PRD §3.5). */
  staff: boolean;
}) {
  const queryClient = useQueryClient();
  const panel = useResourceQuery("customerOwner", () => fetchOwnerPanel(customerId), {
    id: customerId,
  });
  const data = panel.data ?? null;
  const [target, setTarget] = useState<OwnerContribution | null>(null);

  function applied(): void {
    setTarget(null);
    void invalidateResources(
      queryClient,
      "customer",
      "customers",
      "customerOwner",
      "customerActivity",
    );
  }

  return (
    <Stack spacing={2} data-testid="owner-panel">
      <Paper sx={{ p: 2 }}>
        <Typography variant="h6" component="h2" sx={{ mb: 2 }}>
          Owner account
        </Typography>
        {data === null ? (
          panel.isPending ? (
            <Skeleton height={80} />
          ) : (
            <ErrorPanel error={panel.error} onRetry={() => void panel.refetch()} />
          )
        ) : (
          <>
            <Stack direction={{ xs: "column", sm: "row" }} spacing={4} sx={{ mb: 2 }}>
              <Stack spacing={0.5}>
                <Typography variant="caption" color="text.secondary">
                  Owner charge balance
                </Typography>
                <Typography variant="h6" data-testid="owner-charge-balance">
                  <Money amount={data.owner_charge_balance} />
                </Typography>
              </Stack>
              <Stack spacing={0.5}>
                <Typography variant="caption" color="text.secondary">
                  Unapplied contribution remainder
                </Typography>
                <Typography variant="h6" data-testid="owner-unapplied-total">
                  <Money amount={data.unapplied_contribution_total} />
                </Typography>
              </Stack>
            </Stack>

            <Typography variant="subtitle2" sx={{ mb: 1 }}>
              Contributions
            </Typography>
            {data.contributions.length === 0 ? (
              <Typography variant="body2" color="text.secondary" data-testid="owner-contributions-empty">
                No owner contributions have been recorded.
              </Typography>
            ) : (
              <Paper variant="outlined" sx={{ mb: 2 }}>
                <Table size="small" aria-label="Owner contributions">
                  <TableHead>
                    <TableRow>
                      <TableCell>Reference</TableCell>
                      <TableCell>Date</TableCell>
                      <TableCell>Supplier</TableCell>
                      <TableCell>Receiving</TableCell>
                      <TableCell>Operator</TableCell>
                      <TableCell align="right">Amount</TableCell>
                      <TableCell align="right">Unapplied</TableCell>
                      {staff ? <TableCell align="right">Action</TableCell> : null}
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {data.contributions.map((row) => (
                      <TableRow key={row.id} data-testid={`owner-contribution-${row.id}`}>
                        <TableCell>{row.reference}</TableCell>
                        <TableCell>{formatShopDateTime(row.at)}</TableCell>
                        <TableCell>{row.supplier_name}</TableCell>
                        <TableCell>{row.receiving_reference ?? "—"}</TableCell>
                        <TableCell>{row.operator_name}</TableCell>
                        <TableCell align="right">
                          <Money amount={row.amount} />
                        </TableCell>
                        <TableCell align="right" data-testid={`owner-remaining-${row.id}`}>
                          <Money amount={row.remaining} />
                        </TableCell>
                        {staff ? (
                          <TableCell align="right">
                            <Button
                              size="small"
                              disabled={!hasRemainder(row.remaining)}
                              onClick={() => setTarget(row)}
                              data-testid={`owner-apply-${row.id}`}
                            >
                              Apply
                            </Button>
                          </TableCell>
                        ) : null}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </Paper>
            )}

            <Typography variant="subtitle2" sx={{ mb: 1 }}>
              Settlement history
            </Typography>
            {data.settlements.length === 0 ? (
              <Typography variant="body2" color="text.secondary" data-testid="owner-settlements-empty">
                No settlements applied yet.
              </Typography>
            ) : (
              <Paper variant="outlined">
                <Table size="small" aria-label="Owner settlement history">
                  <TableHead>
                    <TableRow>
                      <TableCell>Date</TableCell>
                      <TableCell>Contribution</TableCell>
                      <TableCell>Operator</TableCell>
                      <TableCell align="right">Amount</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {data.settlements.map((row) => (
                      <TableRow key={row.id} data-testid={`owner-settlement-${row.id}`}>
                        <TableCell>{formatShopDateTime(row.at)}</TableCell>
                        <TableCell>{row.contribution_reference}</TableCell>
                        <TableCell>{row.operator_name}</TableCell>
                        <TableCell align="right">
                          <Money amount={row.amount} />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </Paper>
            )}
          </>
        )}
      </Paper>

      {staff && data !== null && target !== null ? (
        <SettlementDialog
          open
          contribution={target}
          ownerBalance={data.owner_charge_balance}
          onClose={() => setTarget(null)}
          onApplied={applied}
        />
      ) : null}
    </Stack>
  );
}
