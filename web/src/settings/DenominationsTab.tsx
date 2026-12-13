/**
 * The Denominations tab (app-settings PRD §7; spec §5).
 *
 * The coins and notes the close screens count, in sheet order: the close register is generated
 * from this data, never from hardcoded currency (PRD §7, criterion 15). The set is `close`'s
 * table, read here through `GET /api/settings/denominations`; retired rows stay listed so a
 * historical close record keeps resolving.
 *
 * Admin-only: the tab is not in a manager's list at all (`tabsFor`), and the route refuses one.
 */

import Chip from "@mui/material/Chip";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Typography from "@mui/material/Typography";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import type { Role } from "../auth/session";
import { Money } from "../money/Money";
import { fetchDenominations } from "./api";
import { useDirtyReport } from "./useTabEdits";

export function DenominationsTab({
  role,
  onDirtyChange,
}: {
  role: Role | undefined;
  onDirtyChange: (dirty: boolean) => void;
}) {
  // Read-only on this screen, so there is never a draft to leave behind.
  useDirtyReport(false, onDirtyChange);

  const denominations = useResourceQuery("settingsDenominations", fetchDenominations);

  if (denominations.data === undefined) {
    return denominations.isPending ? (
      <Paper sx={{ p: 2 }}>
        <Skeleton height={260} />
      </Paper>
    ) : (
      <ErrorPanel error={denominations.error} onRetry={() => void denominations.refetch()} />
    );
  }

  return (
    <Paper sx={{ p: 2 }} data-testid="settings-tab-denominations">
      <Stack spacing={2}>
        <Stack spacing={0.5}>
          <Typography variant="h6" component="h2">
            Denomination set
          </Typography>
          <Typography variant="body2" color="text.secondary">
            The coins and notes the close screen counts. A retired row stays here so a historical
            close record keeps resolving.
          </Typography>
        </Stack>

        <Table size="small" aria-label="Denominations" data-testid="settings-denominations">
          <TableHead>
            <TableRow>
              <TableCell>Label</TableCell>
              <TableCell align="right">Value</TableCell>
              <TableCell>Kind</TableCell>
              <TableCell align="right">Order</TableCell>
              <TableCell>Status</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {denominations.data.map((row) => (
              <TableRow key={row.id} data-testid={`settings-denomination-row-${row.id}`}>
                <TableCell>{row.label}</TableCell>
                <TableCell align="right">
                  <Money amount={row.value} />
                </TableCell>
                <TableCell>{row.kind === "COIN" ? "Coin" : "Bill"}</TableCell>
                <TableCell align="right">{row.display_order}</TableCell>
                <TableCell>
                  <Chip
                    size="small"
                    variant={row.is_active ? "filled" : "outlined"}
                    label={row.is_active ? "Active" : "Retired"}
                  />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>

        {role !== "ADMIN" ? (
          <Typography variant="body2" color="text.secondary">
            Only an admin manages the denomination set.
          </Typography>
        ) : null}
      </Stack>
    </Paper>
  );
}
