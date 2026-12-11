import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Navigate, useLocation } from "react-router";

import { ErrorSurface } from "../api/ErrorPanel";
import { inputErrorProps, presentApiError } from "../api/errors";
import { useSession } from "../auth/AuthProvider";
import { DASHBOARD_PATH, returnToFromSearch } from "../auth/guards";
import { SESSION_QUERY_KEY, changePassword } from "../auth/session";

/**
 * `/change-password` — one screen, two modes (users §3.6, frontend.md §2-§3).
 *
 * **Forced**: the account's password was chosen by somebody else, so this is the only screen it
 * may open. The banner is persistent and has no dismiss control, because the condition it
 * describes is not a notice — it is the reason the screen is showing at all.
 *
 * **Self-service**: the same form reached on purpose. Both modes require the current password, and
 * a success resumes the address the guard interrupted, or the dashboard.
 */
export function ChangePassword() {
  const session = useSession();
  const forced = session.status === "authenticated" && session.user.must_change_password;

  const location = useLocation();
  const returnTo = returnToFromSearch(location.search) ?? DASHBOARD_PATH;

  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [mismatch, setMismatch] = useState(false);
  // The address a success resumes. Declared, not navigated imperatively, so this screen is the only
  // navigator on the route (the same reason `SignIn` does it this way).
  const [resumeAt, setResumeAt] = useState<string | null>(null);

  const queryClient = useQueryClient();

  const change = useMutation({
    mutationFn: () => changePassword(current, next),
    onSuccess: (updated) => {
      // The answer carries the cleared flag; seeding the session query is what lets the guard
      // admit the caller on the route this resumes (frontend.md §3, §6).
      queryClient.setQueryData(SESSION_QUERY_KEY, updated);
      setResumeAt(returnTo);
    },
  });

  const presented = change.error ? presentApiError(change.error) : null;
  const currentProps = presented ? inputErrorProps(presented, "current") : { error: false };
  const newProps = presented ? inputErrorProps(presented, "new") : { error: false };

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (next !== confirm) {
      // The server does not take the second copy, so this one rule is the screen's own.
      setMismatch(true);
      return;
    }
    setMismatch(false);
    if (!change.isPending) {
      change.mutate();
    }
  }

  // A success resumes only once the cleared flag is in the session the guard reads; until then the
  // form stays put rather than bouncing through the forced-change redirect.
  if (
    resumeAt !== null &&
    session.status === "authenticated" &&
    !session.user.must_change_password
  ) {
    return <Navigate to={resumeAt} replace />;
  }

  return (
    <Stack spacing={2} sx={{ maxWidth: 560 }}>
      <Stack spacing={0.5}>
        <Typography variant="h4" component="h1">
          Change password
        </Typography>
        <Typography variant="body2" color="text.secondary">
          {forced
            ? "Your password was set by someone else. Choose your own to continue."
            : "Choose a new password. You will need your current password to confirm it."}
        </Typography>
      </Stack>

      {forced ? (
        <Alert severity="warning" data-testid="forced-change-banner">
          You cannot use any other screen until your password is changed. This screen is shown
          because the password on this account was chosen by someone else.
        </Alert>
      ) : null}

      {presented ? <ErrorSurface presented={presented} /> : null}

      <Card>
        <CardContent>
          <Box component="form" onSubmit={submit} noValidate>
            <Stack spacing={2}>
              {/* Current and new passwords are case-preserved (frontend.md §7). */}
              <TextField
                label="Current password"
                name="current"
                type="password"
                autoComplete="current-password"
                autoFocus
                required
                value={current}
                onChange={(event) => setCurrent(event.target.value)}
                {...currentProps}
              />
              <TextField
                label="New password"
                name="new"
                type="password"
                autoComplete="new-password"
                helperText="At least 8 characters, and not your username or your current password."
                required
                value={next}
                onChange={(event) => {
                  setNext(event.target.value);
                  setMismatch(false);
                }}
                {...newProps}
              />
              <TextField
                label="Confirm new password"
                name="confirm"
                type="password"
                autoComplete="new-password"
                required
                value={confirm}
                onChange={(event) => {
                  setConfirm(event.target.value);
                  setMismatch(false);
                }}
                error={mismatch}
                helperText={mismatch ? "The passwords do not match." : undefined}
              />
              <Button type="submit" variant="contained" size="large" loading={change.isPending}>
                Change password
              </Button>
            </Stack>
          </Box>
        </CardContent>
      </Card>
    </Stack>
  );
}
