/**
 * `/users` — the staff list (users PRD §5.1; spec §4).
 *
 * One read answers the list: `GET /api/users` with the search, the role and status filters and
 * the page in the URL, so a view is bookmarkable and the back button works. The default is the
 * PRD's default view — active accounts by display name — and the server sorts and pages it; the
 * screen never re-sorts.
 *
 * The PIN, the password and the lockout state are not in this payload at all (the serializer
 * omits them), so the list cannot render them. Actions are gated by `userRules`: a manager's
 * admin rows carry View only, and the actor's own row carries no archive.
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
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { pagePosition } from "../api/page";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { useDebouncedValue } from "../sale/useDebouncedValue";
import { fetchStaffPage, setActive } from "./api";
import {
  ROLE_FILTER_OPTIONS,
  ROLE_LABEL,
  STATUS_FILTER_OPTIONS,
  STATUS_LABEL,
  canArchive,
  canEdit,
  canRestore,
  contactFor,
  lastSignInLabel,
  readFilters,
  toListQuery,
  withFilter,
} from "./userRules";
import { UserFormDialog } from "./UserFormDialog";
import { UserReasonDialog } from "./UserReasonDialog";

const PAGE_SIZE = 25;

export function UserListScreen() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const session = useSession();
  const actor = session.status === "authenticated" ? session.user : null;

  const filters = readFilters(params);
  const query = toListQuery(filters);
  const page = useResourceQuery("users", () => fetchStaffPage(query), query);
  const rows = page.data ?? null;

  // ------ the search: typed locally, debounced, then put in the URL
  const [term, setTerm] = useState(filters.search);
  const debouncedTerm = useDebouncedValue(term, 250);

  useEffect(() => {
    if (debouncedTerm.trim() !== filters.search) {
      setParams(withFilter(params, "search", debouncedTerm.trim()), { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedTerm]);

  useEffect(() => {
    setTerm((current) => (current === filters.search ? current : filters.search));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters.search]);

  function applyFilter(key: "status" | "role" | "page", value: string | null): void {
    setParams(withFilter(params, key, value));
  }

  // ------ create
  const [creating, setCreating] = useState(false);

  // ------ archive / restore from a row
  const [target, setTarget] = useState<{
    id: number;
    name: string;
    action: "archive" | "restore";
  } | null>(null);
  const reason = useRef<string | null>(null);
  const change = useMutation({
    mutationFn: (chosen: { id: number; action: "archive" | "restore" }) =>
      setActive(chosen.id, chosen.action === "restore", reason.current ?? ""),
    onSuccess: () => {
      reason.current = null;
      setTarget(null);
      void invalidateResources(queryClient, "users", "user", "userAudit");
    },
  });
  const changeError = change.error ? presentApiError(change.error) : null;

  const position = pagePosition(filters.page, rows?.page_size ?? PAGE_SIZE, rows?.count ?? 0);
  const totalPages = rows?.pages ?? 0;
  const narrowed =
    filters.search !== "" || filters.role !== "all" || filters.status !== "active";

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
      >
        <Stack spacing={0.5}>
          <Typography variant="h4" component="h1">
            Users
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Staff accounts, their roles and their audit trails.
          </Typography>
        </Stack>
        <Button variant="contained" onClick={() => setCreating(true)} data-testid="new-user">
          New user
        </Button>
      </Stack>

      <Paper sx={{ p: 2 }} data-testid="user-filters">
        <Stack direction={{ xs: "column", md: "row" }} spacing={2} sx={{ flexWrap: "wrap" }}>
          <TextField
            size="small"
            label="Search"
            placeholder="Username or display name"
            value={term}
            onChange={(event) => setTerm(event.target.value)}
            sx={{ minWidth: 260 }}
            data-testid="user-search"
          />
          <TextField
            select
            size="small"
            label="Role"
            value={filters.role}
            onChange={(event) => applyFilter("role", event.target.value)}
            sx={{ minWidth: 150 }}
            data-testid="user-filter-role"
          >
            {ROLE_FILTER_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            select
            size="small"
            label="Status"
            value={filters.status}
            onChange={(event) => applyFilter("status", event.target.value)}
            sx={{ minWidth: 140 }}
            data-testid="user-filter-status"
          >
            {STATUS_FILTER_OPTIONS.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>
          {narrowed ? (
            <Button
              size="small"
              onClick={() => {
                setTerm("");
                const next = new URLSearchParams(params);
                for (const key of ["search", "role", "status", "page"]) {
                  next.delete(key);
                }
                setParams(next);
              }}
              data-testid="user-clear-filters"
            >
              Clear
            </Button>
          ) : null}
        </Stack>
      </Paper>

      {rows === null ? (
        page.isPending ? (
          <Paper sx={{ p: 2 }} data-testid="user-loading">
            <Skeleton height={36} />
            <Skeleton height={36} />
            <Skeleton height={36} />
          </Paper>
        ) : (
          <ErrorPanel error={page.error} onRetry={() => void page.refetch()} />
        )
      ) : (
        <Paper data-testid="user-list">
          <Table size="small" aria-label="Staff" sx={{ fontVariantNumeric: "tabular-nums" }}>
            <TableHead>
              <TableRow>
                <TableCell>Display name</TableCell>
                <TableCell>Username</TableCell>
                <TableCell>Role</TableCell>
                <TableCell>Status</TableCell>
                <TableCell>Contact</TableCell>
                <TableCell>Last sign-in</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.results.map((row) => (
                <TableRow key={row.id} hover data-testid={`user-row-${row.id}`}>
                  <TableCell>{row.display_name}</TableCell>
                  <TableCell sx={{ fontFamily: "monospace" }}>{row.username}</TableCell>
                  <TableCell>
                    <Chip
                      size="small"
                      label={ROLE_LABEL[row.role]}
                      data-testid={`user-role-${row.id}`}
                    />
                  </TableCell>
                  <TableCell data-testid={`user-status-${row.id}`}>
                    {STATUS_LABEL[row.status]}
                  </TableCell>
                  <TableCell>{contactFor(row)}</TableCell>
                  <TableCell>{lastSignInLabel(row.last_sign_in)}</TableCell>
                  <TableCell align="right">
                    <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end" }}>
                      <Button
                        size="small"
                        component={Link}
                        to={`/users/${row.id}`}
                        data-testid={`user-view-${row.id}`}
                      >
                        View
                      </Button>
                      {canEdit(actor?.role, row) ? (
                        <Button
                          size="small"
                          component={Link}
                          to={`/users/${row.id}?edit=1`}
                          data-testid={`user-edit-${row.id}`}
                        >
                          Edit
                        </Button>
                      ) : null}
                      {canArchive(actor?.role, actor?.id, row) ? (
                        <Button
                          size="small"
                          color="error"
                          onClick={() =>
                            setTarget({ id: row.id, name: row.display_name, action: "archive" })
                          }
                          data-testid={`user-archive-${row.id}`}
                        >
                          Archive
                        </Button>
                      ) : null}
                      {canRestore(actor?.role, row) ? (
                        <Button
                          size="small"
                          onClick={() =>
                            setTarget({ id: row.id, name: row.display_name, action: "restore" })
                          }
                          data-testid={`user-restore-${row.id}`}
                        >
                          Restore
                        </Button>
                      ) : null}
                    </Stack>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>

          {rows.results.length === 0 ? (
            <Typography
              variant="body2"
              color="text.secondary"
              sx={{ p: 3 }}
              data-testid="user-list-empty"
            >
              {narrowed
                ? "No staff match your search."
                : "No staff accounts yet — create the first one."}
            </Typography>
          ) : null}

          <Stack
            direction={{ xs: "column", sm: "row" }}
            spacing={2}
            sx={{ p: 2, justifyContent: "space-between", alignItems: { sm: "center" } }}
            data-testid="user-list-footer"
          >
            <Typography variant="body2" color="text.secondary" data-testid="user-page-position">
              {position.rows} · {position.pages}
            </Typography>
            <Stack direction="row" spacing={1}>
              <Button
                size="small"
                disabled={filters.page <= 1}
                onClick={() => applyFilter("page", String(filters.page - 1))}
                data-testid="user-page-prev"
              >
                Previous
              </Button>
              <Button
                size="small"
                disabled={totalPages === 0 || filters.page >= totalPages}
                onClick={() => applyFilter("page", String(filters.page + 1))}
                data-testid="user-page-next"
              >
                Next
              </Button>
            </Stack>
          </Stack>
        </Paper>
      )}

      <UserFormDialog
        open={creating}
        detail={null}
        actorRole={actor?.role}
        onClose={() => setCreating(false)}
        onSaved={(saved) => {
          setCreating(false);
          void invalidateResources(queryClient, "users");
          void navigate(`/users/${saved.id}`);
        }}
      />

      {target !== null ? (
        <UserReasonDialog
          open
          action={target.action}
          name={target.name}
          pending={change.isPending}
          error={changeError}
          onConfirm={(text) => {
            reason.current = text;
            change.mutate({ id: target.id, action: target.action });
          }}
          onClose={() => {
            change.reset();
            setTarget(null);
          }}
        />
      ) : null}
    </Stack>
  );
}
