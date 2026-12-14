import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Divider from "@mui/material/Divider";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { ErrorSurface } from "../api/ErrorPanel";
import { inputErrorProps, presentApiError, type PresentedError } from "../api/errors";
import { useSession } from "../auth/AuthProvider";
import { SESSION_QUERY_KEY, changePassword, changePin } from "../auth/session";
import { ROLE_LABEL } from "../users/userRules";

/**
 * `/account` — My account (users PRD §5.3, §3.7; spec §6; frontend.md §2).
 *
 * The identity block is read-only: the display name printed on receipts goes through a manager, so
 * this screen offers no field for it. What it does offer is the two credential changes any
 * signed-in account may make — its password, and its PIN — each confirmed by the **current
 * password**, never by the PIN itself (users §3.7: a PIN may be shared or observed).
 *
 * The two forms are independent on purpose: one mutation, one set of fields and one success notice
 * each, so a refused PIN never empties the password form. Neither is the forced-change screen — a
 * flagged account never reaches this route (frontend.md §3), and `/change-password` stays the one
 * screen that clears the flag.
 */

/**
 * The PIN form's one deviation from frontend.md §4's table: `409 pin_in_use` is a field error on
 * the PIN, not "that record changed since you loaded it" — nothing changed, the number is taken.
 * The server's message never says whose PIN it is, so it is safe to print on the input.
 */
function pinPresented(presented: PresentedError | null): PresentedError | null {
  if (presented === null || presented.code !== "pin_in_use") {
    return presented;
  }
  return {
    ...presented,
    surface: "fields",
    fields: { new_pin: presented.message },
    refreshable: false,
  };
}

/** The first of `names` the server's envelope bound a message to, else a clean input. */
function boundError(presented: PresentedError | null, ...names: string[]) {
  for (const name of names) {
    const props = presented ? inputErrorProps(presented, name) : { error: false };
    if (props.error) {
      return props;
    }
  }
  return { error: false };
}

/** True when the failure is already on an input, so the banner would only repeat it. */
function boundToAField(presented: PresentedError): boolean {
  return presented.surface === "fields" && Object.keys(presented.fields).length > 0;
}

export function Account() {
  const session = useSession();
  const queryClient = useQueryClient();
  const user = session.status === "authenticated" ? session.user : null;

  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [mismatch, setMismatch] = useState(false);
  const [passwordSaved, setPasswordSaved] = useState<string | null>(null);

  const password = useMutation({
    mutationFn: () => changePassword(current, next),
    onSuccess: (updated) => {
      // The answer is the identity the session query already holds; seeding it is what updates the
      // top bar and keeps a later `/auth/me` from being the only way to learn the new state.
      queryClient.setQueryData(SESSION_QUERY_KEY, updated);
      setCurrent("");
      setNext("");
      setConfirm("");
      setMismatch(false);
      setPasswordSaved("Your password has been changed.");
    },
  });

  const [pinPassword, setPinPassword] = useState("");
  const [newPin, setNewPin] = useState("");
  const [pinSaved, setPinSaved] = useState<string | null>(null);

  const pin = useMutation({
    mutationFn: () => changePin(pinPassword, newPin),
    onSuccess: () => {
      // Nothing of the PIN is kept: not the value, not a masked copy, not the response.
      setPinPassword("");
      setNewPin("");
      setPinSaved("Your PIN has been changed.");
    },
  });

  const passwordError = password.error ? presentApiError(password.error) : null;
  const pinError = pinPresented(pin.error ? presentApiError(pin.error) : null);

  function submitPassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (next !== confirm) {
      // The server never sees the second copy, so this one rule is the screen's own.
      setMismatch(true);
      return;
    }
    setMismatch(false);
    setPasswordSaved(null);
    password.mutate();
  }

  function submitPin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPinSaved(null);
    pin.mutate();
  }

  if (user === null) {
    return null;
  }

  return (
    <Stack spacing={2} sx={{ maxWidth: 560 }}>
      <Stack spacing={0.5}>
        <Typography variant="h4" component="h1">
          My account
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Your identity, and the two credentials you can change yourself.
        </Typography>
      </Stack>

      <Card>
        <CardContent>
          <Box
            component="dl"
            sx={{
              display: "grid",
              gridTemplateColumns: { xs: "1fr", sm: "auto 1fr" },
              columnGap: 3,
              rowGap: 1,
              m: 0,
            }}
          >
            <Typography component="dt" variant="body2" color="text.secondary">
              Display name
            </Typography>
            <Typography component="dd" variant="body1" sx={{ m: 0, fontWeight: 500 }}>
              {user.display_name}
            </Typography>
            <Typography component="dt" variant="body2" color="text.secondary">
              Username
            </Typography>
            <Typography component="dd" variant="body1" sx={{ m: 0 }}>
              {user.username}
            </Typography>
            <Typography component="dt" variant="body2" color="text.secondary">
              Role
            </Typography>
            <Typography component="dd" variant="body1" sx={{ m: 0 }}>
              {ROLE_LABEL[user.role]}
            </Typography>
          </Box>

          <Divider sx={{ my: 2 }} />

          {/* Read-only by design: the name printed on receipts is not the owner's to change. */}
          <Typography variant="body2" color="text.secondary">
            These are read-only. Your display name is changed by a manager or an admin.
          </Typography>
        </CardContent>
      </Card>

      <Card>
        <CardContent>
          <Stack spacing={2}>
            <Stack spacing={0.5}>
              <Typography variant="h6" component="h2">
                Password
              </Typography>
              <Typography variant="body2" color="text.secondary">
                At least 8 characters, and not your username or your current password.
              </Typography>
            </Stack>

            {passwordSaved ? (
              <Alert severity="success" role="status">
                {passwordSaved}
              </Alert>
            ) : null}
            {passwordError ? <ErrorSurface presented={passwordError} /> : null}

            <Box component="form" onSubmit={submitPassword} noValidate>
              <Stack spacing={2}>
                <TextField
                  label="Current password"
                  name="current"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={current}
                  onChange={(event) => setCurrent(event.target.value)}
                  {...boundError(passwordError, "current")}
                />
                <TextField
                  label="New password"
                  name="new"
                  type="password"
                  autoComplete="new-password"
                  required
                  value={next}
                  onChange={(event) => {
                    setNext(event.target.value);
                    setMismatch(false);
                  }}
                  {...boundError(passwordError, "new")}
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
                <Button type="submit" variant="contained" loading={password.isPending}>
                  Change password
                </Button>
              </Stack>
            </Box>
          </Stack>
        </CardContent>
      </Card>

      <Card>
        <CardContent>
          <Stack spacing={2}>
            <Stack spacing={0.5}>
              <Typography variant="h6" component="h2">
                PIN
              </Typography>
              <Typography variant="body2" color="text.secondary">
                4 to 6 digits, different from your current PIN and from everyone else&apos;s.
              </Typography>
            </Stack>

            {pinSaved ? (
              <Alert severity="success" role="status">
                {pinSaved}
              </Alert>
            ) : null}
            {/* A failure the server bound to an input is printed there, not twice. */}
            {pinError && !boundToAField(pinError) ? <ErrorSurface presented={pinError} /> : null}

            <Box component="form" onSubmit={submitPin} noValidate>
              <Stack spacing={2}>
                <TextField
                  label="Your password"
                  name="current_password"
                  type="password"
                  autoComplete="current-password"
                  helperText="Your password confirms this, not your PIN."
                  required
                  value={pinPassword}
                  onChange={(event) => setPinPassword(event.target.value)}
                  {...boundError(pinError, "current_password")}
                />
                <TextField
                  label="New PIN"
                  name="new_pin"
                  type="password"
                  autoComplete="off"
                  required
                  slotProps={{ htmlInput: { inputMode: "numeric", maxLength: 6 } }}
                  helperText="4 to 6 digits."
                  value={newPin}
                  onChange={(event) => setNewPin(event.target.value)}
                  {...boundError(pinError, "new_pin", "pin")}
                />
                <Button type="submit" variant="contained" loading={pin.isPending}>
                  Change PIN
                </Button>
              </Stack>
            </Box>
          </Stack>
        </CardContent>
      </Card>
    </Stack>
  );
}
