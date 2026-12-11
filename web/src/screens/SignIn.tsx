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

import { ApiError } from "../api/client";
import { ErrorPanel } from "../api/ErrorPanel";
import { ruleForStatus } from "../api/errors";
import { useSession } from "../auth/AuthProvider";
import {
  CHANGE_PASSWORD_PATH,
  changePasswordPathFor,
  DASHBOARD_PATH,
  returnToFromSearch,
} from "../auth/guards";
import { SESSION_QUERY_KEY, signIn } from "../auth/session";
import { useShopSettings } from "../settings/shopSettings";

/** The §4 row for a 401, which is also the sentence the session guard sends the caller here for. */
const SESSION_ENDED = ruleForStatus(401).message;

/** The PRD's one generic sign-in failure (users §3.1) — the fallback when the server is mute. */
const GENERIC_FAILURE = "Username or secret is incorrect.";

/**
 * `/login` — the single sign-in card (users §3.1, frontend.md §2-§3).
 *
 * Everything the screen must not get wrong lives here: the business identity renders before a
 * session exists; a `returnTo` is honoured after success and never trusted when it points off the
 * app; a flagged account is sent to the change screen first; and the §4 table's 401 / 429 rows are
 * rendered inline, because on this screen a 401 is a wrong credential rather than a redirect.
 */
export function SignIn() {
  const [username, setUsername] = useState("");
  const [secret, setSecret] = useState("");
  // The target a completed sign-in chose. Declared as a state, not an imperative `navigate`, so
  // this screen is the only navigator: a redirect rendered by a parent guard would race it and
  // replace a `returnTo` with the dashboard.
  const [signedInTo, setSignedInTo] = useState<string | null>(null);
  const location = useLocation();
  const returnTo = returnToFromSearch(location.search);
  const session = useSession();
  const shopSettings = useShopSettings();
  const queryClient = useQueryClient();

  const login = useMutation({
    mutationFn: () => signIn(username, secret),
    onSuccess: (result) => {
      // The session query is the shell's identity (frontend.md §6): seeding it is what lets the
      // frame's guard admit the caller on the route this is about to open.
      queryClient.setQueryData(SESSION_QUERY_KEY, result.user);
      const destination = returnTo ?? DASHBOARD_PATH;
      // A password someone else chose is changed before anything else (users §3.6).
      setSignedInTo(
        result.must_change_password ? changePasswordPathFor(destination) : destination,
      );
    },
  });

  // A 401 here is the credential refusal the PRD words generically; a 429 is the lockout, whose
  // server message carries the wait. Neither is the app's redirect, so neither goes through the
  // §4 "login" surface that `ErrorPanel` deliberately stays silent for (frontend.md §4).
  const failure = login.error;
  const credentialMessage =
    failure instanceof ApiError && (failure.status === 401 || failure.status === 429)
      ? failure.message ||
        (failure.status === 429 ? ruleForStatus(429).message : GENERIC_FAILURE)
      : null;
  const credentialFailure = credentialMessage !== null;

  const sessionEnded = session.status === "anonymous" && session.expired === true;
  const name = shopSettings.data?.business_name;
  const logoUrl = shopSettings.data?.logo_url ?? null;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!login.isPending) {
      login.mutate();
    }
  }

  if (session.status === "authenticated") {
    // A signed-in visitor is sent on from `/login`. A fresh sign-in uses the target it chose; one
    // who simply arrived here lands on the dashboard, or on the change screen when the flag is set.
    const fallback = session.user.must_change_password ? CHANGE_PASSWORD_PATH : DASHBOARD_PATH;
    return <Navigate to={signedInTo ?? fallback} replace />;
  }

  return (
    <Box
      component="main"
      sx={{
        minHeight: "100vh",
        display: "grid",
        placeItems: "center",
        px: 3,
        py: 4,
        bgcolor: "background.default",
      }}
    >
      <Card sx={{ width: "100%", maxWidth: 420 }}>
        <CardContent sx={{ p: { xs: 3, sm: 4 } }}>
          <Stack spacing={2.5}>
            {name || logoUrl ? (
              <Stack spacing={1} sx={{ alignItems: "center" }}>
                {logoUrl ? (
                  // The name sits beside the mark, so the image itself is decorative.
                  <Box
                    component="img"
                    src={logoUrl}
                    alt=""
                    data-testid="business-logo"
                    sx={{ maxHeight: 56, maxWidth: 200, objectFit: "contain" }}
                  />
                ) : null}
                {name ? (
                  <Typography
                    variant="h5"
                    component="p"
                    data-testid="business-name"
                    sx={{ textAlign: "center" }}
                  >
                    {name}
                  </Typography>
                ) : null}
              </Stack>
            ) : null}

            <Stack spacing={0.5}>
              <Typography variant="h4" component="h1">
                Sign in
              </Typography>
              <Typography variant="body2" color="text.secondary">
                Use the username and the password or PIN you were given.
              </Typography>
            </Stack>

            {sessionEnded ? (
              <Alert severity="info" role="status">
                {SESSION_ENDED}
              </Alert>
            ) : null}

            {credentialMessage ? (
              <Alert severity="error" role="alert">
                {credentialMessage}
              </Alert>
            ) : null}
            {!credentialFailure ? (
              <ErrorPanel error={login.error} onRetry={() => login.mutate()} />
            ) : null}

            <Box component="form" onSubmit={submit} noValidate>
              <Stack spacing={2}>
                {/* Username and secret are the two inputs frontend.md §7 keeps case as typed. */}
                <TextField
                  label="Username"
                  name="username"
                  autoComplete="username"
                  autoFocus
                  value={username}
                  onChange={(event) => setUsername(event.target.value)}
                />
                <TextField
                  label="Secret"
                  name="secret"
                  type="password"
                  autoComplete="current-password"
                  helperText="Your password, or a PIN if your role allows one."
                  value={secret}
                  onChange={(event) => setSecret(event.target.value)}
                />
                <Button type="submit" variant="contained" size="large" loading={login.isPending}>
                  Sign in
                </Button>
              </Stack>
            </Box>
          </Stack>
        </CardContent>
      </Card>
    </Box>
  );
}
