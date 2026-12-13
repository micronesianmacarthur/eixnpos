/**
 * The credit profile card (customers PRD §6.2): enabled state, limit, current balance, available
 * credit and the On Account eligibility hint. Every figure is the server's; "—" is what a
 * disabled profile prints (PRD §5, §6.2). Cashiers read this card like everyone else.
 */

import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import type { ReactNode } from "react";

import { Money } from "../money/Money";
import type { CustomerDetail } from "./api";
import { onAccountEligible } from "./customerRules";

export function CreditPanel({ customer }: { customer: CustomerDetail }) {
  const eligible = onAccountEligible(customer);
  return (
    <Card data-testid="credit-panel">
      <CardContent>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center", mb: 2 }}>
          <Typography variant="h6" component="h2">
            Credit profile
          </Typography>
          <Chip
            size="small"
            label={customer.credit_enabled ? "Enabled" : "Disabled"}
            color={customer.credit_enabled ? "success" : "default"}
            data-testid="credit-state"
          />
          <Chip
            size="small"
            label={eligible ? "On Account available" : "On Account unavailable"}
            color={eligible ? "info" : "default"}
            data-testid="credit-eligibility"
          />
        </Stack>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={4}>
          <Figure
            label="Credit limit"
            value={
              customer.credit_enabled ? <Money amount={customer.credit_limit} /> : "—"
            }
            testId="credit-limit"
          />
          <Figure
            label="Balance"
            value={
              customer.credit_enabled ? <Money amount={customer.credit_balance} /> : "—"
            }
            testId="credit-balance"
          />
          <Figure
            label="Available credit"
            value={
              customer.credit_enabled ? <Money amount={customer.available_credit} /> : "—"
            }
            testId="credit-available"
          />
        </Stack>
      </CardContent>
    </Card>
  );
}

function Figure({
  label,
  value,
  testId,
}: {
  label: string;
  value: ReactNode;
  testId: string;
}) {
  return (
    <Stack spacing={0.5}>
      <Typography variant="caption" color="text.secondary">
        {label}
      </Typography>
      <Typography variant="h6" data-testid={testId}>
        {value}
      </Typography>
    </Stack>
  );
}
