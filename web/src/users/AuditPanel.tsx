/**
 * One account's audit trail (users PRD §5.4, §7; spec §4).
 *
 * Newest first, read-only, filterable by category and an inclusive date range and paginated by
 * the server. The gate is the API's: an admin reads any account's trail, a manager reads cashier
 * and manager accounts only — so this card asks only where it is allowed to and renders the
 * reason instead of a refused request when it is not (`canReadAudit`).
 *
 * Archived actors and targets stay resolvable: they render as "Display name (archived)" rather
 * than disappearing (PRD §5.4).
 */

import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import MenuItem from "@mui/material/MenuItem";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { pagePosition } from "../api/page";
import { useResourceQuery } from "../api/query";
import { formatShopDateTime } from "../time/time";
import { fetchUserAudit } from "./api";
import { ACTION_LABEL, categoryLabel, displayNameFor } from "./userRules";

const PAGE_SIZE = 10;

export function AuditPanel({ userId }: { userId: number }) {
  const [category, setCategory] = useState<"" | "MASTER" | "AUTH">("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [page, setPage] = useState(1);

  const request = {
    category,
    date_from: from,
    date_to: to,
    page,
    page_size: PAGE_SIZE,
  };
  const audit = useResourceQuery("userAudit", () => fetchUserAudit(userId, request), request);
  const rows = audit.data ?? null;
  const position = pagePosition(page, rows?.page_size ?? PAGE_SIZE, rows?.count ?? 0);

  return (
    <Paper sx={{ p: 2 }} data-testid="user-audit">
      <Stack spacing={2}>
        <Stack spacing={0.5}>
          <Typography variant="h6" component="h2">
            Audit trail
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Every account change and sign-in event, newest first. Append-only and never editable.
          </Typography>
        </Stack>

        <Stack direction={{ xs: "column", md: "row" }} spacing={2}>
          <TextField
            select
            size="small"
            label="Category"
            value={category}
            onChange={(event) => {
              setCategory(event.target.value as "" | "MASTER" | "AUTH");
              setPage(1);
            }}
            sx={{ minWidth: 170 }}
            data-testid="user-audit-category"
          >
            <MenuItem value="">All events</MenuItem>
            <MenuItem value="MASTER">Master change</MenuItem>
            <MenuItem value="AUTH">Auth event</MenuItem>
          </TextField>
          <TextField
            size="small"
            type="date"
            label="From"
            value={from}
            onChange={(event) => {
              setFrom(event.target.value);
              setPage(1);
            }}
            slotProps={{ inputLabel: { shrink: true } }}
            data-testid="user-audit-from"
          />
          <TextField
            size="small"
            type="date"
            label="To"
            value={to}
            onChange={(event) => {
              setTo(event.target.value);
              setPage(1);
            }}
            slotProps={{ inputLabel: { shrink: true } }}
            data-testid="user-audit-to"
          />
        </Stack>

        {rows === null ? (
          audit.isPending ? (
            <Skeleton height={120} />
          ) : (
            <ErrorPanel error={audit.error} onRetry={() => void audit.refetch()} />
          )
        ) : rows.results.length === 0 ? (
          <Typography variant="body2" color="text.secondary" data-testid="user-audit-empty">
            No events match these filters.
          </Typography>
        ) : (
          <>
            <Table size="small" aria-label="Audit trail">
              <TableHead>
                <TableRow>
                  <TableCell>When</TableCell>
                  <TableCell>Actor</TableCell>
                  <TableCell>Category</TableCell>
                  <TableCell>Action</TableCell>
                  <TableCell>Field</TableCell>
                  <TableCell>Change</TableCell>
                  <TableCell>Reason</TableCell>
                  <TableCell>Client IP</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {rows.results.map((entry) => (
                  <TableRow key={entry.id} hover data-testid={`user-audit-row-${entry.id}`}>
                    <TableCell>{formatShopDateTime(entry.at)}</TableCell>
                    <TableCell>{displayNameFor(entry.actor)}</TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        variant="outlined"
                        label={categoryLabel(entry.category)}
                      />
                    </TableCell>
                    <TableCell>{ACTION_LABEL[entry.action] ?? entry.action}</TableCell>
                    <TableCell>{entry.field ?? "—"}</TableCell>
                    <TableCell>
                      {entry.field === null
                        ? "—"
                        : `${entry.old_value ?? "—"} → ${entry.new_value ?? "—"}`}
                    </TableCell>
                    <TableCell>{entry.reason ?? "—"}</TableCell>
                    <TableCell>{entry.client_ip ?? "—"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <Stack
              direction="row"
              spacing={1}
              sx={{ justifyContent: "space-between", alignItems: "center" }}
            >
              <Typography variant="body2" color="text.secondary" data-testid="user-audit-position">
                {position.rows} · {position.pages}
              </Typography>
              <Stack direction="row" spacing={1}>
                <Button
                  size="small"
                  disabled={page <= 1}
                  onClick={() => setPage(page - 1)}
                  data-testid="user-audit-prev"
                >
                  Previous
                </Button>
                <Button
                  size="small"
                  disabled={rows.pages === 0 || page >= rows.pages}
                  onClick={() => setPage(page + 1)}
                  data-testid="user-audit-next"
                >
                  Next
                </Button>
              </Stack>
            </Stack>
          </>
        )}
      </Stack>
    </Paper>
  );
}
