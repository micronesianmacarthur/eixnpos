/**
 * The moment a cash sale hands back change (sales PRD §7; sales spec §7).
 *
 * Every completed sale that took cash stops here before its receipt — including when the change is
 * `0.00`, because "hand back nothing" is still the instant the drawer is checked. The figure is the
 * receipt's own `change_due`, passed in by the till: this dialog states what the server recorded
 * and never recomputes it from the operator's typing (frontend.md §5).
 *
 * Deliberately dumb: the caller owns the open state and the navigation, so closing is simply
 * `onClose`. `Done` takes focus the moment the dialog opens, which is what makes `Enter` dismiss it
 * natively; `Esc` closes it too, and a click on the backdrop does not, because dismissing by
 * accident would skip the one acknowledgement the dialog exists for.
 */

import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Typography from "@mui/material/Typography";

import { Money } from "../money/Money";

export function ChangeDueDialog({
  open,
  changeDue,
  onClose,
}: {
  open: boolean;
  /** The receipt's `change_due`, as the server recorded it. */
  changeDue: string;
  onClose: () => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={(_event, reason) => {
        if (reason !== "backdropClick") {
          onClose();
        }
      }}
      maxWidth="xs"
      fullWidth
      aria-labelledby="change-due-title"
    >
      <DialogTitle id="change-due-title">Change due</DialogTitle>
      <DialogContent>
        <Typography
          variant="h2"
          component="p"
          data-testid="change-due-amount"
          // 4rem = 64px: four figures still fit, and it reads across a counter without shouting.
          sx={{
            fontSize: "4rem",
            lineHeight: 1.05,
            fontWeight: 700,
            fontVariantNumeric: "tabular-nums",
            textAlign: "center",
          }}
        >
          <Money amount={changeDue} />
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button autoFocus variant="contained" onClick={onClose}>
          Done
        </Button>
      </DialogActions>
    </Dialog>
  );
}
