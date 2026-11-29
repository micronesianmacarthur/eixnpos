import { expect, test, type Page, type Route } from '@playwright/test';

const BASE_URL = 'http://127.0.0.1:4173';
/** The backend (Django) origin. `/admin/` is served there, not by the SPA. */
const BACKEND_URL = 'http://127.0.0.1:8000';
const ADMIN_PORTAL_URL = `${BACKEND_URL}/admin/`;

interface MeResponse {
  user: { id: number; username: string; role: 'admin' | 'manager' } | null;
  must_change_password: boolean;
  business_info_complete: boolean;
}

const ADMIN_ME: MeResponse = {
  user: { id: 1, username: 'maya', role: 'admin' },
  must_change_password: false,
  business_info_complete: true,
};

const MANAGER_ME: MeResponse = {
  user: { id: 2, username: 'noah', role: 'manager' },
  must_change_password: false,
  business_info_complete: true,
};

function json(data: unknown, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(data) };
}

/**
 * Stubs the Django admin page so the full-page navigation can complete without
 * a live backend. The browser still goes to the real target URL, which is what
 * the navigation test asserts.
 */
async function stubBackendAdminPortal(page: Page) {
  await page.route(`${BACKEND_URL}/admin/**`, async (route: Route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/html',
      body: '<!doctype html><html><head><title>Site administration</title></head><body><h1>Site administration</h1></body></html>',
    });
  });
}

/** Opens the Settings page with the given `/api/auth/me/` payload. */
async function openSettingsFor(page: Page, me: MeResponse) {
  await stubBackendAdminPortal(page);
  await page.route('**/api/auth/me/', async (route: Route) => {
    await route.fulfill(json(me));
  });
  await page.goto(`${BASE_URL}/settings`);
  await expect(page.locator('.app-shell')).toBeVisible();
}

test('admin role: the Admin portal shortcut is present and enabled', async ({ page }) => {
  await openSettingsFor(page, ADMIN_ME);

  const button = page.getByRole('button', { name: 'Open Admin Portal' });
  await expect(button).toBeVisible();
  await expect(button).toBeEnabled();
});

test('non-admin role: the Admin portal shortcut is absent from the DOM', async ({ page }) => {
  await openSettingsFor(page, MANAGER_ME);

  await expect(
    page.locator('button:has-text("Open Admin Portal")'),
  ).toHaveCount(0);
});

test('unauthenticated / no roles: the Admin portal shortcut is absent', async ({ page }) => {
  await page.route('**/api/auth/me/', async (route: Route) => {
    await route.fulfill(
      json(
        { user: null, must_change_password: false, business_info_complete: true },
        401,
      ),
    );
  });
  await page.goto(`${BASE_URL}/settings`);

  // The app redirects unauthenticated users to /login, so no Settings content
  // (and therefore no shortcut) can render.
  await expect(page).toHaveURL(`${BASE_URL}/login`);
  await expect(page.locator('button:has-text("Open Admin Portal")')).toHaveCount(0);
});

test('admin role: clicking the shortcut navigates to /admin/ on the backend origin', async ({ page }) => {
  await openSettingsFor(page, ADMIN_ME);

  // The shortcut is a full-page navigation out of the SPA to the Django admin
  // site. Assert the destination, not just the path: a relative `/admin/` would
  // resolve against the SPA origin (4173) and land on the wrong site.
  const [navigation] = await Promise.all([
    page.waitForNavigation({ waitUntil: 'load', timeout: 5000 }),
    page.getByRole('button', { name: 'Open Admin Portal' }).click(),
  ]);

  const target = new URL(navigation?.url() ?? page.url());
  expect(target.origin).toBe(BACKEND_URL);
  expect(target.pathname).toBe('/admin/');
  expect(page.url()).toBe(ADMIN_PORTAL_URL);
});
