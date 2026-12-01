import { expect, test, type Page, type Route } from '@playwright/test';

/**
 * Real-stack coverage for the global On Account Limit.
 *
 * Every other suite that touches this feature mocks `/api/**`; these tests
 * drive the built frontend against a real Django server (provisioned on
 * EIXNPOS_LIVE_BACKEND, default 127.0.0.1:8001 with a fresh SQLite database —
 * see backend/config/settings_live_qe.py) so the Settings > Customers tab and
 * the New Customer pre-fill are exercised through the actual HTTP stack,
 * validation, persistence and auth.
 */

const BACKEND = process.env.EIXNPOS_LIVE_BACKEND ?? 'http://127.0.0.1:8001';

const LIVE_USER = process.env.EIXNPOS_LIVE_QE_USER ?? 'qe_live_admin';
const LIVE_PASSWORD = process.env.EIXNPOS_LIVE_QE_PASSWORD ?? '';

test.skip(!LIVE_PASSWORD, 'live backend credentials not provided (set EIXNPOS_LIVE_QE_PASSWORD)');

/** Forward every /api request to the real Django server. */
async function proxyRealApi(page: Page): Promise<void> {
  await page.route('**/api/**', async (route: Route) => {
    const url = new URL(route.request().url());
    const response = await route.fetch({
      url: BACKEND + url.pathname + url.search,
    });
    await route.fulfill({ response });
  });
}

async function login(page: Page): Promise<void> {
  await proxyRealApi(page);
  await page.goto('/login');
  await page.locator('#login-username').fill(LIVE_USER);
  await page.locator('#login-password').fill(LIVE_PASSWORD);
  await page.getByRole('button', { name: 'Login' }).click();
  await expect(page).toHaveURL(/\/(dashboard)?$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Dashboard' })).toBeVisible();
}

const customersTab = (page: Page) => page.getByRole('tab', { name: 'Customers' });
const limitInput = (page: Page) => page.getByLabel('On Account Limit');
const saveButton = (page: Page) => page.getByRole('button', { name: 'Save' });

async function openCustomersTab(page: Page): Promise<void> {
  await page.goto('/settings');
  await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible();
  await customersTab(page).click();
  await expect(customersTab(page)).toHaveAttribute('aria-selected', 'true');
  await expect(limitInput(page)).toBeEnabled();
}

/** Read the stored default straight from the real API with the page session. */
async function storedLimit(page: Page): Promise<number> {
  const response = await page.request.get(`${BACKEND}/api/settings/customers/`);
  expect(response.status()).toBe(200);
  return (await response.json()).default_on_account_limit;
}

/**
 * Write through the real API the way the frontend does: session cookies plus
 * the X-CSRFToken header read from the csrftoken cookie (mirror of apiFetch).
 */
async function writeApi(page: Page, method: 'PATCH' | 'PUT' | 'POST', path: string, data: unknown): Promise<any> {
  let cookies = await page.context().cookies(BACKEND);
  if (!cookies.some((cookie) => cookie.name === 'csrftoken')) {
    await page.request.get(`${BACKEND}/api/auth/csrf/`);
    cookies = await page.context().cookies(BACKEND);
  }
  const csrfCookie = cookies.find((cookie) => cookie.name === 'csrftoken');
  const send = { PATCH: page.request.patch, PUT: page.request.put, POST: page.request.post }[method].bind(page.request);
  return send(path, {
    headers: csrfCookie ? { 'X-CSRFToken': csrfCookie.value } : {},
    data,
  });
}

test('Settings tab loads, saves and re-loads the limit through the real API', async ({ page }) => {
  await login(page);
  await openCustomersTab(page);

  // Fresh database: the seeded default is 0.
  await expect(limitInput(page)).toHaveValue('0');

  await limitInput(page).fill('1250.5');
  await saveButton(page).click();
  await expect(page.getByRole('status')).toHaveText('Customer settings saved.');

  // The value really persisted (not just echoed by the PATCH response).
  expect(await storedLimit(page)).toBe(1250.5);

  // A full reload re-reads it from the database.
  await page.reload();
  await openCustomersTab(page);
  await expect(limitInput(page)).toHaveValue('1250.5');
});

test('the real server rejects invalid values and keeps the last good one', async ({ page }) => {
  await login(page);
  await openCustomersTab(page);
  await limitInput(page).fill('1250.5');
  await saveButton(page).click();
  await expect(page.getByRole('status')).toHaveText('Customer settings saved.');

  // Above the customer on_account_limit column's maximum.
  const tooHigh = await writeApi(page, 'PATCH', `${BACKEND}/api/settings/customers/`, {
    default_on_account_limit: 10000000000,
  });
  expect(tooHigh.status()).toBe(400);
  expect((await tooHigh.json())['default_on_account_limit']).toEqual([
    'Enter an amount between 0 and 9999999999.99.',
  ]);

  // Negative, boolean and blank are the range error; 3 decimals the precision error.
  for (const bad of [-1, true, '']) {
    const response = await writeApi(page, 'PATCH', `${BACKEND}/api/settings/customers/`, {
      default_on_account_limit: bad,
    });
    expect(response.status()).toBe(400);
    expect((await response.json())['default_on_account_limit']).toEqual([
      'Enter an amount between 0 and 9999999999.99.',
    ]);
  }
  const overPrecision = await writeApi(page, 'PATCH', `${BACKEND}/api/settings/customers/`, {
    default_on_account_limit: 12.345,
  });
  expect(overPrecision.status()).toBe(400);
  expect((await overPrecision.json())['default_on_account_limit']).toEqual([
    'Enter an amount with at most 2 decimal places.',
  ]);

  // Unknown key / non-object body / missing field follow the pricing contract.
  const unknown = await writeApi(page, 'PATCH', `${BACKEND}/api/settings/customers/`, {
    default_target_margin_percent: 15,
  });
  expect(unknown.status()).toBe(400);
  expect((await unknown.json()).detail).toContain('Unknown setting');

  const notAnObject = await writeApi(page, 'PATCH', `${BACKEND}/api/settings/customers/`, [1]);
  expect(notAnObject.status()).toBe(400);

  const missing = await writeApi(page, 'PUT', `${BACKEND}/api/settings/customers/`, {});
  expect(missing.status()).toBe(400);
  expect((await missing.json())['default_on_account_limit']).toEqual(['This field is required.']);

  // Every rejected write left the stored value untouched.
  expect(await storedLimit(page)).toBe(1250.5);
});

test('zero is a real value: saving 0 pre-fills new customers with 0', async ({ page }) => {
  await login(page);

  // Set the store default to 0 through the real API (POST body like the tab sends).
  const saved = await writeApi(page, 'PATCH', `${BACKEND}/api/settings/customers/`, {
    default_on_account_limit: 0,
  });
  expect(saved.status()).toBe(200);
  expect((await saved.json()).default_on_account_limit).toBe(0);

  await page.goto('/customers');
  await page.getByRole('button', { name: /\+ New customer/i }).click();
  // The limit is disabled until charging is allowed, so the store default is
  // applied when the toggle is turned on.
  await page.getByLabel('Allow On Account Charge').check();
  const limit = page.getByLabel('On Account Limit');
  await expect(limit).toBeEnabled();
  await expect(limit).toHaveValue('0');
});

test('New Customer pre-fill comes from the real setting and the user override wins', async ({ page }) => {
  await login(page);

  await writeApi(page, 'PATCH', `${BACKEND}/api/settings/customers/`, {
    default_on_account_limit: 1250.5,
  });

  await page.goto('/customers');
  await page.getByRole('button', { name: /\+ New customer/i }).click();
  await page.getByLabel('Allow On Account Charge').check();
  const limit = page.getByLabel('On Account Limit');
  await expect(limit).toHaveValue('1250.5');

  // The user's edit is submitted as-is and really persisted on the customer.
  await limit.fill('42.25');
  await page.getByLabel('Name').fill('Cleo Live');
  await page.getByRole('button', { name: 'Create customer' }).click();
  await expect(page.locator('.mm-modal')).toBeHidden();

  const response = await page.request.get(`${BACKEND}/api/customers/`);
  expect(response.status()).toBe(200);
  const customers = (await response.json()) as Array<{
    name: string;
    allow_on_account_charge: boolean;
    on_account_limit: string;
  }>;
  const cleo = customers.find((customer) => customer.name === 'Cleo Live');
  expect(cleo, 'Cleo Live was created').toBeTruthy();
  expect(cleo!.allow_on_account_charge).toBe(true);
  expect(cleo!.on_account_limit).toBe('42.25');

  // The store default itself is unchanged by creating a customer.
  expect(await storedLimit(page)).toBe(1250.5);
});

const createCustomer = async (page: Page, name: string, onAccountLimit: string) =>
  writeApi(page, 'POST', `${BACKEND}/api/customers/`, {
    name,
    phone: '555-0111',
    allow_on_account_charge: true,
    on_account_limit: onAccountLimit,
    notes: '',
  });

test('editing a customer keeps their own limit, not the store default', async ({ page }) => {
  await login(page);
  await writeApi(page, 'PATCH', `${BACKEND}/api/settings/customers/`, {
    default_on_account_limit: 1250.5,
  });
  const created = await createCustomer(page, 'Dara Live', '75.00');
  expect(created.status()).toBe(201);

  // Edit mode keeps the customer's own value even with a different store default.
  await page.goto('/customers');
  await page.getByRole('option', { name: 'Dara Live' }).click();
  await page.getByRole('button', { name: 'Edit', exact: true }).click();
  await expect(page.locator('.mm-modal')).toBeVisible();
  const limit = page.getByLabel('On Account Limit');
  await expect(limit).toBeEnabled();
  await expect(limit).toHaveValue('75.00');
});

test('cashiers can read the default but cannot change it', async ({ page }) => {
  const cashierUser = process.env.EIXNPOS_LIVE_QE_CASHIER ?? 'qe_live_cashier';
  const cashierPassword = process.env.EIXNPOS_LIVE_QE_CASHIER_PASSWORD ?? '';
  test.skip(!cashierPassword, 'cashier credentials not provided');

  await login(page);
  await writeApi(page, 'PATCH', `${BACKEND}/api/settings/customers/`, {
    default_on_account_limit: 1250.5,
  });

  // A cashier logs in through the real login page in their own session.
  const cashierContext = await page.context().browser()!.newContext();
  const cashierPage = await cashierContext.newPage();
  await proxyRealApi(cashierPage);
  await cashierPage.goto('/login');
  await cashierPage.locator('#login-username').fill(cashierUser);
  await cashierPage.locator('#login-password').fill(cashierPassword);
  await cashierPage.getByRole('button', { name: 'Login' }).click();
  await expect(cashierPage).toHaveURL(/\/(dashboard)?$/);

  // GET is open to every authenticated role (the New Customer form needs it).
  const readResponse = await cashierPage.request.get(`${BACKEND}/api/settings/customers/`);
  expect(readResponse.status()).toBe(200);
  expect((await readResponse.json()).default_on_account_limit).toBe(1250.5);

  // The cashier needs the CSRF token before writing, exactly like the frontend does.
  const writeResponse = await writeApi(cashierPage, 'PATCH', `${BACKEND}/api/settings/customers/`, {
    default_on_account_limit: 999,
  });
  expect(writeResponse.status()).toBe(403);
  expect(await storedLimit(page)).toBe(1250.5);

  await cashierContext.close();
});
