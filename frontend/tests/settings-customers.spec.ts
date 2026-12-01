import { expect, test, type Page, type Route } from '@playwright/test';

/**
 * Settings > Customers tab: the global On Account Limit.
 *
 * The backend contract (GET/PATCH /api/settings/customers/ returning
 * `{"default_on_account_limit": <number>}`) is mocked here so the tab is
 * covered end-to-end regardless of whether the backend card has merged.
 */
const BASE_URL = 'http://127.0.0.1:4173';

const AUTH_ME = {
  user: { id: 1, username: 'maya', role: 'manager' },
  must_change_password: false,
  business_info_complete: true,
};

const BUSINESS_INFO = {
  company_name: 'eixn Corner Store',
  phone: '555-0100',
  email: 'hello@eixn.test',
  address: '12 Market Street',
  website: '',
  backup_path: '/backup',
};

interface CustomersMock {
  /** Value the mocked API currently stores. */
  limit: number;
  /** When true the GET answers 500 (backend down / not merged). */
  failLoad: boolean;
  /** When true the PATCH answers 500. */
  failSave: boolean;
  requests: Array<{ method: string; path: string; body?: string }>;
}

function json(data: unknown, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(data) };
}

async function installApiMocks(
  page: Page,
  options: Partial<CustomersMock> = {},
): Promise<CustomersMock> {
  const mock: CustomersMock = {
    limit: 0,
    failLoad: false,
    failSave: false,
    requests: [],
    ...options,
  };

  await page.route('**/*', async (route: Route) => {
    const request = route.request();
    const url = new URL(request.url());

    if (url.protocol === 'data:' || url.protocol === 'blob:') {
      await route.continue();
      return;
    }
    if (url.origin !== BASE_URL) {
      await route.abort('blockedbyclient');
      return;
    }
    if (!url.pathname.startsWith('/api/')) {
      await route.continue();
      return;
    }

    const path = url.pathname;
    const method = request.method().toUpperCase();
    mock.requests.push({ method, path, body: request.postData() ?? undefined });

    if (path === '/api/auth/me/') {
      await route.fulfill(json(AUTH_ME));
      return;
    }
    if (path === '/api/business/') {
      await route.fulfill(json(BUSINESS_INFO));
      return;
    }
    if (path === '/api/settings/pricing/') {
      await route.fulfill(json({ default_target_margin_percent: 15 }));
      return;
    }
    if (path === '/api/settings/customers/') {
      if (method === 'PATCH' || method === 'PUT') {
        if (mock.failSave) {
          await route.fulfill(json({ detail: 'Internal server error.' }, 500));
          return;
        }
        const body = JSON.parse(request.postData() || '{}');
        mock.limit = Number(body.default_on_account_limit);
        await route.fulfill(json({ default_on_account_limit: mock.limit }));
        return;
      }
      if (mock.failLoad) {
        await route.fulfill(json({ detail: 'Internal server error.' }, 500));
        return;
      }
      await route.fulfill(json({ default_on_account_limit: mock.limit }));
      return;
    }

    await route.fulfill(json({ detail: `No mock for ${method} ${path}` }, 404));
  });

  return mock;
}

async function openCustomersTab(
  page: Page,
  options: Partial<CustomersMock> = {},
): Promise<CustomersMock> {
  const mock = await installApiMocks(page, options);
  await page.goto(`${BASE_URL}/settings`);
  await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible();
  await page.getByRole('tab', { name: 'Customers' }).click();
  await expect(page.getByRole('tab', { name: 'Customers' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  return mock;
}

const limitInput = (page: Page) => page.getByLabel('On Account Limit');
const saveButton = (page: Page) => page.getByRole('button', { name: 'Save' });
const patches = (mock: CustomersMock) =>
  mock.requests.filter(
    (r) => (r.method === 'PATCH' || r.method === 'PUT') && r.path === '/api/settings/customers/',
  );

test('shows the Customers tab after Pricing and loads the configured limit', async ({ page }) => {
  const mock = await openCustomersTab(page, { limit: 1250.5 });

  const tabs = page.getByRole('tab');
  await expect(tabs).toHaveCount(5);
  await expect(tabs.nth(2)).toHaveText('Customers');

  await expect(page.getByRole('heading', { name: 'Customers' })).toBeVisible();
  await expect(limitInput(page)).toHaveValue('1250.5');
  await expect(page.getByText(/Pre-fills the On Account Limit on the New Customer form/)).toBeVisible();

  expect(
    mock.requests.filter((r) => r.method === 'GET' && r.path === '/api/settings/customers/'),
  ).toHaveLength(1);
});

test('shows 0 when no limit has been saved', async ({ page }) => {
  await openCustomersTab(page, { limit: 0 });

  await expect(limitInput(page)).toHaveValue('0');
  await expect(saveButton(page)).toBeEnabled();
});

test('saves a new limit and reloads the persisted value', async ({ page }) => {
  const mock = await openCustomersTab(page);

  await limitInput(page).fill('750.25');
  await saveButton(page).click();

  await expect(page.getByRole('status')).toHaveText('Customer settings saved.');
  expect(patches(mock)).toHaveLength(1);
  expect(JSON.parse(patches(mock)[0].body ?? '{}')).toEqual({
    default_on_account_limit: 750.25,
  });

  // The saved value survives a full reload (fresh GET) and the notice clears.
  await page.reload();
  await page.getByRole('tab', { name: 'Customers' }).click();
  await expect(limitInput(page)).toHaveValue('750.25');
  await expect(page.getByRole('status')).toHaveCount(0);
});

test('sends a whole amount when the typed value carries trailing zeros', async ({ page }) => {
  const mock = await openCustomersTab(page);

  await limitInput(page).fill('500.00');
  await saveButton(page).click();

  await expect(page.getByRole('status')).toHaveText('Customer settings saved.');
  expect(JSON.parse(patches(mock)[0].body ?? '{}')).toEqual({ default_on_account_limit: 500 });
});

test('accepts saving 0 (no credit allowed)', async ({ page }) => {
  const mock = await openCustomersTab(page, { limit: 500 });

  await limitInput(page).fill('0');
  await saveButton(page).click();

  await expect(page.getByRole('status')).toHaveText('Customer settings saved.');
  expect(JSON.parse(patches(mock)[0].body ?? '{}')).toEqual({ default_on_account_limit: 0 });
});

test('blocks a negative limit before it reaches the server', async ({ page }) => {
  const mock = await openCustomersTab(page);

  await limitInput(page).fill('-1');
  await saveButton(page).click();

  await expect(page.getByRole('alert')).toHaveText('Enter an amount between 0 and 9999999999.99.');
  await expect(limitInput(page)).toHaveAttribute('aria-invalid', 'true');
  expect(patches(mock)).toEqual([]);
});

test('blocks a limit above the customer field maximum', async ({ page }) => {
  const mock = await openCustomersTab(page);

  await limitInput(page).fill('10000000000');
  await saveButton(page).click();

  await expect(page.getByRole('alert')).toHaveText('Enter an amount between 0 and 9999999999.99.');
  expect(patches(mock)).toEqual([]);
});

test('blocks a limit with too many decimal places', async ({ page }) => {
  const mock = await openCustomersTab(page);

  await limitInput(page).fill('12.345');
  await saveButton(page).click();

  await expect(page.getByRole('alert')).toHaveText('Enter an amount with at most 2 decimal places.');
  expect(patches(mock)).toEqual([]);
});

test('blocks an empty limit before it reaches the server', async ({ page }) => {
  const mock = await openCustomersTab(page);

  await limitInput(page).fill('');
  await saveButton(page).click();

  await expect(page.getByRole('alert')).toHaveText('Enter an amount between 0 and 9999999999.99.');
  expect(patches(mock)).toEqual([]);
});

test('cancelling an edit restores the saved limit', async ({ page }) => {
  const mock = await openCustomersTab(page, { limit: 1250.5 });

  await limitInput(page).fill('99');
  await page.getByRole('button', { name: 'Cancel' }).click();

  await expect(limitInput(page)).toHaveValue('1250.5');
  expect(patches(mock)).toEqual([]);
});

test('shows an error and recovers when customer settings fail to load', async ({ page }) => {
  const mock = await openCustomersTab(page, { failLoad: true });

  await expect(page.getByRole('alert')).toContainText('Failed to load customer settings.');
  // No form is offered while the saved value is unknown.
  await expect(page.locator('#settings-panel-customers input')).toHaveCount(0);

  mock.failLoad = false;
  mock.limit = 400;
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(limitInput(page)).toHaveValue('400');
  await expect(page.getByRole('alert')).toHaveCount(0);
});

test('reports a save failure and keeps the typed value', async ({ page }) => {
  await openCustomersTab(page, { failSave: true });

  await limitInput(page).fill('300');
  await saveButton(page).click();

  await expect(page.getByRole('alert')).toHaveText('Internal server error.');
  await expect(limitInput(page)).toHaveValue('300');
  await expect(page.getByRole('status')).toHaveCount(0);
});

test('warns before leaving Settings with an unsaved limit', async ({ page }) => {
  await openCustomersTab(page);

  await limitInput(page).fill('123');
  await page.getByRole('link', { name: 'Dashboard' }).click();

  const dialog = page.getByRole('dialog', { name: 'Discard unsaved changes?' });
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: 'Keep editing' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(limitInput(page)).toHaveValue('123');
});
