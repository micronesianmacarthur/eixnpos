import { expect, test, type Page, type Route } from '@playwright/test';

/**
 * Real-stack coverage for T23 non-stock pricing.
 *
 * The sibling suite `non-stock-pricing.spec.ts` mocks every `/api` call, so it
 * proves the form behavior but not the contract with the shipped serializer.
 * These tests drive the built frontend against a real Django server
 * (EIXNPOS_LIVE_BACKEND, default 127.0.0.1:8001 with a fresh SQLite database —
 * see backend/config/settings_live_qe.py and scripts/provision_live_qe.sh) so
 * optional Unit Cost / explicit Selling Price are exercised through the actual
 * HTTP stack: payload shape, server validation, persistence and re-read.
 */

const BACKEND = process.env.EIXNPOS_LIVE_BACKEND ?? 'http://127.0.0.1:8001';

const LIVE_USER = process.env.EIXNPOS_LIVE_QE_USER ?? 'qe_live_admin';
const LIVE_PASSWORD = process.env.EIXNPOS_LIVE_QE_PASSWORD ?? '';

test.skip(
  !LIVE_PASSWORD,
  'live backend credentials not provided (set EIXNPOS_LIVE_QE_PASSWORD)',
);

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

/**
 * Write through the real API the way the frontend does: session cookies plus
 * the X-CSRFToken header read from the csrftoken cookie (mirror of apiFetch).
 */
async function writeApi(
  page: Page,
  method: 'PATCH' | 'PUT' | 'POST',
  path: string,
  data: unknown,
): Promise<any> {
  let cookies = await page.context().cookies(BACKEND);
  if (!cookies.some((cookie) => cookie.name === 'csrftoken')) {
    await page.request.get(`${BACKEND}/api/auth/csrf/`);
    cookies = await page.context().cookies(BACKEND);
  }
  const csrfCookie = cookies.find((cookie) => cookie.name === 'csrftoken');
  const send = {
    PATCH: page.request.patch,
    PUT: page.request.put,
    POST: page.request.post,
  }[method].bind(page.request);
  return send(path, {
    headers: csrfCookie ? { 'X-CSRFToken': csrfCookie.value } : {},
    data,
  });
}

/** Read a product straight from the real API with the page session. */
async function readProduct(page: Page, id: number): Promise<any> {
  const response = await page.request.get(`${BACKEND}/api/products/${id}/`);
  expect(response.status()).toBe(200);
  return response.json();
}

async function fetchCategory(page: Page): Promise<number> {
  const response = await page.request.get(`${BACKEND}/api/categories/`);
  expect(response.status()).toBe(200);
  const categories = await response.json();
  expect(categories.length).toBeGreaterThan(0);
  return categories[0].id;
}

/** Unique-per-run name so re-runs never collide on unique constraints. */
const stamp = `${Date.now()}`;

/**
 * Submit the create form and capture both sides of the create POST: the
 * request body pins the wire contract (cost/price present only for
 * non_stock, 2dp amounts) and the response supplies the server-assigned id
 * for the persistence re-read.
 */
async function createViaUi(page: Page, createButton: string): Promise<{
  request: Record<string, unknown>;
  response: Record<string, unknown>;
}> {
  const requestPromise = page.waitForRequest(
    (request) =>
      new URL(request.url()).pathname === '/api/products/' &&
      request.method() === 'POST',
  );
  const responsePromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/products/' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: createButton }).click();
  const request = (await requestPromise).postDataJSON();
  const response = await (await responsePromise).json();
  return { request, response };
}

async function openNewProductForm(page: Page): Promise<void> {
  await page.goto('/inventory/new');
  await expect(page.getByRole('heading', { level: 1, name: 'New product' })).toBeVisible();
}

async function fillCatalogBasics(page: Page, categoryId: number): Promise<void> {
  await page
    .getByRole('textbox', { name: 'Name', exact: true })
    .fill(`QE live token ${stamp}`);
  await page.getByRole('combobox', { name: 'Category' }).selectOption(String(categoryId));
}

test('UI create with blank cost and blank price persists NULL cost and 0.00 price', async ({
  page,
}) => {
  await login(page);
  const categoryId = await fetchCategory(page);

  await openNewProductForm(page);
  await page.getByRole('checkbox', { name: /Non-stock product/ }).check();
  await expect(page.getByRole('spinbutton', { name: 'Unit Cost', exact: true })).toBeVisible();
  await fillCatalogBasics(page, categoryId);
  await page
    .getByRole('spinbutton', { name: 'Selling Price', exact: true })
    .fill('');

  const { request: post, response: created } = await createViaUi(page, 'Create product');
  await expect(page).toHaveURL(/\/inventory$/);

  // The wire payload the real UI produced.
  expect(post.non_stock).toBe(true);
  expect(post.cost).toBeNull();
  expect(post.price).toBe('0.00');

  // And what the real serializer actually stored.
  const stored = await readProduct(page, created.id as number);
  expect(stored.cost).toBeNull();
  expect(stored.price).toBe('0.00');
});

test('UI create with populated amounts persists them verbatim; PATCH cost:null clears it', async ({
  page,
}) => {
  await login(page);
  const categoryId = await fetchCategory(page);

  await openNewProductForm(page);
  await page.getByRole('checkbox', { name: /Non-stock product/ }).check();
  await fillCatalogBasics(page, categoryId);
  await page.getByRole('spinbutton', { name: 'Unit Cost', exact: true }).fill('12.5');
  await page.getByRole('spinbutton', { name: 'Selling Price', exact: true }).fill('7');

  const { request: post, response: created } = await createViaUi(page, 'Create product');
  await expect(page).toHaveURL(/\/inventory$/);

  // 2dp normalization on the wire.
  expect(post.cost).toBe('12.50');
  expect(post.price).toBe('7.00');

  const id = created.id as number;
  const stored = await readProduct(page, id);
  expect(stored.cost).toBe('12.50');
  expect(stored.price).toBe('7.00');

  // PATCH cost:null clears the optional unit cost (spec: blank -> NULL).
  const patch = await writeApi(page, 'PATCH', `${BACKEND}/api/products/${id}/`, {
    cost: null,
  });
  expect(patch.status()).toBe(200);
  const cleared = await readProduct(page, id);
  expect(cleared.cost).toBeNull();
  expect(cleared.price).toBe('7.00');
});

test('UI create of a stock product sends no cost/price and the server ignores any', async ({
  page,
}) => {
  await login(page);
  const categoryId = await fetchCategory(page);

  await openNewProductForm(page);
  // Not checking the non-stock box: the stock form has no pricing inputs at all.
  await expect(
    page.getByRole('spinbutton', { name: 'Unit Cost', exact: true }),
  ).toHaveCount(0);
  await fillCatalogBasics(page, categoryId);

  const { request: post, response: created } = await createViaUi(page, 'Create product');
  await expect(page).toHaveURL(/\/inventory$/);

  // Stock payload must not carry pricing keys; the read-only contract holds.
  expect(post.non_stock).toBeFalsy();
  expect(post).not.toHaveProperty('cost');
  expect(post).not.toHaveProperty('price');

  const stored = await readProduct(page, created.id as number);
  expect(stored.cost).toBe('0.00');
  expect(stored.price).toBe('0.00');
});

test('server rejects negative, over-precise and oversized amounts with field errors and writes nothing', async ({
  page,
}) => {
  await login(page);
  const categoryId = await fetchCategory(page);

  const reject = async (field: 'cost' | 'price', value: string): Promise<void> => {
    const response = await writeApi(page, 'POST', `${BACKEND}/api/products/`, {
      name: `QE reject ${field} ${value} ${stamp}`,
      category: categoryId,
      non_stock: true,
      [field]: value,
    });
    expect(response.status(), `${field}=${value}`).toBe(400);
    const body = await response.json();
    expect(Object.keys(body)).toContain(field);
  };

  await reject('cost', '-1.00');
  await reject('cost', '1.005');
  await reject('cost', '10000000000.00');
  await reject('cost', 'abc');
  await reject('price', '-0.01');
  await reject('price', '9.999');
  await reject('price', '10000000000.00');
  await reject('price', 'not-a-number');

  // Nothing written: the products list contains none of the rejected names.
  const list = await page.request.get(`${BACKEND}/api/products/`);
  const names = (await list.json()).map((p: { name: string }) => p.name);
  expect(names.some((name: string) => name.includes('QE reject'))).toBe(false);
});
