/**
 * `/users/{id}` — one account's detail (users PRD §5.2; spec §4).
 *
 * Three cards, top to bottom as the PRD orders them: identity (with the actions inside the
 * actor's authority), credentials as *state* — "set, when, by whom" and the lockout's remaining
 * minutes, never a value — and the permission-gated audit trail.
 *
 * Every write sends or reuses the version the card loaded. A 409 is the API's "updated by
 * someone else" sentence and the screen offers a Refresh that reloads the record, because a
 * second save with the same stale version would only be refused again (PRD §9).
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Divider from "@mui/material/Divider";
import Paper from "@mui/material/Paper";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import { formatShopDateTime } from "../time/time";
import { AuditPanel } from "./AuditPanel";
import { fetchStaff, resetCredential, setActive, setRole, type Role } from "./api";
import {
  ROLE_LABEL,
  STATUS_LABEL,
  canArchive,
  canChangeRole,
  canEdit,
  canReadAudit,
  canResetCredential,
  canRestore,
  credentialLabel,
  lockoutLabel,
} from "./userRules";
import { UserFormDialog } from "./UserFormDialog";
import { UserReasonDialog } from "./UserReasonDialog";
import { UserResetDialog } from "./UserResetDialog";
import { UserRoleDialog } from "./UserRoleDialog";

export function UserScreen() {
  const params = useParams();
  const id = Number.parseInt(params.id ?? "", 10);
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const session = useSession();
  const actor = session.status === "authenticated" ? session.user : null;

  const detail = useResourceQuery("user", () => fetchStaff(id), { id }, { enabled: Number.isFinite(id) });
  const user = detail.data ?? null;

  const [editing, setEditing] = useState(false);
  const [roleOpen, setRoleOpen] = useState(false);
  const [reasonAction, setReasonAction] = useState<"archive" | "restore" | null>(null);
  const [resetKind, setResetKind] = useState<"password" | "pin" | null>(null);
  const [resetSaved, setResetSaved] = useState<null | Awaited<ReturnType<typeof fetchStaff>>>(null);

  // A list row's Edit link lands on this screen with `?edit=1`; the flag opens the form once.
  useEffect(() => {
    if (searchParams.get("edit") === "1" && user !== null && canEdit(actor?.role, user)) {
      setEditing(true);
      const next = new URLSearchParams(searchParams);
      next.delete("edit");
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, user, actor?.role, actor?.id, setSearchParams]);

  const writeIntent = useIntentKey("users.write");
  const refresh = () => {
    void invalidateResources(queryClient, "user", "users", "userAudit");
    void detail.refetch();
  };

  const change = useMutation({
    mutationFn: (input:
      | { kind: "role"; role: Role; reason: string }
      | { kind: "active"; active: boolean; reason: string }
      | { kind: "reset"; credential: "password" | "pin"; value: string; reason: string }) => {
      if (user === null) {
        throw new Error("no account loaded");
      }
      if (input.kind === "role") {
        return setRole(user.id, input.role, input.reason);
      }
      if (input.kind === "active") {
        return setActive(user.id, input.active, input.reason);
      }
      return resetCredential(
        user.id,
        input.credential,
        input.value,
        input.reason,
        writeIntent.key(),
      );
    },
    onSuccess: (saved, input) => {
      writeIntent.end();
      setRoleOpen(false);
      setReasonAction(null);
      if (input.kind === "reset") {
        setResetSaved(saved);
      }
      void invalidateResources(queryClient, "user", "users", "userAudit");
    },
  });

  const presented = change.error ? presentApiError(change.error) : null;

  if (!Number.isFinite(id)) {
    return <ErrorPanel error={null} emptyState={<Alert severity="error">That account does not exist.</Alert>} />;
  }

  if (user === null) {
    return detail.isPending ? (
      <Paper sx={{ p: 2 }} data-testid="user-detail-loading">
        <Skeleton height={36} />
        <Skeleton height={160} />
      </Paper>
    ) : (
      <ErrorPanel
        error={detail.error}
        onRetry={() => void detail.refetch()}
        emptyState={
          <Alert severity="warning">That account no longer exists.</Alert>
        }
      />
    );
  }

  const self = actor?.id === user.id;
  const auditAllowed = canReadAudit(actor?.role, user.role);
  const statusNote =
    user.status === "ARCHIVED"
      ? "This account is archived: it cannot sign in and is read-only until restored."
      : null;

  return (
    <Stack spacing={2}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1}
        sx={{ justifyContent: "space-between", alignItems: { sm: "center" } }}
      >
        <Stack spacing={0.5}>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <Typography variant="h4" component="h1" data-testid="user-heading">
              {user.display_name}
            </Typography>
            <Chip size="small" label={ROLE_LABEL[user.role]} data-testid="user-detail-role" />
            <Chip
              size="small"
              variant="outlined"
              label={STATUS_LABEL[user.status]}
              data-testid="user-detail-status"
            />
          </Stack>
          <Typography variant="body2" color="text.secondary" sx={{ fontFamily: "monospace" }}>
            {user.username}
          </Typography>
        </Stack>
        <Stack direction="row" spacing={1}>
          <Button component={Link} to="/users" size="small">
            Back to staff
          </Button>
          {canEdit(actor?.role, user) ? (
            <Button
              size="small"
              variant="outlined"
              onClick={() => setEditing(true)}
              data-testid="user-detail-edit"
            >
              Edit
            </Button>
          ) : null}
          {canChangeRole(actor?.role, actor?.id, user) ? (
            <Button
              size="small"
              variant="outlined"
              onClick={() => setRoleOpen(true)}
              data-testid="user-detail-set-role"
            >
              Set role
            </Button>
          ) : null}
          {canArchive(actor?.role, actor?.id, user) ? (
            <Button
              size="small"
              color="error"
              onClick={() => setReasonAction("archive")}
              data-testid="user-detail-archive"
            >
              Archive
            </Button>
          ) : null}
          {canRestore(actor?.role, user) ? (
            <Button
              size="small"
              onClick={() => setReasonAction("restore")}
              data-testid="user-detail-restore"
            >
              Restore
            </Button>
          ) : null}
        </Stack>
      </Stack>

      {statusNote !== null ? (
        <Alert severity="info" data-testid="user-archived-note">
          {statusNote}
        </Alert>
      ) : null}
      {self ? (
        <Alert severity="info" data-testid="user-self-note">
          This is your own account: a peer changes your role or archives it, and you change your
          own password and PIN from My account.
        </Alert>
      ) : null}
      {presented !== null && presented.surface === "conflict" ? (
        <ErrorPanel error={change.error} onRefresh={refresh} />
      ) : null}

      <Paper sx={{ p: 2 }} data-testid="user-identity">
        <Stack spacing={1.5}>
          <Typography variant="h6" component="h2">
            Identity
          </Typography>
          <Stack direction={{ xs: "column", sm: "row" }} spacing={3} sx={{ flexWrap: "wrap" }}>
            <Field label="Display name" value={user.display_name} />
            <Field label="Username" value={user.username} monospace />
            <Field label="Role" value={ROLE_LABEL[user.role]} />
            <Field label="Status" value={STATUS_LABEL[user.status]} />
            <Field label="Email" value={user.email === "" ? "—" : user.email} />
            <Field label="Phone" value={user.phone === "" ? "—" : user.phone} />
            <Field label="Created" value={formatShopDateTime(user.created)} />
            <Field label="Updated" value={formatShopDateTime(user.updated)} />
            <Field label="Last sign-in" value={user.last_sign_in === null ? "Never" : formatShopDateTime(user.last_sign_in)} />
          </Stack>
        </Stack>
      </Paper>

      <Paper sx={{ p: 2 }} data-testid="user-credentials">
        <Stack spacing={1.5}>
          <Typography variant="h6" component="h2">
            Credentials
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Values are not stored or shown anywhere recoverable — only when each was last set and
            by whom.
          </Typography>
          <Divider />
          <Field label="Password" value={credentialLabel(user.credentials.password)} />
          <Field label="PIN" value={credentialLabel(user.credentials.pin)} />
          <Field
            label="Must change password"
            value={user.credentials.must_change_password ? "Yes" : "No"}
          />
          <Field
            label="Lockout"
            value={lockoutLabel(user.credentials.lockout)}
            testId="user-lockout"
          />
          {canResetCredential(actor?.role, actor?.id, user) ? (
            <Stack direction="row" spacing={1}>
              <Button
                size="small"
                variant="outlined"
                onClick={() => {
                  setResetSaved(null);
                  setResetKind("password");
                }}
                data-testid="user-reset-password-open"
              >
                Reset password
              </Button>
              <Button
                size="small"
                variant="outlined"
                onClick={() => {
                  setResetSaved(null);
                  setResetKind("pin");
                }}
                data-testid="user-reset-pin-open"
              >
                Reset PIN
              </Button>
            </Stack>
          ) : null}
        </Stack>
      </Paper>

      {auditAllowed ? (
        <AuditPanel userId={user.id} />
      ) : (
        <Paper sx={{ p: 2 }} data-testid="user-audit-denied">
          <Typography variant="h6" component="h2">
            Audit trail
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Only an admin can read an admin account&apos;s audit trail.
          </Typography>
        </Paper>
      )}

      <UserFormDialog
        open={editing}
        detail={user}
        actorRole={actor?.role}
        onClose={() => setEditing(false)}
        onSaved={() => {
          setEditing(false);
          void invalidateResources(queryClient, "user", "users", "userAudit");
        }}
        onRefresh={() => {
          setEditing(false);
          refresh();
        }}
      />

      <UserRoleDialog
        open={roleOpen}
        name={user.display_name}
        currentRole={user.role}
        actorRole={actor?.role}
        pending={change.isPending}
        error={presented}
        onConfirm={(role, reason) => change.mutate({ kind: "role", role, reason })}
        onClose={() => {
          change.reset();
          setRoleOpen(false);
        }}
      />

      {reasonAction !== null ? (
        <UserReasonDialog
          open
          action={reasonAction}
          name={user.display_name}
          pending={change.isPending}
          error={presented}
          onConfirm={(reason) =>
            change.mutate({ kind: "active", active: reasonAction === "restore", reason })
          }
          onClose={() => {
            change.reset();
            setReasonAction(null);
          }}
        />
      ) : null}

      {resetKind !== null ? (
        <UserResetDialog
          open
          kind={resetKind}
          name={user.display_name}
          pending={change.isPending}
          error={presented}
          saved={resetSaved}
          onConfirm={(value, reason) =>
            change.mutate({ kind: "reset", credential: resetKind, value, reason })
          }
          onClose={() => {
            change.reset();
            setResetSaved(null);
            setResetKind(null);
          }}
        />
      ) : null}
    </Stack>
  );
}

function Field({
  label,
  value,
  monospace = false,
  testId,
}: {
  label: string;
  value: string;
  monospace?: boolean;
  testId?: string;
}) {
  return (
    <Stack spacing={0.25} sx={{ minWidth: 180 }}>
      <Typography variant="caption" color="text.secondary">
        {label}
      </Typography>
      <Typography
        variant="body2"
        sx={monospace ? { fontFamily: "monospace" } : undefined}
        data-testid={testId}
      >
        {value}
      </Typography>
    </Stack>
  );
}
