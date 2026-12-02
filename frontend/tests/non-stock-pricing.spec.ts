import { expect, test, type Page, type Route } from '@playwright/test';

/**
 * End-to-end coverage for T23 non-stock pricing: the product form exposes an
 * optional Unit Cost and an explicit Selling Price when "Non-stock product" is
 * checked, shows inline validation, and saves blank/zero/populated amounts
 * through the real UI. All API traffic is mocked in-browser.
 */

const BASE_URL = process.env.PRODUCT_E2E_BASE_URL ?? 'http://127.0.0.1:4173';

test.use({ timezoneId: 'UTC', locale: 'en-US' });

const AUTH_ME = {
  user: { id: 1, username: 'maya', role: 'admin' },
  must_change_password: false,
  business_info_complete: true,
};

const NON_STOCK_PRODUCT = {
  id: 9,
  name: 'Utility token (meter 42)',
  sku: 'TOKEN-5',
  category: 1,
  category_name: 'Utilities',
  description: '',
  cost: '5.00',
  price: '5.00',
  markup_margin: '10.00',
  min_stock: 0,
  active: true,
  non_stock: true,
  unit_product: null,
  units_per_pack: null,
  unit_product_sku: null,
  unit_product_name: null,
  created_at: '2026-01-05T09:00:00Z',
  updated_at: '2026-01-06T09:00:00Z',
  quantity: 0,
  is_low_stock: false,
};

function json(data: unknown, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(data) };
}

async function installApiMocks(page: Page) {
  await page.route('**/*', async (route: Route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.protocol === 'data:' || url.protocol === 'blob:') {
      await route.continue();
      return;
    }
    if (!url.pathname.startsWith('/api/')) {
      await route.continue();
      return;
    }
    const method = request.method().toUpperCase();
    const path = url.pathname;

    if (path === '/api/auth/me/') {
      await route.fulfill(json(AUTH_ME));
      return;
    }
    if (path === '/api/settings/pricing/') {
      await route.fulfill(json({ default_target_margin_percent: 15 }));
      return;
    }
    if (path === '/api/categories/') {
      await route.fulfill(json([{ id: 1, name: 'Utilities', active: true }]));
      return;
    }
    if (path === '/api/inventory/') {
      await route.fulfill(json([]));
      return;
    }
    if (path === '/api/products/') {
      if (method === 'POST') {
        await route.fulfill(json(NON_STOCK_PRODUCT, 201));
        return;
      }
      await route.fulfill(json([]));
      return;
    }
    await route.fulfill(json({ detail: `No mock for ${method} ${path}` }, 404));
  });
}

async function openCreate(page: Page) {
  await installApiMocks(page);
  await page.goto(`${BASE_URL}/inventory/new`);
  await expect(page.locator('.app-shell')).toBeVisible();
  await expect(
    page.getByRole('heading', { level: 1, name: 'New product' }),
  ).toBeVisible();
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
}

async function fillCatalogBasics(page: Page) {
  await page
    .getByRole('textbox', { name: 'Name', exact: true })
    .fill('Utility token (meter 42)');
  await page.getByRole('combobox', { name: 'Category' }).selectOption('1');
}

function captureProductPosts(page: Page) {
  const posts: Array<Record<string, unknown>> = [];
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.pathname === '/api/products/' && request.method() === 'POST') {
      posts.push(request.postDataJSON());
    }
  });
  return posts;
}

test('saves a non-stock product with blank cost and blank selling price', async ({
  page,
}) => {
  await openCreate(page);
  const posts = captureProductPosts(page);

  // Stock form starts with no pricing inputs.
  await expect(
    page.getByRole('spinbutton', { name: 'Unit Cost', exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole('spinbutton', { name: 'Selling Price', exact: true }),
  ).toHaveCount(0);

  await page.getByRole('checkbox', { name: /Non-stock product/ }).check();

  const cost = page.getByRole('spinbutton', { name: 'Unit Cost', exact: true });
  const price = page.getByRole('spinbutton', {
    name: 'Selling Price',
    exact: true,
  });
  await expect(cost).toBeVisible();
  await expect(cost).toHaveValue('');
  await expect(price).toHaveValue('0.00');
  await expect(
    page.getByRole('spinbutton', { name: 'Markup margin (%)' }),
  ).toHaveCount(0);
  await expect(page.getByText(/zero markup/)).toBeVisible();
  await expect(page.getByText(/separate product for a service fee/)).toBeVisible();

  await fillCatalogBasics(page);
  // Blank cost and blank price both save (price as $0.00).
  await price.fill('');

  await page.getByRole('button', { name: 'Create product' }).click();
  await expect(page).toHaveURL(`${BASE_URL}/inventory`);

  expect(posts).toHaveLength(1);
  expect(posts[0]).toMatchObject({
    name: 'Utility token (meter 42)',
    category: 1,
    non_stock: true,
    cost: null,
    price: '0.00',
  });
});

test('blocks a negative price inline, then saves the corrected amount', async ({
  page,
}) => {
  await openCreate(page);
  const posts = captureProductPosts(page);

  await page.getByRole('checkbox', { name: /Non-stock product/ }).check();
  await fillCatalogBasics(page);

  const cost = page.getByRole('spinbutton', { name: 'Unit Cost', exact: true });
  await cost.fill('-1');

  await expect(
    page.getByText(/Enter a unit cost \(0 or greater\), or leave it blank\./),
  ).toBeVisible();
  await expect(cost).toHaveAttribute('aria-invalid', 'true');

  // The browser blocks the invalid submit (URL unchanged, no request fired).
  await page.getByRole('button', { name: 'Create product' }).click();
  await expect(page).toHaveURL(`${BASE_URL}/inventory/new`);
  expect(posts).toHaveLength(0);

  await cost.fill('5');
  await page
    .getByRole('spinbutton', { name: 'Selling Price', exact: true })
    .fill('5');
  await page.getByRole('button', { name: 'Create product' }).click();

  await expect(page).toHaveURL(`${BASE_URL}/inventory`);
  expect(posts).toHaveLength(1);
  expect(posts[0]).toMatchObject({ cost: '5.00', price: '5.00', non_stock: true });
});

test('stacks the non-stock pricing fields on a narrow viewport', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openCreate(page);
  await page.getByRole('checkbox', { name: /Non-stock product/ }).check();

  const row = page.locator('.non-stock-pricing .field-row');
  await expect(row).toBeVisible();
  const columns = await row.evaluate((element) =>
    getComputedStyle(element).gridTemplateColumns.split(' ').length,
  );
  expect(columns).toBe(1);

  const cost = page.getByRole('spinbutton', { name: 'Unit Cost', exact: true });
  const price = page.getByRole('spinbutton', {
    name: 'Selling Price',
    exact: true,
  });
  const costBox = await cost.boundingBox();
  const priceBox = await price.boundingBox();
  expect(costBox).not.toBeNull();
  expect(priceBox).not.toBeNull();
  expect(priceBox!.y).toBeGreaterThanOrEqual(costBox!.y + costBox!.height - 1);
});
