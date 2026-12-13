/**
 * The Interface tab (app-settings PRD §5, §9; spec §5).
 *
 * The shop's theme default and the one shop-wide shortcut map. Only the documented actions are
 * listed (the server sends every bindable one), each has at most one combination, an empty field
 * means "unbound", and a duplicate or browser-reserved combination is refused by the API with
 * the conflicting action named — the screen prints that sentence and keeps the operator's input.
 *
 * Saving a theme applies it to this device at once through the shell's theme provider, which
 * remembers the choice locally: the default is for devices that have not chosen, and an explicit
 * device choice always wins (PRD §5).
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import FormControlLabel from "@mui/material/FormControlLabel";
import Paper from "@mui/material/Paper";
import Radio from "@mui/material/Radio";
import RadioGroup from "@mui/material/RadioGroup";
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
import { presentApiError } from "../api/errors";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useThemeMode } from "../theme/ThemeModeProvider";
import {
  fetchInterface,
  resetShortcuts,
  updateInterface,
  type InterfaceSettings,
  type ShortcutRow,
} from "./api";
import { useDirtyReport } from "./useTabEdits";

type Mode = "LIGHT" | "DARK";

export function InterfaceTab({ onDirtyChange }: { onDirtyChange: (dirty: boolean) => void }) {
  const queryClient = useQueryClient();
  const { setMode } = useThemeMode();
  const settings = useResourceQuery("settingsInterface", fetchInterface);
  const record = settings.data ?? null;

  const [theme, setTheme] = useState<Mode | null>(null);
  const [combos, setCombos] = useState<Record<string, string>>({});
  const [savedNote, setSavedNote] = useState<string | null>(null);

  const currentTheme: Mode | null = record === null ? null : (theme ?? record.theme_default);
  const shortcutDraft: ShortcutRow[] = record === null ? [] : record.shortcuts;
  const editedAction = Object.keys(combos)[0];
  const dirty =
    record !== null &&
    ((theme !== null && theme !== record.theme_default) || editedAction !== undefined);
  useDirtyReport(dirty, onDirtyChange);

  const save = useMutation({
    mutationFn: () => {
      if (record === null) {
        throw new Error("no record");
      }
      const shortcuts = Object.entries(combos).map(([action, combo]) => ({ action, combo }));
      return updateInterface(
        {
          ...(theme !== null && theme !== record.theme_default ? { theme_default: theme } : {}),
          ...(shortcuts.length > 0 ? { shortcuts } : {}),
        },
        record.version,
      );
    },
    onSuccess: (saved) => {
      setCombos({});
      setTheme(saved.theme_default);
      setMode(saved.theme_default === "DARK" ? "dark" : "light");
      setSavedNote("Interface settings saved.");
      void invalidateResources(queryClient, "settingsInterface");
    },
  });

  const reset = useMutation({
    mutationFn: (action?: string) => resetShortcuts(action),
    onSuccess: (saved, action) => {
      setCombos({});
      setTheme(saved.theme_default);
      setSavedNote(action === undefined ? "All shortcuts reset to their defaults." : "Shortcut reset.");
      void invalidateResources(queryClient, "settingsInterface");
    },
  });

  const presented = save.error
    ? presentApiError(save.error)
    : reset.error
      ? presentApiError(reset.error)
      : null;
  const fieldErrors = presented?.surface === "fields" ? presented.fields : {};
  const generalError =
    presented !== null && presented.surface !== "login" && presented.surface !== "fields"
      ? presented.message
      : null;

  if (record === null) {
    return settings.isPending ? (
      <Paper sx={{ p: 2 }}>
        <Skeleton height={240} />
      </Paper>
    ) : (
      <ErrorPanel error={settings.error} onRetry={() => void settings.refetch()} />
    );
  }

  return (
    <Paper sx={{ p: 2 }} data-testid="settings-tab-interface">
      <Stack spacing={2}>
        <Stack spacing={0.5}>
          <Typography variant="h6" component="h2">
            Interface
          </Typography>
          <Typography variant="body2" color="text.secondary">
            The shop&apos;s theme default and the keyboard map the till uses. A device that has
            chosen its own theme keeps it.
          </Typography>
        </Stack>

        {generalError !== null ? (
          <Alert severity="error" role="alert">
            {generalError}
          </Alert>
        ) : null}
        {presented?.surface === "fields" && Object.keys(fieldErrors).length > 0 ? (
          <Alert severity="error" role="alert">
            {fieldErrors.shortcuts ?? Object.values(fieldErrors)[0]}
          </Alert>
        ) : null}
        {savedNote !== null ? (
          <Alert severity="success" role="status" data-testid="settings-interface-saved">
            {savedNote}
          </Alert>
        ) : null}

        <Typography variant="subtitle2">Theme default</Typography>
        <RadioGroup
          row
          value={currentTheme ?? "LIGHT"}
          onChange={(event) => {
            setTheme(event.target.value as Mode);
            setSavedNote(null);
          }}
          data-testid="settings-interface-theme"
        >
          <FormControlLabel value="LIGHT" control={<Radio />} label="Light" />
          <FormControlLabel value="DARK" control={<Radio />} label="Dark" />
        </RadioGroup>
        <Typography variant="body2" color="text.secondary">
          Applies to new accounts and to any device that has not chosen. Saving it also applies it
          here and remembers it on this device.
        </Typography>

        <Typography variant="subtitle2">Keyboard shortcuts</Typography>
        <Table size="small" aria-label="Keyboard shortcuts">
          <TableHead>
            <TableRow>
              <TableCell>Action</TableCell>
              <TableCell>Shortcut</TableCell>
              <TableCell align="right">Default</TableCell>
              <TableCell align="right">Reset</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {shortcutDraft.map((row) => {
              const value = combos[row.action] ?? row.combo;
              return (
                <TableRow key={row.action} data-testid={`settings-shortcut-${row.action}`}>
                  <TableCell>{row.label}</TableCell>
                  <TableCell>
                    <TextField
                      size="small"
                      value={value}
                      placeholder="Unbound"
                      onChange={(event) => {
                        setCombos({ ...combos, [row.action]: event.target.value });
                        setSavedNote(null);
                      }}
                      error={fieldErrors[`shortcut.${row.action}`] !== undefined}
                      helperText={fieldErrors[`shortcut.${row.action}`]}
                      slotProps={{ htmlInput: { "aria-label": `${row.label} shortcut` } }}
                      data-testid={`settings-shortcut-input-${row.action}`}
                    />
                    {value === "" ? (
                      <Typography variant="caption" color="text.secondary">
                        Unbound — the till&apos;s help overlay says so.
                      </Typography>
                    ) : null}
                  </TableCell>
                  <TableCell align="right">{row.default}</TableCell>
                  <TableCell align="right">
                    <Button
                      size="small"
                      disabled={row.is_default && value === row.combo}
                      onClick={() => reset.mutate(row.action)}
                      data-testid={`settings-shortcut-reset-${row.action}`}
                    >
                      Reset
                    </Button>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>

        <Stack direction="row" spacing={1}>
          <Button
            variant="contained"
            onClick={() => save.mutate()}
            disabled={!dirty || save.isPending}
            data-testid="settings-interface-save"
          >
            Save
          </Button>
          <Button
            onClick={() => reset.mutate(undefined)}
            disabled={reset.isPending}
            data-testid="settings-interface-reset-all"
          >
            Reset all
          </Button>
        </Stack>
      </Stack>
    </Paper>
  );
}

/** The interface payload's theme values are the API's uppercase words (spec §1). */
export function themeModeFor(value: InterfaceSettings["theme_default"]): "light" | "dark" {
  return value === "DARK" ? "dark" : "light";
}
