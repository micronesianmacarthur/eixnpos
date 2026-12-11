/**
 * The session bar: the store's one open trading session, above the cart and never scrolled away
 * (PRD §1.2, §2).
 *
 * It is also the till's second guard (frontend.md §2: `/sale` is "signed in + session"). Rather
 * than redirecting — a redirect into a screen that redirects again is the loop §2 forbids — the
 * bar renders the absence as a prompt with the one action that resolves it, and the till below
 * refuses to start a cart (PRD §1.5).
 *
 * The float prefill is `GET /api/close/suggested-float`, the previous close's kept float; the
 * opening itself is `POST /api/session`, open to every signed-in role (PRD §1.2).
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Paper from "@mui/material/Paper";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { inputErrorProps, presentApiError } from "../api/errors";
import { resourceKey, useResourceQuery } from "../api/query";
import { Money } from "../money/Money";
import { formatShopTime } from "../time/time";
import {
  fetchSuggestedFloat,
  openSession,
  type TradingSession,
} from "./api";

export function SessionBar({
  session,
  loading,
  error,
  onRetry,
}: {
  session: TradingSession | null | undefined;
  loading: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  const [dialogOpen, setDialogOpen] = useState(false);

  return (
    <Paper
      data-testid="session-bar"
      component="section"
      aria-label="Trading session"
      sx={{
        // Above the cart and pinned: the operator must never be able to scroll the session out of
        // sight (PRD §2).
        position: "sticky",
        top: 0,
        zIndex: (theme) => theme.zIndex.appBar,
        px: 2,
        py: 1.5,
        border: 1,
        borderColor: "divider",
        bgcolor: "background.paper",
      }}
    >
      {loading ? (
        <Typography variant="body2" color="text.secondary" aria-busy="true">
          Checking the trading session…
        </Typography>
      ) : error ? (
        <ErrorPanel error={error} onRetry={onRetry} />
      ) : session ? (
        <Stack
          direction="row"
          spacing={2}
          sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}
        >
          <Chip
            label={session.ref}
            color="primary"
            size="small"
            data-testid="session-ref"
            sx={{ fontWeight: 600 }}
          />
          <Typography variant="body2" data-testid="session-opened-by">
            Open {formatShopTime(session.opened_at)} by {session.opened_by}
          </Typography>
          <Typography variant="body2" color="text.secondary" data-testid="session-age">
            open for {session.age_minutes} min
          </Typography>
          <Typography variant="body2" data-testid="session-float">
            float <Money amount={session.opening_float} />
          </Typography>
        </Stack>
      ) : (
        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={1.5}
          sx={{ alignItems: { sm: "center" } }}
        >
          <Box sx={{ flexGrow: 1 }}>
            <Typography variant="subtitle1" component="p" data-testid="no-session">
              No session open
            </Typography>
            <Typography variant="body2" color="text.secondary">
              No trading session is open. Open one to start selling.
            </Typography>
          </Box>
          <Button variant="contained" onClick={() => setDialogOpen(true)}>
            Open session
          </Button>
        </Stack>
      )}

      <OpenSessionDialog open={dialogOpen} onClose={() => setDialogOpen(false)} />
    </Paper>
  );
}

function OpenSessionDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const queryClient = useQueryClient();
  // The prefill is read only while the dialog is on screen — a float is not needed to sell, and
  // the close register's read is not something the till polls (close spec §3).
  const suggested = useResourceQuery("suggestedFloat", fetchSuggestedFloat, undefined, {
    enabled: open,
  });
  const [value, setValue] = useState("");
  const [edited, setEdited] = useState(false);

  useEffect(() => {
    if (open) {
      setValue("");
      setEdited(false);
    }
  }, [open]);

  useEffect(() => {
    const prefill = suggested.data?.suggested_float;
    if (open && !edited && prefill !== undefined) {
      setValue(prefill);
    }
  }, [open, edited, suggested.data]);

  const mutation = useMutation({
    mutationFn: (openingFloat: string) => openSession(openingFloat),
    onSuccess: (result) => {
      // Seed the bar with the session this call opened, so the till becomes usable immediately
      // instead of waiting for a refetch.
      queryClient.setQueryData(resourceKey("tradingSession"), { session: result.session });
      onClose();
    },
  });

  const presented = mutation.error ? presentApiError(mutation.error) : null;
  const floatField = presented ? inputErrorProps(presented, "opening_float") : { error: false };

  function submit() {
    if (!mutation.isPending) {
      mutation.mutate(value);
    }
  }

  return (
    <Dialog
      open={open}
      onClose={() => {
        if (!mutation.isPending) {
          onClose();
        }
      }}
      fullWidth
      maxWidth="xs"
      aria-labelledby="open-session-title"
    >
      <DialogTitle id="open-session-title">Open trading session</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Alert severity="info">
            The opening float is the cash already in the drawer. The close register reconciles
            against this figure.
          </Alert>
          {suggested.error ? (
            <ErrorPanel error={suggested.error} onRetry={() => void suggested.refetch()} />
          ) : null}
          <TextField
            id="opening-float"
            label="Opening float"
            name="opening_float"
            inputMode="decimal"
            value={value}
            autoFocus
            onChange={(event) => {
              setEdited(true);
              setValue(event.target.value);
            }}
            error={floatField.error}
            helperText={
              floatField.helperText ??
              "Prefilled from the last close's kept float; edit to match the drawer."
            }
          />
          {presented && presented.surface !== "fields" ? (
            <ErrorPanel
              error={mutation.error}
              onRetry={submit}
              onRefresh={() => {
                // A conflict means another device opened a session first: re-read the bar and
                // leave the dialog, because the answer is behind it (frontend.md §4, row 409).
                void queryClient.invalidateQueries({ queryKey: resourceKey("tradingSession") });
                onClose();
              }}
            />
          ) : null}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={mutation.isPending}>
          Cancel
        </Button>
        <Button variant="contained" onClick={submit} disabled={mutation.isPending}>
          Open session
        </Button>
      </DialogActions>
    </Dialog>
  );
}
