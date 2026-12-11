/**
 * F4's tender panel (PRD §6; §11's "F4 Open tender panel").
 *
 * One row per method, and the amount due after every line: cash may over-tender and its change is
 * live, card is v1's recorded stub (the amount only), cheque is the manager's to take, and On
 * Account needs the attached customer with available credit — the balance and the available figure
 * are shown inline, not left to the operator to remember (PRD §5, §6.1, §6.2).
 *
 * The panel shows hints; completion posts the split and the server's `422 tender_mismatch` is the
 * control (frontend.md §5). The on-account ceiling is the customer's own available credit, which is
 * the same hard ceiling `customers.services.charge_account` applies under its row lock.
 */

import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";

import { Money, useMoney } from "../money/Money";
import type { CustomerHit, TenderMethod } from "./api";
import {
  onAccountIssue,
  settleTenders,
  TENDER_LABELS,
  TENDER_METHODS,
  type TenderInputs,
} from "./tender";

export function TenderPanel({
  open,
  total,
  inputs,
  customer,
  canTakeCheque,
  error,
  completing,
  onChange,
  onComplete,
  onClose,
}: {
  open: boolean;
  /** The cart's hinted total — the figure the split has to settle (a display hint, PRD §6.2). */
  total: string;
  inputs: TenderInputs;
  customer: CustomerHit | null;
  /** `MANAGER`/`ADMIN`: a cheque is not a cashier's to take (PRD §6.1, users PRD §2.1). */
  canTakeCheque: boolean;
  /** The server's refusal, when it names the tenders rather than one field. */
  error: string | null;
  completing: boolean;
  onChange: (method: TenderMethod, value: string) => void;
  onComplete: () => void;
  onClose: () => void;
}) {
  const { format } = useMoney();
  const settlement = settleTenders(total, inputs);
  const creditIssue = onAccountIssue(inputs, customer);
  const creditExceeded = creditIssue === "over_credit";
  const canComplete = settlement.complete && !creditExceeded;

  function creditHint(): string {
    if (customer === null) {
      return "On Account needs a customer attached — press F2 to choose one.";
    }
    if (!customer.credit_enabled) {
      return `${customer.name} has no credit account.`;
    }
    if (format === null) {
      return `${customer.name} — credit account`;
    }
    return `${customer.name} — balance ${format(customer.credit_balance)}, ${format(
      customer.available_credit,
    )} available`;
  }

  function onAccountError(): string | undefined {
    if (creditIssue === "over_credit" && format !== null) {
      return `Only ${format(customer?.available_credit ?? "0.00")} of credit is available.`;
    }
    return undefined;
  }

  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth aria-labelledby="tender-title">
      <DialogTitle id="tender-title">Tenders</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2" color="text.secondary">
            Split the payment by method. Cash may be more than the sale needs — the change is what
            you hand back. Only cash carries change.
          </Typography>

          <Table size="small" aria-label="Tenders">
            <TableHead>
              <TableRow>
                <TableCell>Method</TableCell>
                <TableCell align="right">Amount</TableCell>
                <TableCell>Notes</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {TENDER_METHODS.map((method) => {
                const disabled =
                  (method === "CHEQUE" && !canTakeCheque) ||
                  (method === "ON_ACCOUNT" && customer !== null && !customer.credit_enabled);
                return (
                  <TableRow key={method} data-testid={`tender-row-${method}`}>
                    <TableCell>
                      <Typography variant="body2">{TENDER_LABELS[method]}</Typography>
                    </TableCell>
                    <TableCell align="right">
                      <TextField
                        id={`tender-${method}`}
                        name={`tender-${method}`}
                        size="small"
                        variant="standard"
                        inputMode="decimal"
                        value={inputs[method]}
                        disabled={disabled}
                        onChange={(event) => onChange(method, event.target.value)}
                        error={
                          settlement.invalid.includes(method) ||
                          (method === "ON_ACCOUNT" && creditExceeded)
                        }
                        slotProps={{
                          htmlInput: {
                            inputMode: "decimal",
                            "aria-label": `${TENDER_LABELS[method]} amount`,
                          },
                        }}
                        sx={{ width: 120 }}
                      />
                      {settlement.invalid.includes(method) ? (
                        <Typography variant="caption" color="error" component="p">
                          Enter an amount like 20.00.
                        </Typography>
                      ) : null}
                      {method === "ON_ACCOUNT" ? (
                        <Typography variant="caption" color="error" component="p">
                          {onAccountError()}
                        </Typography>
                      ) : null}
                    </TableCell>
                    <TableCell>
                      <Typography variant="caption" color="text.secondary" component="p">
                        {method === "CASH"
                          ? "May over-tender; change due updates live."
                          : method === "CARD"
                            ? "Recorded only — the v1 card stub."
                            : method === "CHEQUE"
                              ? canTakeCheque
                                ? "Taken by a manager or an admin."
                                : "A cheque is a manager's or admin's to take."
                              : creditHint()}
                      </Typography>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>

          {settlement.nonCashExceeds ? (
            <Typography variant="body2" color="error" role="alert">
              Card, cheque and On Account together are more than the sale. Only cash may
              over-tender.
            </Typography>
          ) : null}
          {error ? (
            <Typography variant="body2" color="error" role="alert" data-testid="tender-error">
              {error}
            </Typography>
          ) : null}

          <Stack direction="row" spacing={4} sx={{ justifyContent: "flex-end" }}>
            <Stack>
              <Typography variant="body2" color="text.secondary">
                Amount due
              </Typography>
              <Typography variant="h5" component="p" data-testid="tender-due">
                <Money amount={settlement.amountDue} />
              </Typography>
            </Stack>
            <Stack>
              <Typography variant="body2" color="text.secondary">
                Change due
              </Typography>
              <Typography variant="h5" component="p" data-testid="tender-change">
                <Money amount={settlement.changeDue} />
              </Typography>
            </Stack>
          </Stack>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Back to cart</Button>
        <Button variant="contained" onClick={onComplete} disabled={!canComplete || completing}>
          Complete sale (Ctrl+Enter)
        </Button>
      </DialogActions>
    </Dialog>
  );
}
