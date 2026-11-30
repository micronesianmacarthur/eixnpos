/**
 * Carryover guard regression (T14 / t_9d2ef192).
 *
 * When an earlier-day shift is still open (multi-day carryover), the backend
 * answers GET /api/sessions/current/ with `{ open: true, carriedOver: true }`.
 * The route guard must treat that exactly like a same-day open shift:
 *
 *   1. /sales renders directly — NO "Start your shift" modal, no redirect.
 *   2. No POST /api/sessions/ may be fired: the operator resumes the carried
 *      shift; a second open shift must never be created behind their back.
 *   3. Sales Manager (the other guarded route) behaves the same.
 *
 * Regression context: an earlier implementation surfaced a start-session
 * prompt (and an auto-close path) whenever the open shift was from a
 * previous day. These tests fail if either the modal returns or the guard
 * starts treating `carriedOver` sessions as closed.
 *
 * API-mocked Playwright, matching tests/require-open-session.spec.ts: every
 * /api request is intercepted with page.route and fulfilled without the
 * backend.
 */
import { expect, test, type Page, type Route } from '@playwright/test';

const BASE_URL =
  process.env.EIXNPOS_BASE_URL ?? 'http://127.0.0.1:4173';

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
};

const PRODUCT = {
  id: 1,
  name: 'Widget',
  price: '10.00',
  quantity: 5,
  is_low_stock: false,
  active: true,
};

/** What GET /api/sessions/current/ returns for a carried-over shift. */
const CARRIED_OVER_SESSION = {
  open: true,
  sessionId: 'c0ffee00-0000-4000-8000-000000000001',
  day: '2026-11-29', // the shift's original business day, not today
  carriedOver: true,
};

const NO_SESSION = { open: false };

function json(data: unknown, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(data) };
}

interface CarryoverMonitor {
  createSessionPosts: string[];
  currentRequests: number;
}

async function installMocks(
  page: Page,
  current: Record<string, unknown>,
): Promise<CarryoverMonitor> {
  const monitor: CarryoverMonitor = { createSessionPosts: [], currentRequests: 0 };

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

    if (path === '/api/auth/me/') {
      await route.fulfill(json(AUTH_ME));
      return;
    }
    if (path === '/api/sessions/current/') {
      monitor.currentRequests += 1;
      await route.fulfill(json(current));
      return;
    }
    if (path === '/api/sessions/' && method === 'POST') {
      monitor.createSessionPosts.push(request.postData() ?? '');
      await route.fulfill(json({ ...CARRIED_OVER_SESSION }, 201));
      return;
    }
    if (path === '/api/business/') {
      await route.fulfill(json(BUSINESS_INFO));
      return;
    }
    if (path === '/api/products/') {
      await route.fulfill(json([PRODUCT]));
      return;
    }
    if (path === '/api/sales/') {
      await route.fulfill(json([]));
      return;
    }
    if (path === '/api/users/') {
      await route.fulfill(json([]));
      return;
    }
    if (path === '/api/customers/' || path === '/api/suppliers/') {
      await route.fulfill(json([]));
      return;
    }

    await route.fulfill(json({ detail: `No mock for ${method} ${path}` }, 404));
  });

  return monitor;
}

test('carried-over shift: /sales renders with NO start-shift modal and NO new-session POST', async ({
  page,
}) => {
  const monitor = await installMocks(page, CARRIED_OVER_SESSION);

  await page.goto(`${BASE_URL}/sales`);

  // The Sales screen mounts directly: the carried shift counts as open.
  await expect(page.getByRole('heading', { level: 1, name: 'Sale' })).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('dialog', { name: 'Start your shift' })).toHaveCount(0);

  // The guard consulted the endpoint and created no second session.
  expect(monitor.currentRequests).toBeGreaterThanOrEqual(1);
  expect(monitor.createSessionPosts).toEqual([]);
});

test('carried-over shift: Sales Manager is reachable with no prompt either', async ({
  page,
}) => {
  const monitor = await installMocks(page, CARRIED_OVER_SESSION);

  await page.goto(`${BASE_URL}/sales-manager`);

  await expect(
    page.getByRole('heading', { level: 1, name: 'Sales Manager' }),
  ).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expect(monitor.createSessionPosts).toEqual([]);
});

// Control: with the same mocks but `{ open: false }`, the modal DOES appear.
// Guards against the two tests above passing vacuously (e.g. a guard that
// never consults the endpoint at all).
test('control: without any open session the start-shift modal still appears', async ({
  page,
}) => {
  await installMocks(page, NO_SESSION);

  await page.goto(`${BASE_URL}/sales`);

  await expect(page.getByRole('dialog', { name: 'Start your shift' })).toBeVisible();
});
