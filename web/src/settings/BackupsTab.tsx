/**
 * The Backups tab (app-settings PRD §6; close spec §6; spec §5).
 *
 * The run list is `close`'s data at `/api/backups` (not a settings route). Managers see the list
 * and may trigger a run; **export and download from this tab are admin-only** (PRD §4 note ²).
 * A `RUNNING` row older than ten minutes renders "did not finish" — the dashboard's rule, reused.
 *
 * An export is the server's verified copy: the list's filename and size plus the SHA-256 the
 * service re-read before it reported success, so the confirmation names the evidence rather than
 * promising it. A download is the browser's own copy and navigates the anchor, never `fetch`.
 */

import Alert from "@mui/material/Alert";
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
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { pagePosition } from "../api/page";
import { presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources, useResourceQuery } from "../api/query";
import type { Role } from "../auth/session";
import { formatShopDateTime } from "../time/time";
import {
  backupDownloadUrl,
  exportBackup,
  fetchBackups,
  triggerBackup,
  type BackupExport,
  type BackupRun,
} from "./api";
import { backupRunning, didNotFinish, formatBytes } from "./settingsRules";
import { useDirtyReport } from "./useTabEdits";

const PAGE_SIZE = 50;

export function BackupsTab({
  role,
  onDirtyChange,
}: {
  role: Role | undefined;
  onDirtyChange: (dirty: boolean) => void;
}) {
  // Trigger, export and download are each their own committed intent; nothing is staged here.
  useDirtyReport(false, onDirtyChange);

  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const backups = useResourceQuery("settingsBackups", () => fetchBackups(page), { page });
  const rows = backups.data ?? null;
  const [exported, setExported] = useState<BackupExport | null>(null);
  const [savedNote, setSavedNote] = useState<string | null>(null);
  const admin = role === "ADMIN";

  const triggerIntent = useIntentKey("backups.trigger");
  const exportIntent = useIntentKey("backups.export");

  const trigger = useMutation({
    mutationFn: () => triggerBackup(triggerIntent.key()),
    onSuccess: (run) => {
      triggerIntent.end();
      setSavedNote(`Backup ${run.filename} started.`);
      void invalidateResources(queryClient, "settingsBackups", "dashboard");
    },
  });

  const exportRun = useMutation({
    mutationFn: (runId: number) => exportBackup(runId, exportIntent.key()),
    onSuccess: (result) => {
      exportIntent.end();
      setExported(result);
      setSavedNote(null);
    },
  });

  const presented = trigger.error
    ? presentApiError(trigger.error)
    : exportRun.error
      ? presentApiError(exportRun.error)
      : null;

  if (rows === null) {
    return backups.isPending ? (
      <Paper sx={{ p: 2 }}>
        <Skeleton height={220} />
      </Paper>
    ) : (
      <ErrorPanel error={backups.error} onRetry={() => void backups.refetch()} />
    );
  }

  const position = pagePosition(page, rows.page_size || PAGE_SIZE, rows.count);
  const running = backupRunning(rows.results);
  const now = Date.now();

  return (
    <Paper sx={{ p: 2 }} data-testid="settings-tab-backups">
      <Stack spacing={2}>
        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={1}
          sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
        >
          <Stack spacing={0.5}>
            <Typography variant="h6" component="h2">
              Backups
            </Typography>
            <Typography variant="body2" color="text.secondary">
              The last {PAGE_SIZE} dumps, newest first. One run at a time; a copy is only reported
              as exported after the server re-reads and hashes it.
            </Typography>
          </Stack>
          <Stack direction="row" spacing={1}>
            <Button size="small" onClick={() => void backups.refetch()} data-testid="settings-backups-refresh">
              Refresh
            </Button>
            <Button
              variant="contained"
              size="small"
              onClick={() => {
                setSavedNote(null);
                trigger.mutate();
              }}
              disabled={running || trigger.isPending}
              data-testid="settings-backups-trigger"
            >
              Back up now
            </Button>
          </Stack>
        </Stack>

        {presented !== null && presented.surface !== "login" ? (
          <ErrorPanel error={trigger.error ?? exportRun.error} />
        ) : null}
        {savedNote !== null ? (
          <Alert severity="success" role="status">
            {savedNote}
          </Alert>
        ) : null}
        {exported !== null ? (
          <Alert severity="success" role="status" data-testid="settings-backups-exported">
            Exported {exported.filename} ({formatBytes(exported.size_bytes)}), verified by
            re-reading it — SHA-256 {exported.sha256}.
          </Alert>
        ) : null}
        {!admin ? (
          <Alert severity="info" data-testid="settings-backups-manager-note">
            A manager may trigger a run and read this list; exporting and downloading a copy from
            this tab is an admin action.
          </Alert>
        ) : null}

        <Table size="small" aria-label="Backup runs">
          <TableHead>
            <TableRow>
              <TableCell>Started</TableCell>
              <TableCell>Finished</TableCell>
              <TableCell>Status</TableCell>
              <TableCell align="right">Size</TableCell>
              <TableCell>Filename</TableCell>
              <TableCell>Triggered by</TableCell>
              <TableCell>Surface</TableCell>
              <TableCell>Error</TableCell>
              {admin ? <TableCell align="right">Copy</TableCell> : null}
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.results.map((run) => (
              <TableRow key={run.id} data-testid={`settings-backup-row-${run.id}`}>
                <TableCell>{formatShopDateTime(run.started_at)}</TableCell>
                <TableCell>
                  {run.finished_at === null ? "—" : formatShopDateTime(run.finished_at)}
                </TableCell>
                <TableCell data-testid={`settings-backup-status-${run.id}`}>
                  {didNotFinish(run, now) ? "Did not finish" : statusLabel(run.status)}
                </TableCell>
                <TableCell align="right">{formatBytes(run.size_bytes)}</TableCell>
                <TableCell sx={{ fontFamily: "monospace" }}>{run.filename}</TableCell>
                <TableCell>{run.triggered_by ?? "—"}</TableCell>
                <TableCell>{run.trigger_source}</TableCell>
                <TableCell>{run.error ?? "—"}</TableCell>
                {admin ? (
                  <TableCell align="right">
                    {run.status === "SUCCEEDED" ? (
                      <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end" }}>
                        <Button
                          size="small"
                          onClick={() => exportRun.mutate(run.id)}
                          disabled={exportRun.isPending}
                          data-testid={`settings-backup-export-${run.id}`}
                        >
                          Export
                        </Button>
                        <Button
                          size="small"
                          component="a"
                          href={backupDownloadUrl(run.id)}
                          download={run.filename}
                          data-testid={`settings-backup-download-${run.id}`}
                        >
                          Download
                        </Button>
                      </Stack>
                    ) : (
                      "—"
                    )}
                  </TableCell>
                ) : null}
              </TableRow>
            ))}
          </TableBody>
        </Table>

        {rows.results.length === 0 ? (
          <Typography variant="body2" color="text.secondary" data-testid="settings-backups-empty">
            No backup runs yet.
          </Typography>
        ) : null}

        <Stack direction="row" spacing={1} sx={{ justifyContent: "space-between", alignItems: "center" }}>
          <Typography variant="body2" color="text.secondary" data-testid="settings-backups-position">
            {position.rows} · {position.pages}
          </Typography>
          <Stack direction="row" spacing={1}>
            <Button
              size="small"
              disabled={page <= 1}
              onClick={() => setPage(page - 1)}
              data-testid="settings-backups-prev"
            >
              Previous
            </Button>
            <Button
              size="small"
              disabled={rows.pages === 0 || page >= rows.pages}
              onClick={() => setPage(page + 1)}
              data-testid="settings-backups-next"
            >
              Next
            </Button>
          </Stack>
        </Stack>
      </Stack>
    </Paper>
  );
}

function statusLabel(status: BackupRun["status"]): string {
  if (status === "RUNNING") {
    return "Running";
  }
  if (status === "SUCCEEDED") {
    return "Succeeded";
  }
  if (status === "FAILED") {
    return "Failed";
  }
  return status;
}
