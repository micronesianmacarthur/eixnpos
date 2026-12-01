import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react';
import { apiFetch, ApiError } from './api';
import { useAuth } from './authContext';
import {
  DEFAULT_ON_ACCOUNT_LIMIT,
  formatOnAccountLimit,
  onAccountLimitFromSettings,
} from './customerSettings';
import { formatDateTime } from './datetime';
import { hasAdminRole, hasManagerRole } from './roles';
import './CustomersPage.css';

interface Customer {
  id: number;
  name: string;
  phone: string;
  balance: string;
  allow_on_account_charge: boolean;
  on_account_limit: string;
  notes: string;
  created_at: string;
  updated_at: string;
}

interface SaleTransaction {
  id: number;
  number: number;
  total: string;
  status: string;
  created_at: string;
}

interface PayOnAccountTransaction {
  id: number;
  customer: number;
  amount: string;
  note: string;
  created_at: string;
}

interface CustomerTransactions {
  sales: SaleTransaction[];
  pay_on_account: PayOnAccountTransaction[];
}

interface CustomerForm {
  name: string;
  phone: string;
  allow_on_account_charge: boolean;
  on_account_limit: string;
  notes: string;
}

interface TransactionRow {
  key: string;
  created_at: string;
  type: 'Sale' | 'Payment';
  reference: string;
  amount: number;
  status: string;
}

const EMPTY_FORM: CustomerForm = {
  name: '',
  phone: '',
  allow_on_account_charge: false,
  on_account_limit: '',
  notes: '',
};

const currency = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
});

function toNumber(value: string | number | null | undefined): number {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) ? parsed : 0;
}

function formatMoney(value: string | number): string {
  return currency.format(toNumber(value));
}

function normalizeList(
  data: Customer[] | { results: Customer[] },
): Customer[] {
  return Array.isArray(data) ? data : data.results;
}

function CustomersPage() {
  const { me } = useAuth();
  // Mirrors the backend permission gates (customers/views.py): creating and
  // updating a customer — including the Allow On Account Charge toggle and On
  // Account Limit — is manager-tier, while deleting stays admin-tier. The
  // server remains authoritative; these flags only decide what the UI shows.
  const canManageCustomers = hasManagerRole(me?.user.role);
  const canDeleteCustomers = hasAdminRole(me?.user.role);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState('');
  const [search, setSearch] = useState('');

  const [txnData, setTxnData] = useState<{
    customerId: number;
    data: CustomerTransactions;
  } | null>(null);
  const [txnError, setTxnError] = useState<{
    customerId: number;
    message: string;
  } | null>(null);
  const [txnVersion, setTxnVersion] = useState(0);

  const [formMode, setFormMode] = useState<'closed' | 'create' | 'edit'>(
    'closed',
  );
  const [form, setForm] = useState<CustomerForm>(EMPTY_FORM);
  const [formError, setFormError] = useState('');
  const [formSaving, setFormSaving] = useState(false);
  // The On Account Limit on a NEW customer starts from the store-wide default.
  // The fetch only fills the field once Allow On Account Charge is on, so the
  // disabled field never shows a default and a user-typed value is never
  // overwritten.
  const [defaultLimitStatus, setDefaultLimitStatus] = useState<
    'idle' | 'loading' | 'loaded' | 'failed'
  >('idle');
  const defaultLimitRequest = useRef(0);
  // Latest store-wide default as input text. It is applied to the form only
  // when the user turns Allow On Account Charge on, so the disabled limit field
  // never shows a value the customer is not allowed to use.
  const defaultLimitValue = useRef<string | null>(null);

  const [payOpen, setPayOpen] = useState(false);
  const [payAmount, setPayAmount] = useState('');
  const [payNote, setPayNote] = useState('');
  const [payError, setPayError] = useState('');
  const [paySaving, setPaySaving] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const loadCustomers = useCallback(async (preferredId?: number) => {
    try {
      const data = await apiFetch<Customer[] | { results: Customer[] }>(
        '/api/customers/',
      );
      const list = normalizeList(data);
      setCustomers(list);
      setListError('');
      setSelectedId((current) => {
        const target = preferredId ?? current;
        if (target !== null && list.some((c) => c.id === target)) {
          return target;
        }
        return list[0]?.id ?? null;
      });
    } catch (err) {
      setListError(
        err instanceof ApiError ? err.message : 'Failed to load customers',
      );
    } finally {
      setListLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadCustomers();
  }, [loadCustomers]);

  useEffect(() => {
    if (selectedId === null) {
      return;
    }

    let active = true;

    apiFetch<CustomerTransactions>(
      `/api/customers/${selectedId}/transactions/`,
    )
      .then((data) => {
        if (!active) {
          return;
        }
        setTxnData({ customerId: selectedId, data });
        setTxnError(null);
      })
      .catch((err) => {
        if (!active) {
          return;
        }
        setTxnError({
          customerId: selectedId,
          message:
            err instanceof ApiError
              ? err.message
              : 'Failed to load transactions',
        });
      });

    return () => {
      active = false;
    };
  }, [selectedId, txnVersion]);

  useEffect(() => {
    if (formMode === 'closed' && !payOpen) {
      return;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setFormMode('closed');
        setPayOpen(false);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [formMode, payOpen]);

  const filteredCustomers = useMemo(() => {
    const query = search.trim().toLowerCase();
    if (!query) {
      return customers;
    }
    return customers.filter(
      (customer) =>
        customer.name.toLowerCase().includes(query) ||
        customer.phone.toLowerCase().includes(query),
    );
  }, [customers, search]);

  const selected = useMemo(
    () => customers.find((customer) => customer.id === selectedId) ?? null,
    [customers, selectedId],
  );

  const selectedTransactions =
    txnData && txnData.customerId === selectedId ? txnData.data : null;
  const selectedTxnError =
    txnError && txnError.customerId === selectedId ? txnError.message : '';
  const txnLoading =
    selectedId !== null && !selectedTransactions && !selectedTxnError;

  const balance = selected ? toNumber(selected.balance) : 0;
  const onAccountAllowed = selected?.allow_on_account_charge ?? false;
  const onAccountLimit = selected ? toNumber(selected.on_account_limit) : 0;
  const availableCredit = onAccountAllowed ? onAccountLimit - balance : 0;
  const overLimit =
    selected !== null && onAccountAllowed && balance > onAccountLimit;
  const onAccountUsage =
    onAccountLimit > 0
      ? Math.min(100, Math.max(0, (balance / onAccountLimit) * 100))
      : balance > 0
        ? 100
        : 0;

  const transactionRows = useMemo<TransactionRow[]>(() => {
    if (!selectedTransactions) {
      return [];
    }

    const sales: TransactionRow[] = selectedTransactions.sales.map((sale) => ({
      key: `sale-${sale.id}`,
      created_at: sale.created_at,
      type: 'Sale',
      reference: `Sale #${sale.number}`,
      amount: toNumber(sale.total),
      status: sale.status,
    }));

    const payments: TransactionRow[] =
      selectedTransactions.pay_on_account.map((payment) => ({
        key: `payment-${payment.id}`,
        created_at: payment.created_at,
        type: 'Payment',
        reference: payment.note || 'Pay on account',
        amount: -toNumber(payment.amount),
        status: 'applied',
      }));

    return [...sales, ...payments].sort(
      (a, b) =>
        new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
    );
  }, [selectedTransactions]);

  /** Ignore any default-limit fetch still in flight (form closed or replaced). */
  const cancelDefaultLimitRequest = () => {
    defaultLimitRequest.current += 1;
  };

  /**
   * Read the store-wide On Account Limit and use it as the starting value for
   * the New Customer form. The default is advisory: when it cannot be read the
   * form starts from 0 and stays usable, and the field is left alone if the
   * user already has a value in it.
   */
  const loadDefaultOnAccountLimit = async () => {
    const requestId = defaultLimitRequest.current + 1;
    defaultLimitRequest.current = requestId;
    setDefaultLimitStatus('loading');

    const applyDefault = (value: number) => {
      const text = formatOnAccountLimit(value);
      defaultLimitValue.current = text;
      setForm((current) =>
        current.allow_on_account_charge && current.on_account_limit === ''
          ? { ...current, on_account_limit: text }
          : current,
      );
    };

    try {
      const data = await apiFetch<unknown>('/api/settings/customers/');
      if (defaultLimitRequest.current !== requestId) {
        return;
      }
      applyDefault(onAccountLimitFromSettings(data));
      setDefaultLimitStatus('loaded');
    } catch {
      if (defaultLimitRequest.current !== requestId) {
        return;
      }
      applyDefault(DEFAULT_ON_ACCOUNT_LIMIT);
      setDefaultLimitStatus('failed');
    }
  };

  const openCreate = () => {
    cancelDefaultLimitRequest();
    defaultLimitValue.current = null;
    setForm({ ...EMPTY_FORM });
    setFormError('');
    setFormMode('create');
    void loadDefaultOnAccountLimit();
  };

  const openEdit = (customer: Customer) => {
    cancelDefaultLimitRequest();
    defaultLimitValue.current = null;
    setDefaultLimitStatus('idle');
    setForm({
      name: customer.name,
      phone: customer.phone,
      allow_on_account_charge: customer.allow_on_account_charge,
      // Only show a limit the customer is actually allowed to use; the field is
      // disabled (and cleared) when on-account charging is off.
      on_account_limit: customer.allow_on_account_charge
        ? customer.on_account_limit
        : '',
      notes: customer.notes,
    });
    setFormError('');
    setFormMode('edit');
  };

  const closeForm = () => {
    if (formSaving) {
      return;
    }
    cancelDefaultLimitRequest();
    setDefaultLimitStatus('idle');
    setFormMode('closed');
  };

  /**
   * Toggling on-account charging on enables the limit input and seeds it with a
   * usable value: the customer's existing limit first, then the store-wide
   * default, then 0. Toggling it off disables the input and clears the value so
   * a stale limit is never submitted.
   */
  const handleOnAccountToggle = (checked: boolean) => {
    setForm((current) => {
      if (!checked) {
        return {
          ...current,
          allow_on_account_charge: false,
          on_account_limit: '',
        };
      }

      // While the store default is still loading the field stays empty so the
      // fetched value can seed it without overwriting a user-entered limit.
      const seeded =
        current.on_account_limit ||
        (defaultLimitStatus === 'loading'
          ? ''
          : (defaultLimitValue.current ??
            formatOnAccountLimit(DEFAULT_ON_ACCOUNT_LIMIT)));

      return {
        ...current,
        allow_on_account_charge: true,
        on_account_limit: seeded,
      };
    });
  };

  const handleFormSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    const name = form.name.trim();
    if (!name) {
      setFormError('Name is required.');
      return;
    }

    const allowOnAccountCharge = form.allow_on_account_charge;
    const onAccountLimitText = form.on_account_limit.trim();
    let onAccountLimitValue = 0;

    if (allowOnAccountCharge) {
      if (!onAccountLimitText) {
        setFormError(
          'On Account Limit is required when Allow On Account Charge is on.',
        );
        return;
      }
      const parsedLimit = Number(onAccountLimitText);
      if (!Number.isFinite(parsedLimit)) {
        setFormError('Enter a valid On Account Limit.');
        return;
      }
      if (parsedLimit < 0) {
        setFormError('On Account Limit cannot be negative.');
        return;
      }
      onAccountLimitValue = parsedLimit;
    }

    setFormSaving(true);
    setFormError('');

    const payload = {
      name,
      phone: form.phone.trim(),
      allow_on_account_charge: allowOnAccountCharge,
      // A disabled limit is cleared: the customer keeps no ceiling until a
      // manager turns charging on and enters one.
      on_account_limit: allowOnAccountCharge
        ? String(onAccountLimitValue)
        : formatOnAccountLimit(DEFAULT_ON_ACCOUNT_LIMIT),
      notes: form.notes,
    };

    try {
      let saved: Customer;
      if (formMode === 'create') {
        saved = await apiFetch<Customer>('/api/customers/', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
      } else {
        if (selectedId === null) {
          setFormError('No customer selected.');
          return;
        }
        saved = await apiFetch<Customer>(`/api/customers/${selectedId}/`, {
          method: 'PATCH',
          body: JSON.stringify(payload),
        });
      }

      setFormMode('closed');
      setTxnData(null);
      setTxnVersion((version) => version + 1);
      await loadCustomers(saved.id);
    } catch (err) {
      setFormError(
        err instanceof ApiError ? err.message : 'Failed to save customer',
      );
    } finally {
      setFormSaving(false);
    }
  };

  const handleDelete = async (customer: Customer) => {
    const confirmed = window.confirm(
      `Delete ${customer.name}? This cannot be undone.`,
    );
    if (!confirmed) {
      return;
    }

    setDeleting(true);
    setListError('');
    try {
      await apiFetch(`/api/customers/${customer.id}/`, { method: 'DELETE' });
      setTxnData(null);
      await loadCustomers();
    } catch (err) {
      setListError(
        err instanceof ApiError ? err.message : 'Failed to delete customer',
      );
    } finally {
      setDeleting(false);
    }
  };

  const openPay = (customer: Customer) => {
    const owed = toNumber(customer.balance);
    setPayAmount(owed > 0 ? owed.toFixed(2) : '');
    setPayNote('');
    setPayError('');
    setPayOpen(true);
  };

  const closePay = () => {
    if (paySaving) {
      return;
    }
    setPayOpen(false);
  };

  const handlePaySubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    if (!selected) {
      return;
    }

    const amount = toNumber(payAmount);
    if (amount <= 0) {
      setPayError('Enter an amount greater than zero.');
      return;
    }

    setPaySaving(true);
    setPayError('');

    try {
      const updated = await apiFetch<Customer>(
        `/api/customers/${selected.id}/pay_on_account/`,
        {
          method: 'POST',
          body: JSON.stringify({
            amount: payAmount.trim(),
            note: payNote.trim(),
          }),
        },
      );

      setCustomers((current) =>
        current.map((customer) =>
          customer.id === updated.id ? updated : customer,
        ),
      );
      setPayOpen(false);
      setTxnData(null);
      setTxnVersion((version) => version + 1);
    } catch (err) {
      setPayError(
        err instanceof ApiError ? err.message : 'Failed to record payment',
      );
    } finally {
      setPaySaving(false);
    }
  };

  return (
    <div className="mm-page customers-page">
      <header className="mm-page-header">
        <div>
          <h1 className="mm-page-title">Customers</h1>
          <p className="mm-page-subtitle">
            {customers.length} customer{customers.length === 1 ? '' : 's'} on
            file
          </p>
        </div>
        {canManageCustomers && (
          <button type="button" className="mm-btn mm-btn--primary" onClick={openCreate}>
            + New customer
          </button>
        )}
      </header>

      <div className="customers-layout">
        <aside className="mm-card customer-list-panel">
          <div className="customer-search">
            <input
              type="search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              className="mm-input"
              placeholder="Search by name or phone"
              aria-label="Search customers"
            />
          </div>

          <div className="customer-list" role="listbox" aria-label="Customers">
            {listLoading && (
              <p className="customer-list-message">Loading customers...</p>
            )}
            {listError && (
              <p className="customer-list-message error" role="alert">
                {listError}
              </p>
            )}
            {!listLoading && !listError && filteredCustomers.length === 0 && (
              <p className="customer-list-message">
                {customers.length === 0
                  ? canManageCustomers
                    ? 'No customers yet. Create the first one.'
                    : 'No customers yet.'
                  : 'No customers match your search.'}
              </p>
            )}

            {filteredCustomers.map((customer) => {
              const owed = toNumber(customer.balance);
              return (
                <button
                  key={customer.id}
                  type="button"
                  role="option"
                  aria-selected={customer.id === selectedId}
                  className={`customer-row${customer.id === selectedId ? ' selected' : ''}`}
                  onClick={() => setSelectedId(customer.id)}
                >
                  <span className="customer-row-main">
                    <span className="customer-row-name">{customer.name}</span>
                    <span className="customer-row-phone">
                      {customer.phone || 'No phone'}
                    </span>
                  </span>
                  <span
                    className={`customer-row-balance ${owed > 0 ? 'owed' : 'clear'}`}
                  >
                    {formatMoney(customer.balance)}
                  </span>
                </button>
              );
            })}
          </div>
        </aside>

        <section className="mm-card customer-detail-panel" aria-live="polite">
          {!selected ? (
            <div className="customer-empty">
              <p>Select a customer to view their account.</p>
            </div>
          ) : (
            <>
              <header className="customer-detail-header">
                <div>
                  <h2>{selected.name}</h2>
                  <p className="customer-detail-phone">
                    {selected.phone || 'No phone number'}
                  </p>
                </div>
                {(canManageCustomers || canDeleteCustomers) && (
                  <div className="customer-detail-buttons">
                    {canManageCustomers && (
                      <button
                        type="button"
                        className="mm-btn mm-btn--ghost"
                        onClick={() => openEdit(selected)}
                      >
                        Edit
                      </button>
                    )}
                    {canDeleteCustomers && (
                      <button
                        type="button"
                        className="mm-btn mm-btn--danger"
                        onClick={() => void handleDelete(selected)}
                        disabled={deleting}
                      >
                        {deleting ? 'Deleting...' : 'Delete'}
                      </button>
                    )}
                  </div>
                )}
              </header>

              <div className="customer-stats">
                <div className="customer-stat">
                  <span className="customer-stat-label">Balance owed</span>
                  <span
                    className={`customer-stat-value ${balance > 0 ? 'owed' : 'clear'}`}
                  >
                    {formatMoney(selected.balance)}
                  </span>
                  {balance < 0 && (
                    <span className="customer-stat-note">
                      In credit by {formatMoney(Math.abs(balance))}
                    </span>
                  )}
                </div>

                <div className="customer-stat">
                  <span className="customer-stat-label">On Account Limit</span>
                  <span className="customer-stat-value">
                    {formatMoney(selected.on_account_limit)}
                  </span>
                  <span className="customer-stat-note">
                    {!onAccountAllowed
                      ? 'Charging not enabled'
                      : onAccountLimit === 0
                        ? 'No on-account credit'
                        : `${Math.round(onAccountUsage)}% used`}
                  </span>
                  <span className="credit-meter" aria-hidden="true">
                    <span
                      className={`credit-meter-fill${overLimit ? ' over' : ''}`}
                      style={{ width: `${onAccountUsage}%` }}
                    />
                  </span>
                </div>

                <div className="customer-stat">
                  <span className="customer-stat-label">Available credit</span>
                  <span
                    className={`customer-stat-value ${availableCredit < 0 ? 'owed' : 'clear'}`}
                  >
                    {formatMoney(availableCredit)}
                  </span>
                  <span className="customer-stat-note">
                    {!onAccountAllowed
                      ? 'On-account charging is off'
                      : availableCredit < 0
                        ? 'Over limit'
                        : 'Remaining before limit'}
                  </span>
                </div>
              </div>

              {overLimit && (
                <p className="notice notice-warning" role="status">
                  Over the on-account limit by{' '}
                  {formatMoney(Math.abs(availableCredit))}. A manager must
                  approve any further charge to this account.
                </p>
              )}

              {selected.notes && (
                <div className="customer-notes">
                  <span className="customer-notes-label">Notes</span>
                  <p>{selected.notes}</p>
                </div>
              )}

              <div className="customer-actions">
                <button
                  type="button"
                  className="mm-btn mm-btn--success"
                  onClick={() => openPay(selected)}
                >
                  Pay on account
                </button>
                {/*<button
                  type="button"
                  className="mm-btn mm-btn--primary"
                  onClick={() =>
                    navigate(`/sales?customer=${selected.id}`)
                  }
                >
                  Charge to account
                </button>*/}
              </div>

              <section className="transactions">
                <div className="transactions-heading">
                  <h3>Transactions</h3>
                  {txnLoading && <span className="muted">Loading...</span>}
                </div>

                {selectedTxnError && (
                  <p className="error" role="alert">
                    {selectedTxnError}
                  </p>
                )}

                {!txnLoading &&
                  !selectedTxnError &&
                  transactionRows.length === 0 && (
                    <p className="muted empty-transactions">
                      No transactions for this customer yet.
                    </p>
                  )}

                {transactionRows.length > 0 && (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Date</th>
                          <th>Type</th>
                          <th>Reference</th>
                          <th className="num">Amount</th>
                          <th>Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {transactionRows.map((row) => (
                          <tr key={row.key}>
                            <td>{formatDateTime(row.created_at, me?.business_timezone)}</td>
                            <td>{row.type}</td>
                            <td>{row.reference}</td>
                            <td
                              className={`num ${row.amount < 0 ? 'payment' : 'charge'}`}
                            >
                              {row.amount < 0
                                ? `-${formatMoney(Math.abs(row.amount))}`
                                : formatMoney(row.amount)}
                            </td>
                            <td>
                              <span className={`status status-${row.status}`}>
                                {row.status}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </>
          )}
        </section>
      </div>

      {formMode !== 'closed' && (
        <div
          className="mm-modal-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) {
              closeForm();
            }
          }}
        >
          <div
            className="mm-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="customer-form-title"
          >
            <header className="mm-modal-header">
              <h2 id="customer-form-title">
                {formMode === 'create' ? 'New customer' : 'Edit customer'}
              </h2>
              <button
                type="button"
                className="mm-modal-close"
                aria-label="Close"
                onClick={closeForm}
              >
                &times;
              </button>
            </header>

            <form className="mm-modal-body" onSubmit={handleFormSubmit}>
              {formError && (
                <p className="error" role="alert">
                  {formError}
                </p>
              )}

              <label className="field">
                <span>Name</span>
                <input
                  type="text"
                  value={form.name}
                  onChange={(event) =>
                    setForm((current) => ({
                      ...current,
                      name: event.target.value,
                    }))
                  }
                  required
                  autoFocus
                  maxLength={200}
                />
              </label>

              <label className="field">
                <span>Phone</span>
                <input
                  type="tel"
                  value={form.phone}
                  onChange={(event) =>
                    setForm((current) => ({
                      ...current,
                      phone: event.target.value,
                    }))
                  }
                  maxLength={50}
                  placeholder="Optional"
                />
              </label>

              <div className="customer-on-account">
                <label className="customer-on-account-toggle">
                  <input
                    type="checkbox"
                    checked={form.allow_on_account_charge}
                    onChange={(event) =>
                      handleOnAccountToggle(event.target.checked)
                    }
                    disabled={!canManageCustomers}
                    aria-describedby="customer-on-account-toggle-hint"
                  />
                  <span className="mm-label">Allow On Account Charge</span>
                </label>
                <p className="customer-on-account-hint" id="customer-on-account-toggle-hint">
                  When off, this customer cannot be invoiced on account.
                </p>
              </div>

              <label className="field">
                <span>On Account Limit</span>
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  value={form.on_account_limit}
                  onChange={(event) =>
                    setForm((current) => ({
                      ...current,
                      on_account_limit: event.target.value,
                    }))
                  }
                  disabled={
                    !canManageCustomers ||
                    !form.allow_on_account_charge ||
                    (formMode === 'create' && defaultLimitStatus === 'loading')
                  }
                  required={form.allow_on_account_charge}
                  aria-describedby={
                    formMode === 'create' &&
                    (defaultLimitStatus === 'loading' ||
                      defaultLimitStatus === 'failed')
                      ? 'customer-on-account-limit-hint customer-on-account-limit-default-hint'
                      : 'customer-on-account-limit-hint'
                  }
                />
              </label>
              <p className="customer-on-account-hint" id="customer-on-account-limit-hint">
                {form.allow_on_account_charge
                  ? 'Maximum this customer may owe on account at one time.'
                  : 'Turn on Allow On Account Charge to set a limit.'}
              </p>
              {formMode === 'create' && defaultLimitStatus === 'loading' && (
                <small
                  className="field-hint"
                  id="customer-on-account-limit-default-hint"
                >
                  Loading the store default…
                </small>
              )}
              {formMode === 'create' && defaultLimitStatus === 'failed' && (
                <small
                  className="field-hint"
                  id="customer-on-account-limit-default-hint"
                >
                  Could not load the store default; starting from 0.
                </small>
              )}

              <label className="field">
                <span>Notes</span>
                <textarea
                  rows={3}
                  value={form.notes}
                  onChange={(event) =>
                    setForm((current) => ({
                      ...current,
                      notes: event.target.value,
                    }))
                  }
                  placeholder="Optional"
                />
              </label>

              <footer className="mm-modal-footer">
                <button
                  type="button"
                  className="mm-btn mm-btn--ghost"
                  onClick={closeForm}
                  disabled={formSaving}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="mm-btn mm-btn--primary"
                  disabled={formSaving}
                >
                  {formSaving
                    ? 'Saving...'
                    : formMode === 'create'
                      ? 'Create customer'
                      : 'Save changes'}
                </button>
              </footer>
            </form>
          </div>
        </div>
      )}

      {payOpen && selected && (
        <div
          className="mm-modal-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) {
              closePay();
            }
          }}
        >
          <div
            className="mm-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="pay-account-title"
          >
            <header className="mm-modal-header">
              <h2 id="pay-account-title">Pay on account</h2>
              <button
                type="button"
                className="mm-modal-close"
                aria-label="Close"
                onClick={closePay}
              >
                &times;
              </button>
            </header>

            <form className="mm-modal-body" onSubmit={handlePaySubmit}>
              <p className="modal-context">
                Record a payment for <strong>{selected.name}</strong>. Current
                balance: <strong>{formatMoney(selected.balance)}</strong>.
              </p>

              {payError && (
                <p className="error" role="alert">
                  {payError}
                </p>
              )}

              <label className="field">
                <span>Amount</span>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={payAmount}
                  onChange={(event) => setPayAmount(event.target.value)}
                  required
                  autoFocus
                />
              </label>

              <label className="field">
                <span>Note</span>
                <input
                  type="text"
                  value={payNote}
                  onChange={(event) => setPayNote(event.target.value)}
                  maxLength={200}
                  placeholder="Optional, e.g. cash received"
                />
              </label>

              <footer className="mm-modal-footer">
                <button
                  type="button"
                  className="mm-btn mm-btn--ghost"
                  onClick={closePay}
                  disabled={paySaving}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="mm-btn mm-btn--success"
                  disabled={paySaving}
                >
                  {paySaving ? 'Recording...' : 'Record payment'}
                </button>
              </footer>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

export default CustomersPage;
