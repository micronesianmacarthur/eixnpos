import { expect, test, type Page, type Route } from '@playwright/test';

const BASE_URL =
  process.env.EIXNPOS_BASE_URL ?? 'http://127.0.0.1:4173';

const SNAPSHOT = {
  animations: 'disabled' as const,
  caret: 'hide' as const,
  scale: 'css' as const,
  maxDiffPixelRatio: 0.01,
};

interface CapturedRequest {
  method: string;
  path: string;
  body: unknown;
}

interface NetworkMonitor {
  external: string[];
  failed: string[];
  requests: CapturedRequest[];
}

interface CustomerSettingsMock {
  status?: number;
  body?: unknown;
  delayMs?: number;
}

interface MockOptions {
  /** Response for GET /api/settings/customers/. Defaults to the store default of 0. */
  customerSettings?: CustomerSettingsMock;
}

const AUTH_ME = {
  user: { id: 1, username: 'maya', role: 'admin' },
  must_change_password: false,
  business_info_complete: true,
};

const CUSTOMERS = [
  { id: 1, name: 'Alice', phone: '555-0100', balance: '10.00', allow_on_account_charge: true, on_account_limit: '100.00', notes: '', created_at: '2026-01-01T10:00:00Z', updated_at: '2026-01-01T10:00:00Z' },
  { id: 2, name: 'Bob', phone: '555-0101', balance: '0.00', allow_on_account_charge: false, on_account_limit: '0.00', notes: '', created_at: '2026-01-01T10:00:00Z', updated_at: '2026-01-01T10:00:00Z' },
];

const TRANSACTIONS = {
  sales: [{ id: 1, number: 1001, total: '10.00', status: 'completed', created_at: '2026-01-01T10:00:00Z' }],
  pay_on_account: [{ id: 1, customer: 1, amount: '5.00', note: 'Payment', created_at: '2026-01-02T10:00:00Z' }],
};

function json(data: unknown, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(data) };
}

async function installApiMocks(
  page: Page,
  options: MockOptions = {},
): Promise<NetworkMonitor> {
  const monitor: NetworkMonitor = { external: [], failed: [], requests: [] };

  page.on('requestfailed', (request) => {
    const url = new URL(request.url());
    if (url.origin === BASE_URL) {
      monitor.failed.push(`${request.method()} ${url.pathname}: ${request.failure()?.errorText ?? 'failed'}`);
    }
  });

  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());

    if (url.protocol === 'data:' || url.protocol === 'blob:') {
      await route.continue();
      return;
    }
    if (url.origin !== BASE_URL) {
      monitor.external.push(url.href);
      await route.abort('blockedbyclient');
      return;
    }
    if (!url.pathname.startsWith('/api/')) {
      await route.continue();
      return;
    }

    const path = url.pathname;
    const method = request.method().toUpperCase();

    let body: unknown = null;
    if (method !== 'GET' && method !== 'HEAD') {
      try {
        body = request.postDataJSON();
      } catch {
        body = request.postData();
      }
    }
    monitor.requests.push({ method, path, body });

    if (path === '/api/auth/me/') {
      await route.fulfill(json(AUTH_ME));
      return;
    }
    if (path === '/api/settings/customers/' && method === 'GET') {
      const settings = options.customerSettings ?? {
        body: { default_on_account_limit: 0 },
      };
      if (settings.delayMs) {
        await new Promise((resolve) => setTimeout(resolve, settings.delayMs));
      }
      await route.fulfill(
        json(settings.body ?? {}, settings.status ?? 200),
      );
      return;
    }
    if (path === '/api/customers/' && method === 'GET') {
      await route.fulfill(json(CUSTOMERS));
      return;
    }
    if (path === '/api/customers/1/transactions/') {
      await route.fulfill(json(TRANSACTIONS));
      return;
    }
    if (path.startsWith('/api/customers/') && method === 'POST') {
      await route.fulfill(json(CUSTOMERS[0]));
      return;
    }
    if (path.startsWith('/api/customers/') && method === 'DELETE') {
      await route.fulfill(json({}));
      return;
    }

    await route.fulfill(json({ detail: `No mock for ${method} ${path}` }, 404));
  });

  return monitor;
}

async function openCustomers(
  page: Page,
  options: MockOptions = {},
): Promise<NetworkMonitor> {
  const monitor = await installApiMocks(page, options);
  await page.goto(`${BASE_URL}/customers`);
  await expect(page.locator('.app-shell')).toBeVisible();
  await expect(page.getByRole('heading', { level: 1, name: 'Customers' })).toBeVisible();
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
  return monitor;
}

function expectNoNetworkIssues(monitor: NetworkMonitor) {
  expect(monitor.external, `external requests: ${monitor.external.join(', ')}`).toEqual([]);
  expect(monitor.failed, `failed requests: ${monitor.failed.join(', ')}`).toEqual([]);
}

test('renders Customers on desktop', async ({ page }) => {
  const monitor = await openCustomers(page);
  expectNoNetworkIssues(monitor);
  await expect(page).toHaveScreenshot('customers-desktop.png', SNAPSHOT);
});

test('renders Customers on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const monitor = await openCustomers(page);
  expectNoNetworkIssues(monitor);
  await expect(page).toHaveScreenshot('customers-mobile.png', SNAPSHOT);
});

test('opens the create customer modal', async ({ page }) => {
  const monitor = await openCustomers(page);
  await page.getByRole('button', { name: /\+ New customer/i }).click();
  await expect(page.locator('.mm-modal')).toBeVisible();
  // The screenshot is only stable once the store-default load has finished.
  await expect(page.getByText('Loading the store default…')).toHaveCount(0);
  // A fresh customer cannot charge yet, so the limit field starts disabled.
  await expect(page.getByLabel('On Account Limit')).toBeDisabled();
  expectNoNetworkIssues(monitor);
  await expect(page).toHaveScreenshot('customers-create-modal.png', SNAPSHOT);
});

test('opens the pay on account modal', async ({ page }) => {
  const monitor = await openCustomers(page);
  await page.getByRole('button', { name: /Pay on account/i }).click();
  await expect(page.locator('.mm-modal')).toBeVisible();
  expectNoNetworkIssues(monitor);
  await expect(page).toHaveScreenshot('customers-pay-modal.png', SNAPSHOT);
});

test('pre-fills the new customer limit when on-account charging is enabled', async ({
  page,
}) => {
  const monitor = await openCustomers(page, {
    customerSettings: { body: { default_on_account_limit: 1250.5 } },
  });

  await page.getByRole('button', { name: /\+ New customer/i }).click();
  const limit = page.getByLabel('On Account Limit');
  // A disabled field is never seeded with the store default.
  await expect(limit).toBeDisabled();
  await expect(limit).toHaveValue('');

  await page.getByLabel('Allow On Account Charge').check();
  await expect(limit).toBeEnabled();
  await expect(limit).toHaveValue('1250.5');
  await expect(
    page.getByText('Loading the store default…'),
  ).toHaveCount(0);
  expectNoNetworkIssues(monitor);
});

test('keeps the limit the user types for that customer', async ({ page }) => {
  const monitor = await openCustomers(page, {
    customerSettings: { body: { default_on_account_limit: 1250.5 } },
  });

  await page.getByRole('button', { name: /\+ New customer/i }).click();
  await page.getByLabel('Allow On Account Charge').check();
  const limit = page.getByLabel('On Account Limit');
  await expect(limit).toHaveValue('1250.5');

  await limit.fill('42.25');
  await page.getByLabel('Name').fill('Cleo');
  await page.getByRole('button', { name: 'Create customer' }).click();

  await expect(page.locator('.mm-modal')).toBeHidden();
  const post = monitor.requests.find(
    (request) => request.method === 'POST' && request.path === '/api/customers/',
  );
  expect(post?.body).toMatchObject({
    name: 'Cleo',
    phone: '',
    allow_on_account_charge: true,
    on_account_limit: '42.25',
    notes: '',
  });
  expect(post?.body).not.toHaveProperty('credit_limit');
  expect(post?.body).not.toHaveProperty('balance');
});

test('starts from 0 when the global setting is absent', async ({ page }) => {
  await openCustomers(page, { customerSettings: { body: {} } });

  await page.getByRole('button', { name: /\+ New customer/i }).click();
  await page.getByLabel('Allow On Account Charge').check();

  const limit = page.getByLabel('On Account Limit');
  await expect(limit).toBeEnabled();
  await expect(limit).toHaveValue('0');
});

test('starts from 0 and still works when the setting cannot be loaded', async ({
  page,
}) => {
  await openCustomers(page, {
    customerSettings: { status: 500, body: { detail: 'boom' } },
  });

  await page.getByRole('button', { name: /\+ New customer/i }).click();
  await expect(
    page.getByText('Could not load the store default; starting from 0.'),
  ).toBeVisible();

  await page.getByLabel('Allow On Account Charge').check();
  const limit = page.getByLabel('On Account Limit');
  await expect(limit).toBeEnabled();
  await expect(limit).toHaveValue('0');

  // The default is advisory: the form still saves an explicit limit.
  await limit.fill('75');
  await page.getByLabel('Name').fill('Dara');
  await page.getByRole('button', { name: 'Create customer' }).click();
  await expect(page.locator('.mm-modal')).toBeHidden();
});

test('keeps the limit field disabled while the setting loads', async ({ page }) => {
  await openCustomers(page, {
    customerSettings: {
      body: { default_on_account_limit: 500 },
      delayMs: 1000,
    },
  });

  await page.getByRole('button', { name: /\+ New customer/i }).click();
  await expect(page.getByText('Loading the store default…')).toBeVisible();

  await page.getByLabel('Allow On Account Charge').check();
  const limit = page.getByLabel('On Account Limit');
  await expect(limit).toBeDisabled();
  await expect(limit).toHaveValue('');
  await expect(limit).toBeEnabled();
  await expect(limit).toHaveValue('500');
});

test('clears the limit when charging is turned off', async ({ page }) => {
  await openCustomers(page, {
    customerSettings: { body: { default_on_account_limit: 1250.5 } },
  });

  await page.getByRole('button', { name: /\+ New customer/i }).click();
  const toggle = page.getByLabel('Allow On Account Charge');
  const limit = page.getByLabel('On Account Limit');

  await toggle.check();
  await expect(limit).toHaveValue('1250.5');
  await toggle.uncheck();
  await expect(limit).toBeDisabled();
  await expect(limit).toHaveValue('');
});
