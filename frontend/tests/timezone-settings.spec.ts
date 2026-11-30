import { expect, test, type Page, type Route } from '@playwright/test';

/**
 * Timezone selector on Settings > Store (task t_dfa2cde4).
 *
 * The API is mocked statefully: a PATCH updates the mock's stored row and a
 * reload reads it back, which is the same round trip the real `/api/business/`
 * endpoint performs once the backend serializer exposes `timezone`.
 */

const BASE_URL = 'http://127.0.0.1:4173';

const BUSINESS_INFO = {
  company_name: 'eixn Corner Store',
  phone: '555-0100',
  email: 'hello@eixn.test',
  address: '12 Market Street',
  website: 'https://eixn.example',
  backup_path: '/backup',
};

interface NetworkMonitor {
  requests: Array<{ method: string; path: string; body?: string }>;
}

function json(data: unknown, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(data) };
}

interface MockOptions {
  timezone?: string;
  /** Delay the GET /api/business/ response so the loading state is observable. */
  businessDelayMs?: number;
  /** Force the next PATCH /api/business/ to fail with this status + body. */
  patchFailure?: { status: number; body: unknown };
}

async function installApiMocks(
  page: Page,
  options: MockOptions = {},
): Promise<NetworkMonitor> {
  const monitor: NetworkMonitor = { requests: [] };
  const stored: Record<string, unknown> = {
    ...BUSINESS_INFO,
    timezone: options.timezone ?? '',
  };

  await page.route('**/*', async (route: Route) => {
    const request = route.request();
    const url = new URL(request.url());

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
    monitor.requests.push({ method, path, body: request.postData() ?? undefined });

    if (path === '/api/auth/me/') {
      // Mirrors login/me: the derived business_timezone reflects the saved row.
      await route.fulfill(
        json({
          user: { id: 1, username: 'maya', role: 'admin' },
          must_change_password: false,
          business_info_complete: true,
          business_timezone: (stored.timezone as string) || 'UTC',
        }),
      );
      return;
    }
    if (path === '/api/business/') {
      if (method === 'PATCH') {
        if (options.patchFailure) {
          await route.fulfill(json(options.patchFailure.body, options.patchFailure.status));
          return;
        }
        Object.assign(stored, JSON.parse(request.postData() || '{}'));
        await route.fulfill(json(stored));
        return;
      }
      if (options.businessDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.businessDelayMs));
      }
      await route.fulfill(json(stored));
      return;
    }

    await route.fulfill(json({ detail: `No mock for ${method} ${path}` }, 404));
  });

  return monitor;
}

async function openSettings(page: Page, options: MockOptions = {}): Promise<NetworkMonitor> {
  const monitor = await installApiMocks(page, options);
  await page.goto(`${BASE_URL}/settings`);
  await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible();
  return monitor;
}

const timezoneSelect = (page: Page) => page.getByLabel('Timezone');

test('defaults the selector to UTC and shows the configured timezone', async ({ page }) => {
  await openSettings(page, { timezone: '' });

  const select = timezoneSelect(page);
  await expect(select).toBeVisible();
  await expect(select).toHaveValue('UTC');
  await expect(select).toHaveAttribute('aria-describedby', 'settings-timezone-hint');
  await expect(page.locator('#settings-timezone-hint')).toContainText(
    'Business day and report timestamps use this timezone.',
  );

  // A real IANA list is populated, not just a placeholder.
  const optionCount = await select.locator('option').count();
  expect(optionCount).toBeGreaterThan(100);
  await expect(select.locator('option').first()).toHaveText('UTC');
});

test('loads the saved timezone from the business API', async ({ page }) => {
  await openSettings(page, { timezone: 'Asia/Tokyo' });

  await expect(timezoneSelect(page)).toHaveValue('Asia/Tokyo');
});

test('shows a loading state until the business info arrives', async ({ page }) => {
  await installApiMocks(page, { timezone: 'Asia/Tokyo', businessDelayMs: 500 });
  await page.goto(`${BASE_URL}/settings`);

  await expect(page.getByText('Loading store details...')).toBeVisible();
  await expect(timezoneSelect(page)).toHaveValue('Asia/Tokyo');
});

test('saves a selected timezone, refreshes the session, and persists across reload', async ({ page }) => {
  const monitor = await openSettings(page, { timezone: '' });

  await timezoneSelect(page).selectOption('America/Los_Angeles');
  await page.getByRole('button', { name: 'Save' }).click();

  await expect(page.getByRole('status')).toHaveText('Store details saved.');

  const patches = monitor.requests.filter(
    (r) => r.method === 'PATCH' && r.path === '/api/business/',
  );
  expect(patches).toHaveLength(1);
  expect(JSON.parse(patches[0].body ?? '{}')).toMatchObject({
    company_name: 'eixn Corner Store',
    timezone: 'America/Los_Angeles',
  });

  // The save triggers a /api/auth/me/ re-fetch so business_timezone (used by
  // the sales manager and dashboard date logic) reflects the new zone.
  const meRequests = monitor.requests.filter(
    (r) => r.method === 'GET' && r.path === '/api/auth/me/',
  );
  expect(meRequests.length).toBeGreaterThanOrEqual(2);
  const patchIndex = monitor.requests.indexOf(patches[0]);
  const lastMeIndex = monitor.requests.lastIndexOf(meRequests[meRequests.length - 1]);
  expect(lastMeIndex).toBeGreaterThan(patchIndex);

  // Reload: the mock backend serves the persisted row, and the select shows it.
  await page.reload();
  await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible();
  await expect(timezoneSelect(page)).toHaveValue('America/Los_Angeles');
});

test('saves the UTC selection back as the empty-string invariant', async ({ page }) => {
  const monitor = await openSettings(page, { timezone: 'Asia/Tokyo' });

  await timezoneSelect(page).selectOption('UTC');
  await page.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status')).toHaveText('Store details saved.');

  const patch = monitor.requests.find(
    (r) => r.method === 'PATCH' && r.path === '/api/business/',
  );
  expect(JSON.parse(patch?.body ?? '{}').timezone).toBe('');

  await page.reload();
  await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible();
  await expect(timezoneSelect(page)).toHaveValue('UTC');
});

test('cancelling restores the persisted timezone without a request', async ({ page }) => {
  const monitor = await openSettings(page, { timezone: 'Europe/Berlin' });

  await timezoneSelect(page).selectOption('Pacific/Auckland');
  await page.getByRole('button', { name: 'Cancel' }).click();

  await expect(timezoneSelect(page)).toHaveValue('Europe/Berlin');
  expect(
    monitor.requests.filter((r) => r.method === 'PATCH' && r.path === '/api/business/'),
  ).toEqual([]);
});

test('a timezone-only edit counts as an unsaved change and blocks navigation', async ({ page }) => {
  const monitor = await openSettings(page, { timezone: 'Europe/Berlin' });

  await timezoneSelect(page).selectOption('Pacific/Auckland');
  await page.getByRole('link', { name: 'Dashboard' }).click();

  await expect(
    page.getByRole('heading', { name: 'Discard unsaved changes?' }),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Keep editing' }).click();
  await expect(timezoneSelect(page)).toHaveValue('Pacific/Auckland');
  expect(
    monitor.requests.filter((r) => r.method === 'PATCH' && r.path === '/api/business/'),
  ).toEqual([]);
});

test('surfaces a server rejection of the timezone and keeps the edit', async ({ page }) => {
  await openSettings(page, {
    timezone: '',
    patchFailure: {
      status: 400,
      body: { timezone: ["Unknown timezone 'Mars/Olympus'."] },
    },
  });

  await timezoneSelect(page).selectOption('America/Los_Angeles');
  await page.getByRole('button', { name: 'Save' }).click();

  await expect(page.getByRole('alert')).toHaveText("Unknown timezone 'Mars/Olympus'.");
  await expect(page.getByRole('status')).toHaveCount(0);
  // The user's selection is not silently reverted or lost.
  await expect(timezoneSelect(page)).toHaveValue('America/Los_Angeles');
});

test('the timezone selector stays usable at mobile width without overflow', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openSettings(page, { timezone: 'Asia/Singapore' });

  const select = timezoneSelect(page);
  await expect(select).toBeVisible();
  await expect(select).toHaveValue('Asia/Singapore');

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  );
  expect(overflow).toBe(false);
});
