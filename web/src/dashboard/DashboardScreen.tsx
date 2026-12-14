/**
 * `/dashboard` — the landing view, from one payload (dashboard PRD §1-§9, spec §1-§6).
 *
 * The screen is read-only apart from two hand-offs. Every card is rendered from the one
 * `GET /api/dashboard` read, so the five figures cannot disagree with each other or arrive
 * raggedly (decision D1); the client switches which top-5 list it shows and never computes a
 * period, a total or a backup state of its own.
 *
 * The two actions are exactly the spec's:
 *
 * - **Close** is a link to `/close`, shown only while a session is open; this screen posts
 *   nothing to any sales route (PRD §7, ADR 0007).
 * - **Back up now** posts `/api/backups` and re-reads the payload; **Export a copy** posts the
 *   newest run's `/export`. A cashier's request is refused `403 approval_required` and that code —
 *   not a generic error — opens the approval modal (spec §6).
 *
 * Freshness is per frontend.md §6: the dashboard resource refetches on window focus and while the
 * tab is visible (the policy's 60 s interval), a manual Refresh is always present, and a failed
 * refresh leaves the last good figures on screen, marked stale (PRD §8).
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import CircularProgress from "@mui/material/CircularProgress";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Tab from "@mui/material/Tab";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Tabs from "@mui/material/Tabs";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";

import { ApiError } from "../api/client";
import { ErrorPanel } from "../api/ErrorPanel";
import { invalidateResources, useResourceQuery } from "../api/query";
import { Money } from "../money/Money";
import { formatShopDateTime, formatShopTime } from "../time/time";
import { ApprovalDialog } from "./ApprovalDialog";
import {
  TOP_PERIODS,
  exportBackup,
  fetchDashboard,
  startBackup,
  type ApprovalPayload,
  type BackupState,
  type Dashboard,
  type LastSession,
  type TopPeriod,
} from "./api";
import {
  PERIOD_LABELS,
  backupLine,
  canExport,
  canStartBackup,
  emptyPeriodText,
  quantityText,
  sessionAge,
} from "./dashboard";
import { RevenueChart } from "./RevenueChart";

/** The one refusal that means "ask a supervisor", not "something went wrong" (spec §6). */
function isApprovalRequired(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && error.code === "approval_required";
}

export function DashboardScreen() {
  const queryClient = useQueryClient();
  const dashboard = useResourceQuery("dashboard", fetchDashboard);
  const data = dashboard.data ?? null;

  const [period, setPeriod] = useState<TopPeriod>("today");

  // ------ the two actions
  const [approvalOpen, setApprovalOpen] = useState(false);
  const [exportRun, setExportRun] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const backingUp = useMutation({
    mutationFn: () => startBackup(),
    onSuccess: async () => {
      // The card is the payload's newest run: re-read it rather than stitching a local guess.
      setNotice(null);
      await invalidateResources(queryClient, "dashboard");
    },
  });

  const exporting = useMutation({
    mutationFn: ({ run, approval }: { run: number; approval: ApprovalPayload | null }) =>
      exportBackup(run, approval),
    onSuccess: (result) => {
      setApprovalOpen(false);
      setNotice(
        `Copy verified: ${result.filename} (${result.size_bytes} bytes) in the export directory, SHA-256 ${result.sha256}.`,
      );
    },
    onError: (error) => {
      // A cashier's copy is not an error: the server's refusal is the question the modal answers.
      if (isApprovalRequired(error)) {
        setApprovalOpen(true);
      }
    },
  });

  function exportCopy(backup: BackupState): void {
    setNotice(null);
    setExportRun(backup.id);
    exporting.mutate({ run: backup.id, approval: null });
  }

  function approve(approval: ApprovalPayload): void {
    if (exportRun !== null) {
      exporting.mutate({ run: exportRun, approval });
    }
  }

  const exportFailure =
    exporting.error !== null && exporting.error !== undefined && !isApprovalRequired(exporting.error)
      ? exporting.error
      : null;

  return (
    <Stack spacing={3}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
      >
        <Box>
          <Typography variant="h4" component="h1">
            Dashboard
          </Typography>
          <Typography variant="body2" color="text.secondary" data-testid="as-of">
            {data === null
              ? "Figures as of …"
              : `Figures as of ${formatShopDateTime(data.as_of)}`}
          </Typography>
        </Box>
        <Button onClick={() => void dashboard.refetch()} disabled={dashboard.isFetching}>
          Refresh
        </Button>
      </Stack>

      {data !== null && dashboard.isError ? (
        <Alert
          severity="warning"
          data-testid="stale-figures"
          action={
            <Button color="inherit" size="small" onClick={() => void dashboard.refetch()}>
              Retry
            </Button>
          }
        >
          Could not refresh — showing the figures as of {formatShopTime(data.as_of)}.
        </Alert>
      ) : null}

      {data === null ? (
        dashboard.isPending ? (
          <LoadingCards />
        ) : (
          <ErrorPanel error={dashboard.error} onRetry={() => void dashboard.refetch()} />
        )
      ) : (
        <>
          <SessionBand session={data.session} last={data.last_session} />

          <Box
            sx={{
              display: "grid",
              gap: 3,
              gridTemplateColumns: { xs: "1fr", md: "1fr 1fr" },
              alignItems: "start",
            }}
          >
            <TopFiveCard top5={data.top5} period={period} onPeriodChange={setPeriod} />
            <RevenueChart chart={data.chart} />
            <StockAlertsCard stock={data.stock} />
            <BackupCard
              backup={data.backup}
              running={backingUp.isPending}
              onBackUp={() => backingUp.mutate()}
              onExport={exportCopy}
              exporting={exporting.isPending}
              notice={notice}
              startError={backingUp.error}
              exportError={approvalOpen ? null : exportFailure}
              onRefresh={() => void dashboard.refetch()}
            />
          </Box>
        </>
      )}

      <ApprovalDialog
        open={approvalOpen}
        busy={exporting.isPending}
        error={isApprovalRequired(exporting.error) ? null : exporting.error}
        onApprove={approve}
        onClose={() => setApprovalOpen(false)}
      />
    </Stack>
  );
}

/** The per-card skeletons of an initial load (PRD §8: loading skeletons per card). */
function LoadingCards() {
  return (
    <Stack spacing={3} aria-busy="true" data-testid="dashboard-loading">
      <Skeleton variant="rounded" height={140} />
      <Box sx={{ display: "grid", gap: 3, gridTemplateColumns: { xs: "1fr", md: "1fr 1fr" } }}>
        <Skeleton variant="rounded" height={220} />
        <Skeleton variant="rounded" height={220} />
        <Skeleton variant="rounded" height={140} />
        <Skeleton variant="rounded" height={140} />
      </Box>
    </Stack>
  );
}

/** One labelled figure. A `dl` pair gives the value a name a screen reader reads with it. */
function Figure({
  label,
  value,
  large = false,
  testId,
}: {
  label: string;
  value: ReactNode;
  large?: boolean;
  testId?: string;
}) {
  return (
    <Box>
      <Typography component="dt" variant="body2" color="text.secondary">
        {label}
      </Typography>
      <Typography component="dd" variant={large ? "h3" : "h6"} sx={{ m: 0 }} data-testid={testId}>
        {value}
      </Typography>
    </Box>
  );
}

function SessionBand({
  session,
  last,
}: {
  session: Dashboard["session"];
  last: LastSession | null;
}) {
  if (session === null) {
    return (
      <Card component="section" aria-labelledby="session-title" data-testid="session-band">
        <CardContent>
          <Stack spacing={2}>
            <Stack
              direction={{ xs: "column", sm: "row" }}
              spacing={2}
              sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
            >
              <Box>
                <Typography id="session-title" variant="h6" component="h2" data-testid="no-session">
                  No session open
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  Opening a session belongs to the sale screen, where the float is entered.
                </Typography>
              </Box>
              <Button component={Link} to="/sale" variant="contained">
                Open a session at the till
              </Button>
            </Stack>
            {last === null ? (
              <Typography variant="body2" color="text.secondary">
                No session has been closed yet.
              </Typography>
            ) : (
              <Box data-testid="last-session">
                <Typography variant="subtitle2" component="p">
                  Last closed session
                </Typography>
                <Stack direction="row" spacing={2} sx={{ flexWrap: "wrap", rowGap: 1 }}>
                  <Typography variant="body2">{last.ref}</Typography>
                  <Typography variant="body2" color="text.secondary">
                    closed {formatShopDateTime(last.closed_at)} by {last.closed_by}
                  </Typography>
                  <Typography variant="body2">
                    revenue <Money amount={last.revenue} />
                  </Typography>
                </Stack>
              </Box>
            )}
          </Stack>
        </CardContent>
      </Card>
    );
  }

  const age = sessionAge(session.age_seconds);

  return (
    <Card component="section" aria-labelledby="session-title" data-testid="session-band">
      <CardContent>
        <Stack spacing={2}>
          <Stack direction="row" spacing={2} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
            <Typography id="session-title" variant="h6" component="h2">
              This session
            </Typography>
            <Chip label={session.ref} color="primary" size="small" data-testid="session-ref" />
            <Typography variant="body2" data-testid="session-opened">
              Opened {formatShopDateTime(session.opened_at)} by {session.opened_by}
            </Typography>
            <Chip
              label={`open ${age.label}`}
              color={age.aged ? "warning" : "default"}
              size="small"
              data-testid="session-age"
            />
            <Box sx={{ flexGrow: 1 }} />
            <Button component={Link} to="/close" variant="contained">
              Close
            </Button>
          </Stack>

          <Box
            component="dl"
            sx={{
              display: "grid",
              gap: 2,
              m: 0,
              fontVariantNumeric: "tabular-nums",
              gridTemplateColumns: { xs: "1fr 1fr", md: "2fr 1fr 1fr 1fr" },
            }}
          >
            <Figure
              label="Revenue · this session"
              value={<Money amount={session.revenue} />}
              large
              testId="session-revenue"
            />
            <Figure label="Cash" value={<Money amount={session.cash} />} testId="session-cash" />
            <Figure label="Card" value={<Money amount={session.card} />} testId="session-card" />
            <Figure
              label="On account"
              value={
                <Stack direction="row" spacing={0.5} sx={{ alignItems: "baseline" }}>
                  <Typography variant="h6" component="span" data-testid="session-on-account-count">
                    {session.on_account.count} sales ·
                  </Typography>
                  <Money amount={session.on_account.total} />
                </Stack>
              }
              testId="session-on-account"
            />
          </Box>
        </Stack>
      </CardContent>
    </Card>
  );
}

function TopFiveCard({
  top5,
  period,
  onPeriodChange,
}: {
  top5: Dashboard["top5"];
  period: TopPeriod;
  onPeriodChange: (period: TopPeriod) => void;
}) {
  const rows = top5[period];

  return (
    <Card component="section" aria-labelledby="top5-title" data-testid="top5-card">
      <CardContent>
        <Stack spacing={1}>
          <Typography id="top5-title" variant="h6" component="h2">
            Top 5 products
          </Typography>
          <Tabs
            value={period}
            onChange={(_, value: TopPeriod) => onPeriodChange(value)}
            aria-label="Top 5 period"
            variant="scrollable"
            allowScrollButtonsMobile
          >
            {TOP_PERIODS.map((value) => (
              <Tab key={value} value={value} label={PERIOD_LABELS[value]} />
            ))}
          </Tabs>

          {rows.length === 0 ? (
            <Typography variant="body2" color="text.secondary" data-testid="top5-empty">
              {emptyPeriodText(period)}
            </Typography>
          ) : (
            <Table
              size="small"
              aria-label={`Top 5 products, ${PERIOD_LABELS[period]}`}
              sx={{ fontVariantNumeric: "tabular-nums" }}
            >
              <TableHead>
                <TableRow>
                  <TableCell>#</TableCell>
                  <TableCell>Product</TableCell>
                  <TableCell align="right">Qty</TableCell>
                  <TableCell align="right">Revenue</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {rows.map((product, index) => (
                  <TableRow key={product.sku || product.name} data-testid={`top5-row-${index + 1}`}>
                    <TableCell>{index + 1}</TableCell>
                    <TableCell>{product.name}</TableCell>
                    <TableCell align="right">{quantityText(product.qty)}</TableCell>
                    <TableCell align="right">
                      <Money amount={product.revenue} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Stack>
      </CardContent>
    </Card>
  );
}

/**
 * One figure of the Stock alerts card: its label, and the server's count or a neutral "None".
 *
 * The count is the link — the server's number, never one computed here — and its accessible name
 * carries the state, so a screen reader hears "Out of stock, 1" rather than a bare "1" (PRD
 * "Screen-reader labels on every figure").
 */
function StockFigure({
  label,
  count,
  to,
  tone,
  testId,
}: {
  label: string;
  count: number;
  to: string;
  tone: "error.main" | "warning.main";
  testId: string;
}) {
  return (
    <Box sx={{ display: "flex", gap: 2, alignItems: "baseline", justifyContent: "space-between" }}>
      <Typography component="dt" variant="body1">
        {label}
      </Typography>
      <Typography
        component="dd"
        variant="h4"
        sx={{
          m: 0,
          color: count === 0 ? "text.secondary" : tone,
          fontVariantNumeric: "tabular-nums",
        }}
        data-testid={testId}
      >
        {count === 0 ? (
          "None"
        ) : (
          <Link to={to} aria-label={`${label}, ${count}`}>
            {count}
          </Link>
        )}
      </Typography>
    </Box>
  );
}

/**
 * One card, two figures (PRD §5): out leads because it is the one that stops a sale.
 *
 * Both numbers are Inventory's, carried by the payload as `stock.out` and `stock.low`, and each
 * links to the catalogue filtered to that state — the client counts nothing. Both zero is not a
 * pair of zeroes but the calm success line; when only one is zero its label stays, spelled
 * "None", and the other is the card's only number.
 */
function StockAlertsCard({ stock }: { stock: Dashboard["stock"] }) {
  const calm = stock.out === 0 && stock.low === 0;

  return (
    <Card component="section" aria-labelledby="stock-alerts-title" data-testid="stock-alerts-card">
      <CardContent>
        <Stack spacing={1}>
          <Typography id="stock-alerts-title" variant="h6" component="h2">
            Stock alerts
          </Typography>
          {calm ? (
            <Typography variant="body1" sx={{ color: "success.main" }} data-testid="stock-calm">
              Everything is above its minimum
            </Typography>
          ) : (
            <Box component="dl" sx={{ display: "grid", gap: 1, m: 0 }}>
              <StockFigure
                label="Out of stock"
                count={stock.out}
                to="/inventory?stock=out"
                tone="error.main"
                testId="stock-out"
              />
              <StockFigure
                label="Low stock"
                count={stock.low}
                to="/inventory?stock=low"
                tone="warning.main"
                testId="stock-low"
              />
            </Box>
          )}
        </Stack>
      </CardContent>
    </Card>
  );
}

function BackupCard({
  backup,
  running,
  onBackUp,
  onExport,
  exporting,
  notice,
  startError,
  exportError,
  onRefresh,
}: {
  backup: BackupState | null;
  running: boolean;
  onBackUp: () => void;
  onExport: (backup: BackupState) => void;
  exporting: boolean;
  notice: string | null;
  startError: unknown;
  exportError: unknown;
  onRefresh: () => void;
}) {
  return (
    <Card component="section" aria-labelledby="backup-title">
      <CardContent>
        <Stack spacing={2}>
          <Typography id="backup-title" variant="h6" component="h2">
            Backup
          </Typography>

          {backup === null ? (
            <Box>
              <Typography variant="body1" data-testid="backup-status">
                No backup yet
              </Typography>
              <Typography variant="body2" color="text.secondary">
                Backups run from here and from the close prompt.
              </Typography>
            </Box>
          ) : (
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              {backup.status === "RUNNING" ? (
                <CircularProgress size={16} aria-label="Backup running" />
              ) : null}
              <Typography variant="body1" data-testid="backup-status">
                {backupLine(backup)}
              </Typography>
            </Stack>
          )}

          <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", rowGap: 1 }}>
            <Button
              variant="contained"
              size="small"
              onClick={onBackUp}
              disabled={!canStartBackup(backup) || running}
            >
              Back up now
            </Button>
            {backup !== null && (backup.status === "FAILED" || backup.status === "STALE") ? (
              <Button size="small" onClick={onBackUp} disabled={!canStartBackup(backup) || running}>
                Retry
              </Button>
            ) : null}
            <Button
              size="small"
              onClick={() => {
                if (backup !== null) {
                  onExport(backup);
                }
              }}
              disabled={!canExport(backup) || exporting}
            >
              Export a copy
            </Button>
          </Stack>

          {notice !== null ? (
            <Alert severity="success" data-testid="export-notice">
              {notice}
            </Alert>
          ) : null}

          <ErrorPanel error={startError} onRefresh={onRefresh} />
          <ErrorPanel error={exportError} />
        </Stack>
      </CardContent>
    </Card>
  );
}
