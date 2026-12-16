/**
 * The Backups tab (app-settings PRD §6; close spec §6; spec §5).
 *
 * The run list is `close`'s data at `/api/backups` (not a settings route). Managers see the list
 * and may trigger a run; **export and download from this tab are admin-only** (PRD §4 note ²).
 * A `RUNNING` row older than ten minutes renders "did not finish" — the dashboard's rule, reused.
 *
 * The export directory is shown with where it came from, and an admin may change it through
 * **Test and save**: the server tests the path before storing it, so a refused save shows the
 * sentence the run would have failed with (PRD §6.3). Managers read it and change nothing.
 *
 * An export is the server's verified copy: the list's filename and size plus the SHA-256 the
 * service re-read before it reported success, so the confirmation names the evidence rather than
 * promising it. A download is the browser's own copy and navigates the anchor, never `fetch`.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Divider from "@mui/material/Divider";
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
  fetchBackupDestination,
  fetchBackupFiles,
  fetchBackups,
  fetchRestoreStatus,
  startRestore,
  triggerBackup,
  updateBackupDestination,
  type BackupDestination,
  type BackupExport,
  type BackupRun,
} from "./api";
import { RestoreDialog, RestorePanel, type RestoreTarget } from "./RestorePanel";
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
  // Trigger, export and download are each their own committed intent; the export directory's
  // edit is the one draft on this tab, so only it counts as dirty (PRD §6.3).
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const backups = useResourceQuery("settingsBackups", () => fetchBackups(page), { page });
  const rows = backups.data ?? null;
  const [exported, setExported] = useState<BackupExport | null>(null);
  const [savedNote, setSavedNote] = useState<string | null>(null);
  const admin = role === "ADMIN";

  const destination = useResourceQuery("settingsBackupDestination", fetchBackupDestination);
  const inForce = destination.data ?? null;
  const [editingDestination, setEditingDestination] = useState(false);
  const [draftPath, setDraftPath] = useState("");
  const [savedDestination, setSavedDestination] = useState<string | null>(null);
  useDirtyReport(
    editingDestination && draftPath.trim() !== (inForce?.path ?? ""),
    onDirtyChange,
  );

  const triggerIntent = useIntentKey("backups.trigger");
  const exportIntent = useIntentKey("backups.export");

  // The restore's two reads (close spec §6). The status polls, so a load started on this device or
  // another one is visible while it runs — and a failure that leaves the shop closed stays visible
  // after the request that caused it has finished (ADR 0033 §5).
  const files = useResourceQuery("settingsBackupFiles", fetchBackupFiles);
  const restoreState = useResourceQuery("settingsRestore", fetchRestoreStatus);
  const restore = restoreState.data ?? null;
  const [target, setTarget] = useState<RestoreTarget | null>(null);
  const [typed, setTyped] = useState("");

  const restoreRun = useMutation({
    mutationFn: (chosen: RestoreTarget) =>
      startRestore(
        chosen.file !== undefined
          ? { file: chosen.file, confirm: typed }
          : { filename: chosen.name, confirm: typed },
      ),
    onSuccess: () => {
      setTarget(null);
      setTyped("");
      void invalidateResources(
        queryClient,
        "settingsRestore",
        "settingsBackupFiles",
        "settingsBackups",
        "dashboard",
      );
    },
    onError: () => {
      // The load may have failed with the shop left closed: re-read the flag so the sticky state
      // and the safety dump's name are on screen, not just in the refusal.
      setTarget(null);
      setTyped("");
      void invalidateResources(queryClient, "settingsRestore", "settingsBackupFiles");
    },
  });

  const openRestore = (chosen: RestoreTarget) => {
    restoreRun.reset();
    setTyped("");
    setTarget(chosen);
  };

  const saveDestination = useMutation({
    mutationFn: () => updateBackupDestination(draftPath.trim()),
    onSuccess: (result) => {
      setEditingDestination(false);
      setSavedDestination(`The export directory is now ${result.path}.`);
      void invalidateResources(queryClient, "settingsBackupDestination");
    },
  });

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
  const destinationPresented = saveDestination.error
    ? presentApiError(saveDestination.error)
    : null;
  const destinationFieldError =
    destinationPresented?.surface === "fields" ? destinationPresented.fields.path : undefined;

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

        <Stack spacing={1} data-testid="settings-backup-destination">
          <Typography variant="subtitle2">Export directory</Typography>
          {inForce === null ? (
            destination.isPending ? (
              <Skeleton height={40} />
            ) : (
              <ErrorPanel
                error={destination.error}
                onRetry={() => void destination.refetch()}
              />
            )
          ) : (
            <Stack spacing={0.5}>
              <Typography
                variant="body2"
                sx={{ fontFamily: "monospace", wordBreak: "break-all" }}
                data-testid="settings-backup-destination-path"
              >
                {inForce.path}
              </Typography>
              <Typography
                variant="body2"
                color="text.secondary"
                data-testid="settings-backup-destination-source"
              >
                {destinationSource(inForce)}
              </Typography>
              {admin ? (
                !editingDestination ? (
                  <Stack direction="row" spacing={1}>
                    <Button
                      size="small"
                      onClick={() => {
                        setDraftPath(inForce.path);
                        setSavedDestination(null);
                        saveDestination.reset();
                        setEditingDestination(true);
                      }}
                      data-testid="settings-backup-destination-edit"
                    >
                      Edit
                    </Button>
                  </Stack>
                ) : (
                  <Stack spacing={1}>
                    <TextField
                      size="small"
                      label="Export directory"
                      value={draftPath}
                      onChange={(event) => {
                        setDraftPath(event.target.value);
                        setSavedDestination(null);
                      }}
                      disabled={saveDestination.isPending}
                      error={destinationFieldError !== undefined}
                      helperText={
                        destinationFieldError ??
                        "An absolute path the app can write to; it is tested before it is saved."
                      }
                      data-testid="settings-backup-destination-input"
                    />
                    <Stack direction="row" spacing={1}>
                      <Button
                        size="small"
                        variant="contained"
                        onClick={() => saveDestination.mutate()}
                        disabled={draftPath.trim() === "" || saveDestination.isPending}
                        data-testid="settings-backup-destination-save"
                      >
                        Test and save
                      </Button>
                      <Button
                        size="small"
                        onClick={() => {
                          saveDestination.reset();
                          setEditingDestination(false);
                        }}
                        disabled={saveDestination.isPending}
                        data-testid="settings-backup-destination-cancel"
                      >
                        Cancel
                      </Button>
                    </Stack>
                    {destinationPresented !== null &&
                    destinationPresented.surface !== "login" ? (
                      <ErrorPanel error={saveDestination.error} />
                    ) : null}
                  </Stack>
                )
              ) : (
                <Typography
                  variant="body2"
                  color="text.secondary"
                  data-testid="settings-backup-destination-read-only"
                >
                  Only an admin changes the export directory.
                </Typography>
              )}
            </Stack>
          )}
          {savedDestination !== null ? (
            <Alert severity="success" role="status" data-testid="settings-backup-destination-saved">
              {savedDestination}
            </Alert>
          ) : null}
          <Typography variant="caption" color="text.secondary">
            A run reads this path when it starts, so a corrected destination takes effect on the
            next backup without a redeploy.
          </Typography>
        </Stack>

        <Divider />

        <RestorePanel
          role={role}
          files={files.data?.files ?? null}
          filesError={files.error}
          filesPending={files.isPending}
          onRetryFiles={() => void files.refetch()}
          status={restore}
          pending={restoreRun.isPending}
          refusal={restoreRun.error}
          onRestore={openRestore}
        />

        <Divider />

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

      <RestoreDialog
        target={target}
        typed={typed}
        pending={restoreRun.isPending}
        onTyped={setTyped}
        onCancel={() => {
          setTarget(null);
          setTyped("");
        }}
        onConfirm={() => {
          if (target !== null) {
            restoreRun.mutate(target);
          }
        }}
      />
    </Paper>
  );
}

/** Where the path in force came from, in the panel's words (PRD §6.3). */
function destinationSource(destination: BackupDestination): string {
  if (destination.source !== "STORED") {
    return "The deployment default (BACKUP_EXPORT_DIR).";
  }
  const who = destination.updated_by === null ? "" : ` by ${destination.updated_by}`;
  const when =
    destination.updated_at === null ? "" : ` on ${formatShopDateTime(destination.updated_at)}`;
  return `Set here${who}${when}.`;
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
