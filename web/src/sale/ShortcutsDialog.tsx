/**
 * The `?` overlay: the keyboard map this screen implements, in PRD §11's words (and only the
 * shortcuts this card owns — F4 and the reversal modes arrive with their own cards).
 */

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";

const SHORTCUTS: readonly { keys: string; action: string }[] = [
  { keys: "F1", action: "Focus product search" },
  { keys: "F2", action: "Open the customer search" },
  {
    keys: "F3",
    action: "Focus the cart's first line, selecting its quantity so typing replaces it",
  },
  { keys: "F4", action: "Open the tender panel" },
  {
    keys: "F5",
    action: "Focus cash received — a dialog that is open keeps the focus it has",
  },
  { keys: "Enter", action: "Add the focused result, or confirm a quantity edit" },
  { keys: "Delete", action: "Remove the focused line (with confirmation)" },
  {
    keys: "Ctrl+Enter",
    action: "Complete the sale, or post the reversal in void or return mode",
  },
  {
    keys: "Esc",
    action:
      "Close the dialog, cancel the edit, or leave void or return mode (with confirmation)",
  },
  { keys: "?", action: "Show this help" },
];

export function ShortcutsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth aria-labelledby="shortcuts-title">
      <DialogTitle id="shortcuts-title">Keyboard shortcuts</DialogTitle>
      <DialogContent>
        <Stack spacing={1}>
          {SHORTCUTS.map((shortcut) => (
            <Stack key={shortcut.keys} direction="row" spacing={2}>
              <Box sx={{ minWidth: 100 }}>
                <Typography variant="body2" sx={{ fontWeight: 600 }}>
                  {shortcut.keys}
                </Typography>
              </Box>
              <Typography variant="body2">{shortcut.action}</Typography>
            </Stack>
          ))}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}
