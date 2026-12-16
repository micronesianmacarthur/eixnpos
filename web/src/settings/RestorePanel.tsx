/**
 * The restore's panel inside the Backups tab (app-settings PRD §6.6; close spec §6; ADR 0033).
 *
 * Three pieces of one subject, in the order an operator meets them: **the dumps** the server lists
 * (name, size, when it was written, SHA-256 — the facts that let somebody compare a file with the
 * copy kept off the machine, ADR 0030), **the progress** while a load runs, and **the outcome** —
 * the verified sale count and last sale number, or the failure and the safety dump that is the way
 * back.
 *
 * The controls are an admin's alone: PRD §6.6 makes the restore admin-only, and a manager reads
 * the list and the hashes, which is exactly the evidence the PRD asks the panel to show. The read
 * is the server's and so are the rails (the open session, the typed word, the safety dump, the
 * verification); nothing here decides whether a restore may start.
 *
 * Progress and outcome come from the polled status rather than from this screen's own memory, so a
 * load started on another device closes the shop for this one too, and a failed load's banner
 * stays up until a later restore succeeds (ADR 0033 §5). A `RUNNING` record older than the
 * server's freshness window is a load whose process died, not a load in progress: it reads as
 * "did not finish", and the admin may try another dump from here.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import CircularProgress from "@mui/material/CircularProgress";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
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
import type { Role } from "../auth/session";
import { formatShopDateTime } from "../time/time";
import type { BackupFile, RestoreStatus } from "./api";
import {
  RESTORE_CONFIRMATION,
  formatBytes,
  restoreOutcome,
  restoreRunning,
  restoreStalled,
} from "./settingsRules";

/** What the confirmation is about: a listed dump, or a file just chosen from the disk. */
export type RestoreTarget = {
  name: string;
  size_bytes: number;
  /** Empty for an upload — the browser knows the bytes, not the shop-timed write. */
  modified_at: string;
  file?: File;
};

export function RestorePanel({
  role,
  files,
  filesError,
  filesPending,
  onRetryFiles,
  status,
  pending,
  refusal,
  onRestore,
}: {
  role: Role | undefined;
  files: BackupFile[] | null;
  filesError: unknown;
  filesPending: boolean;
  onRetryFiles: () => void;
  status: RestoreStatus | null;
  pending: boolean;
  refusal: unknown;
  onRestore: (target: RestoreTarget) => void;
}) {
  const admin = role === "ADMIN";
  const running = restoreRunning(status, pending);
  const stalled = restoreStalled(status, Date.now());
  const outcome = restoreOutcome(status);
  const [upload, setUpload] = useState<File | null>(null);

  return (
    <Stack spacing={1.5} data-testid="settings-restore">
      <Typography variant="subtitle2">Restore from a backup</Typography>
      <Typography variant="body2" color="text.secondary">
        Restoring replaces the whole database with the file&apos;s contents. The app takes a safety
        dump first, closes the shop to trading while the load runs, and verifies the sale count and
        the last sale number before it reopens.
      </Typography>

      {running ? (
        <Alert
          severity="warning"
          icon={<CircularProgress size={18} />}
          data-testid="settings-restore-progress"
        >
          Restoring {status?.filename ?? "a backup"} — the shop is in maintenance mode, and no sale
          is accepted until it finishes.
        </Alert>
      ) : null}

      {stalled ? (
        <Alert severity="error" data-testid="settings-restore-stalled">
          The last restore did not finish: it started at{" "}
          {status?.started_at ? formatShopDateTime(status.started_at) : "an unknown time"} and never
          reported a result. The shop is still in maintenance mode — restoring another dump is one
          way back, and the documented command-line restore is the other.
        </Alert>
      ) : null}

      {outcome !== null ? (
        <Alert severity={outcome.tone} role="status" data-testid="settings-restore-outcome">
          {outcome.text}
        </Alert>
      ) : null}

      {status?.maintenance === true && !running && !stalled ? (
        <Alert severity="error" data-testid="settings-restore-maintenance">
          The shop stays in maintenance mode, so it is not trading. The safety dump
          {status.safety_dump === null ? "" : ` ${status.safety_dump}`} is the way back; restoring
          a different dump from this panel is the other.
        </Alert>
      ) : null}

      {refusal !== null ? <ErrorPanel error={refusal} /> : null}

      {files === null ? (
        filesPending ? (
          <Skeleton height={140} />
        ) : (
          <ErrorPanel error={filesError} onRetry={onRetryFiles} />
        )
      ) : files.length === 0 ? (
        <Typography variant="body2" color="text.secondary" data-testid="settings-restore-empty">
          No dumps in the export directory yet.
        </Typography>
      ) : (
        <Table size="small" aria-label="Backup files" data-testid="settings-restore-files">
          <TableHead>
            <TableRow>
              <TableCell>File</TableCell>
              <TableCell align="right">Size</TableCell>
              <TableCell>Written</TableCell>
              <TableCell>SHA-256</TableCell>
              {admin ? <TableCell align="right">Restore</TableCell> : null}
            </TableRow>
          </TableHead>
          <TableBody>
            {files.map((file) => (
              <TableRow key={file.name} data-testid={`settings-restore-file-${file.name}`}>
                <TableCell sx={{ fontFamily: "monospace" }}>{file.name}</TableCell>
                <TableCell align="right">{formatBytes(file.size_bytes)}</TableCell>
                <TableCell>{formatShopDateTime(file.modified_at)}</TableCell>
                <TableCell
                  sx={{ fontFamily: "monospace", fontSize: 12, wordBreak: "break-all" }}
                  data-testid={`settings-restore-hash-${file.name}`}
                >
                  {file.sha256}
                </TableCell>
                {admin ? (
                  <TableCell align="right">
                    <Button
                      size="small"
                      color="error"
                      disabled={running}
                      onClick={() =>
                        onRestore({
                          name: file.name,
                          size_bytes: file.size_bytes,
                          modified_at: file.modified_at,
                        })
                      }
                      data-testid={`settings-restore-run-${file.name}`}
                    >
                      Restore
                    </Button>
                  </TableCell>
                ) : null}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      {admin ? (
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <Button variant="outlined" size="small" component="label" disabled={running}>
            Choose a file
            <input
              type="file"
              hidden
              accept=".sql,application/sql,text/plain"
              data-testid="settings-restore-upload"
              onChange={(event) => {
                const chosen = event.target.files?.[0] ?? null;
                event.target.value = "";
                setUpload(chosen);
              }}
            />
          </Button>
          {upload !== null ? (
            <Button
              size="small"
              color="error"
              disabled={running}
              onClick={() =>
                onRestore({
                  name: upload.name,
                  size_bytes: upload.size,
                  modified_at: "",
                  file: upload,
                })
              }
              data-testid="settings-restore-upload-run"
            >
              Restore {upload.name}
            </Button>
          ) : null}
        </Stack>
      ) : (
        <Typography variant="body2" color="text.secondary" data-testid="settings-restore-read-only">
          Only an admin restores the database. A manager reads the files and their hashes.
        </Typography>
      )}
    </Stack>
  );
}

/**
 * The confirmation (PRD §6.6: "names the file, its size and that every record after it will be
 * lost", and requires typing `RESTORE`). The button stays disabled until the word is exact, so a
 * mistyped confirmation cannot reach the server at all.
 */
export function RestoreDialog({
  target,
  typed,
  pending,
  onTyped,
  onCancel,
  onConfirm,
}: {
  target: RestoreTarget | null;
  typed: string;
  pending: boolean;
  onTyped: (value: string) => void;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const confirmed = typed.trim() === RESTORE_CONFIRMATION;
  return (
    <Dialog open={target !== null} onClose={onCancel} data-testid="settings-restore-dialog">
      <DialogTitle>Restore {target?.name}?</DialogTitle>
      <DialogContent>
        <DialogContentText data-testid="settings-restore-dialog-summary">
          This file is {formatBytes(target?.size_bytes ?? 0)}
          {target?.modified_at ? `, written ${formatShopDateTime(target.modified_at)}` : ""}.
          Restoring it replaces the whole database, so every record made after it will be lost. A
          safety dump is taken first, and the shop goes into maintenance mode while the load runs.
        </DialogContentText>
        <TextField
          autoFocus
          fullWidth
          size="small"
          sx={{ mt: 2 }}
          label={`Type ${RESTORE_CONFIRMATION} to confirm`}
          value={typed}
          onChange={(event) => onTyped(event.target.value)}
          disabled={pending}
          data-testid="settings-restore-confirm-input"
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={onCancel} disabled={pending} data-testid="settings-restore-cancel">
          Cancel
        </Button>
        <Button
          variant="contained"
          color="error"
          onClick={onConfirm}
          disabled={!confirmed || pending}
          data-testid="settings-restore-confirm"
        >
          Restore the database
        </Button>
      </DialogActions>
    </Dialog>
  );
}
