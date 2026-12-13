/**
 * Fixtures for the customers screens' tests, shaped exactly as `customers.serializers` and the
 * sales manager's purchase read emit them. Money is a 2dp string, every timestamp carries the shop
 * offset, and the owner panel's totals are the service's aggregates — strings, not sums computed
 * here.
 */

import type { Page } from "../api/page";
import type {
  ActivityRow,
  CustomerAuditEntry,
  CustomerDetail,
  CustomerRow,
  Defaults,
  OwnerPanel,
  PaymentRow,
  PurchaseRow,
} from "../customers/api";

export function page<T>(rows: T[], overrides: Partial<Page<T>> = {}): Page<T> {
  const count = overrides.count ?? rows.length;
  const pageSize = overrides.page_size ?? 25;
  return {
    count,
    page: overrides.page ?? 1,
    page_size: pageSize,
    pages: overrides.pages ?? Math.max(Math.ceil(count / pageSize), 1),
    results: rows,
  };
}

/** The single owner account: flagged, credit enabled, carrying a charge balance. */
export const OWNER: CustomerRow = {
  id: 1,
  name: "ADA OWNER",
  email: "ADA@EXAMPLE.COM",
  phone: "555-0111",
  credit_enabled: true,
  credit_limit: "1000.00",
  credit_balance: "250.00",
  available_credit: "750.00",
  is_owner: true,
  is_active: true,
  status: "ACTIVE",
  version: 4,
};

/** A credit customer with a balance — the archive refusal and the payment path. */
export const DEBTOR: CustomerRow = {
  id: 2,
  name: "BOB DEBTOR",
  email: null,
  phone: "555-0122",
  credit_enabled: true,
  credit_limit: "200.00",
  credit_balance: "30.00",
  available_credit: "170.00",
  is_owner: false,
  is_active: true,
  status: "ACTIVE",
  version: 2,
};

/** A customer with no credit profile: the credit columns print "—". */
export const PLAIN: CustomerRow = {
  id: 3,
  name: "CARA WALKIN",
  email: null,
  phone: null,
  credit_enabled: false,
  credit_limit: "0.00",
  credit_balance: "0.00",
  available_credit: "0.00",
  is_owner: false,
  is_active: true,
  status: "ACTIVE",
  version: 1,
};

/** An archived customer with a zero balance — restore is the only action. */
export const ARCHIVED: CustomerRow = {
  id: 6,
  name: "DAN RETIRED",
  email: null,
  phone: null,
  credit_enabled: false,
  credit_limit: "0.00",
  credit_balance: "0.00",
  available_credit: "0.00",
  is_owner: false,
  is_active: false,
  status: "ARCHIVED",
  version: 7,
};

export const CUSTOMER_PAGE = page([OWNER, DEBTOR, PLAIN]);

export function customerDetail(overrides: Partial<CustomerDetail> = {}): CustomerDetail {
  return {
    ...DEBTOR,
    address: "9 MARKET STREET",
    initial_balance_set_at: null,
    created_at: "2026-11-02T08:00:00+11:00",
    updated_at: "2026-12-09T14:00:00+11:00",
    duplicate_warning: null,
    ...overrides,
  };
}

export const OWNER_DETAIL = customerDetail({ ...OWNER });
export const DEBTOR_DETAIL = customerDetail();
export const PLAIN_DETAIL = customerDetail({ ...PLAIN });
export const ARCHIVED_DETAIL = customerDetail({ ...ARCHIVED });

/** An immutable payment receipt: the `PAY-` reference and the balance it left (§4.4). */
export const PAYMENT: PaymentRow = {
  id: 9,
  number: 7,
  reference: "PAY-000007",
  customer_id: 2,
  customer_name: "BOB DEBTOR",
  amount: "20.00",
  method: "CASH",
  note: "PART PAYMENT",
  operator_id: 3,
  operator_name: "Carl Cashier",
  at: "2026-12-11T10:15:00+11:00",
  balance_after: "10.00",
};

export const PAYMENT_PAGE = page([PAYMENT]);

/** Two ledger rows carrying their stored balance-after: a charge and a payment. */
export const ACTIVITY: ActivityRow[] = [
  {
    id: 52,
    at: "2026-12-11T10:15:00+11:00",
    kind: "PAYMENT",
    amount: "20.00",
    direction: "CREDIT",
    balance_after: "10.00",
    running_balance: "10.00",
    reference: "PAY-000007",
    payment_id: 9,
    payment_reference: "PAY-000007",
    sale_id: null,
  },
  {
    id: 51,
    at: "2026-12-10T16:40:00+11:00",
    kind: "CHARGE",
    amount: "30.00",
    direction: "DEBIT",
    balance_after: "30.00",
    running_balance: "30.00",
    reference: "000123",
    payment_id: null,
    payment_reference: null,
    sale_id: 88,
  },
];

export const ACTIVITY_PAGE = page(ACTIVITY);

/** The owner panel: one contribution with a remainder and one settlement against it. */
export const OWNER_PANEL: OwnerPanel = {
  customer: OWNER_DETAIL,
  owner_charge_balance: "250.00",
  unapplied_contribution_total: "120.00",
  contributions: [
    {
      id: 5,
      reference: "CONTRIB-000005",
      amount: "200.00",
      remaining: "120.00",
      at: "2026-12-05T09:00:00+11:00",
      receiving_id: 71,
      receiving_reference: "INV-77",
      supplier_name: "ACME SUPPLY",
      operator_id: 2,
      operator_name: "Mary Manager",
    },
  ],
  settlements: [
    {
      id: 3,
      contribution_id: 5,
      contribution_reference: "CONTRIB-000005",
      amount: "80.00",
      operator_id: 2,
      operator_name: "Mary Manager",
      at: "2026-12-06T09:00:00+11:00",
    },
  ],
};

export const CUSTOMER_AUDIT: CustomerAuditEntry = {
  id: 301,
  at: "2026-12-09T14:00:00+11:00",
  actor_id: 2,
  actor_name: "Mary Manager",
  action: "updated",
  field: "credit_limit",
  old_value: "150.00",
  new_value: "200.00",
  reason: "LIMIT REVIEW",
};

export const CUSTOMER_AUDIT_PAGE = page([CUSTOMER_AUDIT]);

/** One completed sale on the customer's purchase history (the sales manager's read). */
export const PURCHASE: PurchaseRow = {
  number: "000123",
  occurred_at: "2026-12-10T16:40:00+11:00",
  session: { ref: "S-000012", state: "POSTED" },
  cashier: "Carl Cashier",
  line_count: 3,
  total: "125.50",
  payments: ["CASH", "ON ACCOUNT"],
  state: "COMPLETED",
  returned_value: "0.00",
};

/** A second sale, paid one way — the row whose tenders column prints a single label. */
export const PURCHASE_SINGLE_TENDER: PurchaseRow = {
  number: "000124",
  occurred_at: "2026-12-11T09:15:00+11:00",
  session: { ref: "S-000013", state: "OPEN" },
  cashier: "Mary Manager",
  line_count: 1,
  total: "18.00",
  payments: ["CARD"],
  state: "COMPLETED",
  returned_value: "0.00",
};

export const PURCHASE_PAGE = page([PURCHASE]);

/** Both rows on one page: the split tender and the single tender side by side. */
export const PURCHASE_PAGE_MIXED = page([PURCHASE, PURCHASE_SINGLE_TENDER]);

/** App Settings' Defaults tab: what the New customer form prefills a limit from (§2.2). */
export const DEFAULTS: Defaults = {
  default_margin: "35.00",
  default_credit_limit: "100.00",
  version: 1,
};
