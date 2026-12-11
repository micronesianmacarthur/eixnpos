/**
 * F2's customer picker (PRD §5; PRD §7, customers §7).
 *
 * A modal rather than a dropdown so the cart stays compact. It searches by name only
 * (`GET /api/customers/search?q=`) and each hit carries the credit figures the till needs to say
 * whether On Account is even possible — the screen shows the hint, it does not decide eligibility.
 * Walk-in is the implicit default: choosing it is choosing to attach no customer at all, and the
 * attach can be undone at any point before completion.
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import List from "@mui/material/List";
import ListItemButton from "@mui/material/ListItemButton";
import ListItemText from "@mui/material/ListItemText";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { useState } from "react";

import { ErrorPanel } from "../api/ErrorPanel";
import { useResourceQuery } from "../api/query";
import { UppercaseTextField } from "../input/UppercaseTextField";
import { Money } from "../money/Money";
import { searchCustomers, type CustomerHit } from "./api";
import { useDebouncedValue } from "./useDebouncedValue";

export function CustomerDialog({
  open,
  onClose,
  onAttach,
}: {
  open: boolean;
  onClose: () => void;
  onAttach: (customer: CustomerHit | null) => void;
}) {
  const [term, setTerm] = useState("");
  const query = term.trim();
  const debounced = useDebouncedValue(query);
  const results = useResourceQuery(
    "customers",
    () => searchCustomers(debounced),
    { q: debounced },
    { enabled: open && debounced !== "" },
  );
  const hits = results.data ?? [];

  function choose(customer: CustomerHit | null) {
    onAttach(customer);
    setTerm("");
    onClose();
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      fullWidth
      maxWidth="sm"
      aria-labelledby="customer-dialog-title"
    >
      <DialogTitle id="customer-dialog-title">Attach a customer</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2" color="text.secondary">
            Walk-in is the default. Attaching a customer is optional for cash, card and cheque, and
            it is what an On Account tender needs.
          </Typography>
          <UppercaseTextField
            name="customer-search"
            label="Search customers"
            placeholder="Name"
            value={term}
            onValueChange={setTerm}
            autoFocus
            fullWidth
            size="small"
          />

          {query !== "" ? (
            <Box>
              {results.isPending ? (
                <Typography variant="body2" color="text.secondary" aria-busy="true">
                  Searching…
                </Typography>
              ) : results.error ? (
                <ErrorPanel error={results.error} onRetry={() => void results.refetch()} />
              ) : hits.length === 0 ? (
                <Typography variant="body2" color="text.secondary">
                  No customers match.
                </Typography>
              ) : (
                <List dense aria-label="Customer results" data-testid="customer-results">
                  {hits.map((hit) => (
                    <ListItemButton
                      key={hit.id}
                      onClick={() => choose(hit)}
                      data-testid={`customer-hit-${hit.id}`}
                    >
                      <ListItemText
                        primary={hit.name}
                        secondary={hit.contact ?? "No contact recorded"}
                      />
                      <Typography variant="body2" color="text.secondary">
                        {hit.credit_enabled ? (
                          <>
                            Credit: <Money amount={hit.credit_balance} /> balance,{" "}
                            <Money amount={hit.available_credit} /> available
                          </>
                        ) : (
                          "No credit account"
                        )}
                      </Typography>
                    </ListItemButton>
                  ))}
                </List>
              )}
            </Box>
          ) : (
            <Alert severity="info">Type a name to search, or keep this sale as Walk-in.</Alert>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="outlined" onClick={() => choose(null)}>
          Walk-in
        </Button>
      </DialogActions>
    </Dialog>
  );
}
