import { expect, test, type Page, type Route } from '@playwright/test';

const BASE_URL = 'http://127.0.0.1:4173';

const SNAPSHOT = {
  animations: 'disabled' as const,
  caret: 'hide' as const,
  scale: 'css' as const,
  maxDiffPixelRatio: 0.01,
};

interface ProductFixture {
  id: number;
  name: string;
  sku: string | null;
  description: string;
  price: string;
  cost: string;
  markup_margin: string;
  min_stock: number;
  active: boolean;
  created_at: string;
  updated_at: string;
  quantity: number;
  is_low_stock: boolean;
  non_stock: boolean;
  category_name: string | null;
}

const TIMESTAMP = '2026-01-15T10:00:00Z';

function product(
  overrides: Partial<ProductFixture> & Pick<ProductFixture, 'id' | 'name'>,
): ProductFixture {
  return {
    sku: null,
    description: '',
    price: '1.00',
    cost: '0.50',
    markup_margin: '15',
    min_stock: 0,
    active: true,
    created_at: TIMESTAMP,
    updated_at: TIMESTAMP,
    quantity: 0,
    is_low_stock: false,
    non_stock: false,
    category_name: null,
    ...overrides,
  };
}

const BASE_PRODUCTS: ProductFixture[] = [
  product({
    id: 1,
    name: 'Espresso Beans',
    sku: 'BEAN-001',
    description: 'Drinks',
    category_name: 'Drinks',
    price: '12.50',
    cost: '7.00',
    min_stock: 10,
    quantity: 24,
  }),
  product({
    id: 2,
    name: 'Oat Milk',
    sku: 'OATM-002',
    description: 'Drinks',
    category_name: 'Drinks',
    price: '3.25',
    cost: '1.80',
    min_stock: 12,
    quantity: 3,
    is_low_stock: true,
  }),
  product({
    id: 3,
    name: 'Butter Croissant',
    sku: 'CROS-003',
    description: 'Food',
    category_name: 'Food',
    price: '2.75',
    cost: '1.10',
    min_stock: 8,
    quantity: 0,
    is_low_stock: true,
  }),
  product({
    id: 4,
    name: 'Dot Grid Notebook',
    sku: 'NOTE-004',
    description: 'Stationery',
    category_name: 'Stationery',
    price: '6.00',
    cost: '2.40',
    min_stock: 5,
    quantity: 50,
  }),
];

type Role = 'cashier' | 'manager' | 'admin';

interface MockOptions {
  role?: Role;
  receiveError?: string;
  /** Number of initial GET /api/suppliers/ calls that fail with a 500. */
  supplierFailures?: number;
  /**
   * Number of POST /api/suppliers/ calls that fail with a 400 name error,
   * simulating a concurrent duplicate the client-side list check missed.
   */
  supplierCreateFailures?: number;
}

interface ReceiveRequest {
  supplier: number;
  quantity: number;
  unit_cost: string;
  received_at?: string;
  reference: string;
  lot_number: string;
  note: string;
}

interface SupplierFixture {
  id: number;
  name: string;
  active: boolean;
}

interface SupplierCreateRequest {
  name: string;
  active: boolean;
}

interface MockState {
  external: string[];
  failed: string[];
  products: ProductFixture[];
  productsRequests: number;
  receiveRequests: ReceiveRequest[];
  receiveBodies: Record<string, unknown>[];
  suppliers: SupplierFixture[];
  supplierRequests: SupplierCreateRequest[];
  supplierFailures: number;
  supplierCreateFailures: number;
}

function json(data: unknown, status = 200) {
  return {
    status,
    contentType: 'application/json',
    body: JSON.stringify(data),
  };
}

async function installApiMocks(
  page: Page,
  options: MockOptions = {},
): Promise<MockState> {
  const state: MockState = {
    external: [],
    failed: [],
    products: BASE_PRODUCTS.map((item) => ({ ...item })),
    productsRequests: 0,
    receiveRequests: [],
    receiveBodies: [],
    suppliers: [
      { id: 1, name: 'North Roasters', active: true },
      { id: 2, name: 'Paper & Co', active: true },
    ],
    supplierRequests: [],
    supplierFailures: options.supplierFailures ?? 0,
    supplierCreateFailures: options.supplierCreateFailures ?? 0,
  };

  const authMe = {
    user: {
      id: 1,
      username: 'maya',
      role: options.role ?? 'admin',
    },
    must_change_password: false,
    business_info_complete: true,
  };

  page.on('requestfailed', (request) => {
    const url = new URL(request.url());
    if (url.origin === BASE_URL) {
      state.failed.push(
        `${request.method()} ${url.pathname}: ${request.failure()?.errorText ?? 'failed'}`,
      );
    }
  });

  await page.route('**/*', async (route: Route) => {
    const request = route.request();
    const url = new URL(request.url());

    if (url.protocol === 'data:' || url.protocol === 'blob:') {
      await route.continue();
      return;
    }

    // The offline guarantee: anything outside the preview origin is blocked.
    if (url.origin !== BASE_URL) {
      state.external.push(url.href);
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
      await route.fulfill(json(authMe));
      return;
    }

    if (path === '/api/auth/login/') {
      await route.fulfill(json({ detail: 'ok' }));
      return;
    }

    if (path === '/api/business/') {
      await route.fulfill(
        json({
          company_name: 'eixn Corner Store',
          phone: '555-0100',
          email: 'hello@eixn.test',
          address: '12 Market Street',
          website: '',
        }),
      );
      return;
    }

    if (path === '/api/products/' && method === 'GET') {
      state.productsRequests += 1;
      await route.fulfill(json(state.products));
      return;
    }

    if (path === '/api/suppliers/' && method === 'GET') {
      if (state.supplierFailures > 0) {
        state.supplierFailures -= 1;
        await route.fulfill(json({ detail: 'Supplier service unavailable' }, 500));
        return;
      }
      await route.fulfill(json(state.suppliers));
      return;
    }

    if (path === '/api/suppliers/' && method === 'POST') {
      const body = (request.postDataJSON() ?? {}) as {
        name?: string;
        active?: boolean;
      };
      const name = String(body.name ?? '').trim();
      if (!name) {
        await route.fulfill(json({ name: 'This field is required.' }, 400));
        return;
      }
      if (state.supplierCreateFailures > 0) {
        state.supplierCreateFailures -= 1;
        await route.fulfill(
          json({ name: 'A supplier with this name already exists.' }, 400),
        );
        return;
      }
      if (
        state.suppliers.some(
          (supplier) => supplier.name.trim().toLowerCase() === name.toLowerCase(),
        )
      ) {
        await route.fulfill(
          json({ name: 'A supplier with this name already exists.' }, 400),
        );
        return;
      }
      const created: SupplierFixture = {
        id: state.suppliers.reduce((max, supplier) => Math.max(max, supplier.id), 0) + 1,
        name,
        active: body.active !== false,
      };
      state.suppliers.push(created);
      state.supplierRequests.push({ name, active: created.active });
      await route.fulfill(
        json(
          {
            ...created,
            contact_name: '',
            email: '',
            phone: '',
            address: '',
            notes: '',
            created_at: TIMESTAMP,
          },
          201,
        ),
      );
      return;
    }

    const receiveMatch = path.match(/^\/api\/products\/(\d+)\/receive\/$/);
    if (receiveMatch && method === 'POST') {
      const body = (request.postDataJSON() ?? {}) as {
        supplier?: number;
        quantity?: number;
        unit_cost?: string;
        received_at?: string;
        reference?: string;
        lot_number?: string;
        note?: string;
      };
      const entry: ReceiveRequest = {
        supplier: Number(body.supplier ?? 0),
        quantity: Number(body.quantity ?? 0),
        unit_cost: String(body.unit_cost ?? ''),
        reference: String(body.reference ?? ''),
        lot_number: String(body.lot_number ?? ''),
        note: String(body.note ?? ''),
      };
      if (body.received_at !== undefined) {
        entry.received_at = String(body.received_at);
      }
      state.receiveRequests.push(entry);
      state.receiveBodies.push(body as Record<string, unknown>);

      if (options.receiveError) {
        await route.fulfill(json({ detail: options.receiveError }, 400));
        return;
      }

      const id = Number(receiveMatch[1]);
      const target = state.products.find((item) => item.id === id);
      if (!target) {
        await route.fulfill(json({ detail: 'Product not found' }, 404));
        return;
      }

      target.quantity += entry.quantity;
      target.is_low_stock = target.quantity <= target.min_stock;
      await route.fulfill(json(target));
      return;
    }

    await route.fulfill(json({ detail: `No mock for ${method} ${path}` }, 404));
  });

  return state;
}

async function openInventory(
  page: Page,
  options: MockOptions = {},
): Promise<MockState> {
  const state = await installApiMocks(page, options);
  await page.goto(`${BASE_URL}/inventory`);
  await expect(page.locator('.app-shell')).toBeVisible();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Inventory' }),
  ).toBeVisible();
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
  return state;
}

function expectNoNetworkIssues(state: MockState) {
  expect(
    state.external,
    `external requests were attempted: ${state.external.join(', ')}`,
  ).toEqual([]);
  expect(
    state.failed,
    `same-origin requests failed: ${state.failed.join(', ')}`,
  ).toEqual([]);
}

function inventoryRow(page: Page, name: string) {
  return page.locator('.inventory-row').filter({ hasText: name });
}

test('renders the themed Inventory list, filters, and status badges', async ({
  page,
}) => {
  const state = await openInventory(page);

  await expect(page.locator('.mm-page-subtitle')).toHaveText(
    '4 products · 1 low stock · 1 out of stock',
  );
  await expect(
    page.getByRole('button', { name: '+ New product' }),
  ).toBeVisible();

  const table = page.locator('.inventory-table');
  await expect(table.locator('thead th')).toHaveText([
    'SKU',
    'Product',
    'Retail price',
    'Stock',
    'Min',
    'Status',
    'Actions',
  ]);
  await expect(page.locator('.inventory-row')).toHaveCount(4);

  const okBadge = inventoryRow(page, 'Espresso Beans').locator('.mm-badge');
  await expect(okBadge).toHaveText('OK');
  await expect(okBadge).toHaveCSS(
    'background-color',
    'rgba(0, 206, 182, 0.15)',
  );
  await expect(okBadge).toHaveCSS('color', 'rgb(0, 127, 112)');

  const lowBadge = inventoryRow(page, 'Oat Milk').locator('.mm-badge');
  await expect(lowBadge).toHaveText('Low');
  await expect(lowBadge).toHaveCSS(
    'background-color',
    'rgba(255, 174, 31, 0.15)',
  );
  await expect(lowBadge).toHaveCSS('color', 'rgb(138, 90, 0)');

  const outBadge = inventoryRow(page, 'Butter Croissant').locator('.mm-badge');
  await expect(outBadge).toHaveText('Out');
  await expect(outBadge).toHaveCSS(
    'background-color',
    'rgba(255, 102, 146, 0.15)',
  );
  await expect(outBadge).toHaveCSS('color', 'rgb(194, 24, 91)');

  const rowBox = await inventoryRow(page, 'Espresso Beans').boundingBox();
  expect(rowBox?.height ?? 0).toBeGreaterThanOrEqual(48);

  // Existing filtering behavior is preserved.
  const search = page.getByLabel('Search products');
  await search.fill('oat');
  await expect(page.locator('.inventory-row')).toHaveCount(1);
  await search.fill('');

  await page.getByLabel('Filter by category').selectOption('Drinks');
  await expect(page.locator('.inventory-row')).toHaveCount(2);
  await page.getByLabel('Filter by category').selectOption('All');

  await page.getByLabel('Filter by stock status').selectOption('Out');
  await expect(page.locator('.inventory-row')).toHaveCount(1);
  await expect(
    inventoryRow(page, 'Butter Croissant'),
  ).toBeVisible();
  await page.getByLabel('Filter by stock status').selectOption('All');

  await expect(page.locator('.inventory-row')).toHaveCount(4);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());

  await expect(page.locator('.app-page')).toHaveScreenshot(
    'inventory-desktop.png',
    SNAPSHOT,
  );

  expectNoNetworkIssues(state);
});

test('captures the mobile Inventory layout without page overflow', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const state = await openInventory(page);

  await expect(page.locator('.mm-page-subtitle')).toContainText('4 products');

  const pageOverflow = await page.evaluate(
    () =>
      document.documentElement.scrollWidth -
      document.documentElement.clientWidth,
  );
  expect(pageOverflow).toBeLessThanOrEqual(1);

  const tableOverflow = await page
    .locator('.inventory-table-wrap')
    .evaluate((element) => element.scrollWidth > element.clientWidth);
  expect(tableOverflow).toBe(true);

  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await expect(page.locator('.app-page')).toHaveScreenshot(
    'inventory-mobile.png',
    SNAPSHOT,
  );

  expectNoNetworkIssues(state);
});

test('receive-stock modal posts the full receipt and refreshes the list', async ({
  page,
}) => {
  const state = await openInventory(page);

  await page
    .getByRole('button', { name: 'Receive stock for Espresso Beans' })
    .click();

  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await expect(
    dialog.getByRole('heading', { name: 'Receive stock' }),
  ).toBeVisible();
  await expect(dialog.getByLabel('Supplier')).toHaveValue('');
  await expect(dialog.getByLabel('Quantity to receive')).toHaveValue('1');

  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await expect(dialog).toHaveScreenshot(
    'inventory-receive-modal.png',
    SNAPSHOT,
  );

  await dialog.getByLabel('Supplier').selectOption('1');
  await dialog.getByLabel('Quantity to receive').fill('6');
  await dialog.getByLabel('Unit cost').fill('0.75');
  await dialog.getByLabel('Received date').fill('2026-05-04T09:30');
  await dialog.getByLabel('Reference / document no.').fill('PO 42');
  await dialog.getByLabel('Lot / batch number').fill('LOT-9');
  await dialog.getByLabel('Note').fill('chilled delivery');
  await dialog.getByLabel('retail price').fill('12.5');
  await dialog.getByRole('button', { name: 'Confirm receive' }).click();

  await expect(dialog).toBeHidden();
  await expect.poll(() => state.receiveRequests.length).toBe(1);
  expect(state.receiveRequests[0]).toEqual({
    supplier: 1,
    quantity: 6,
    unit_cost: '0.75',
    received_at: '2026-05-04T09:30',
    reference: 'PO 42',
    lot_number: 'LOT-9',
    note: 'chilled delivery',
  });
  // The typed retail price travels with the receipt, unchanged.
  expect(state.receiveBodies[0]).toHaveProperty('price', '12.5');

  // The list is reloaded after a successful receive.
  expect(state.productsRequests).toBeGreaterThanOrEqual(2);
  await expect(
    inventoryRow(page, 'Espresso Beans').locator('.col-stock'),
  ).toHaveText('30');

  expectNoNetworkIssues(state);
});

test('receive-stock modal shows errors and closes with Escape', async ({
  page,
}) => {
  const state = await openInventory(page, {
    receiveError: 'Shelf is full',
  });

  await page
    .getByRole('button', { name: 'Receive stock for Oat Milk' })
    .click();

  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();

  await dialog.getByLabel('Supplier').selectOption('2');
  await dialog.getByLabel('Quantity to receive').fill('2');
  await dialog.getByLabel('Unit cost').fill('1.25');
  await dialog.getByRole('button', { name: 'Confirm receive' }).click();

  await expect(dialog.getByRole('alert')).toHaveText('Shelf is full');
  await expect(dialog).toBeVisible();
  await expect.poll(() => state.receiveRequests.length).toBe(1);

  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();

  expectNoNetworkIssues(state);
});

test('receive-stock modal requires a supplier before submitting', async ({
  page,
}) => {
  const state = await openInventory(page);

  await page
    .getByRole('button', { name: 'Receive stock for Espresso Beans' })
    .click();

  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Quantity to receive').fill('2');
  await dialog.getByLabel('Unit cost').fill('1.00');
  await dialog.getByRole('button', { name: 'Confirm receive' }).click();

  await expect(dialog.getByRole('alert')).toHaveText(
    'Select the supplier who delivered this stock.',
  );
  expect(state.receiveRequests).toHaveLength(0);
  expectNoNetworkIssues(state);
});

test('hides manager-only inventory actions from cashiers', async ({ page }) => {
  const state = await openInventory(page, { role: 'cashier' });

  await expect(page.locator('.inventory-row')).toHaveCount(4);
  await expect(
    page.getByRole('button', { name: '+ New product' }),
  ).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: /Receive stock for/i }),
  ).toHaveCount(0);

  expectNoNetworkIssues(state);
});

test('creates a supplier inline, auto-selects it, and preserves the receipt form', async ({
  page,
}) => {
  const state = await openInventory(page);

  await page
    .getByRole('button', { name: 'Receive stock for Espresso Beans' })
    .click();

  const dialog = page.getByRole('dialog');
  await expect(dialog.getByLabel('Supplier').locator('option')).toHaveCount(3);

  // Fill part of the receipt first: the inline create must not lose it.
  await dialog.getByLabel('Quantity to receive').fill('4');
  await dialog.getByLabel('Unit cost').fill('2.50');

  await dialog.getByRole('button', { name: '+ New' }).click();
  const supplierDialog = page.getByRole('dialog', { name: 'New supplier' });
  await expect(supplierDialog).toBeVisible();

  // Only the supplier name is collected.
  await expect(supplierDialog.getByRole('textbox')).toHaveCount(1);

  // Whitespace-only name is rejected client-side.
  await supplierDialog.getByRole('textbox').fill('   ');
  await supplierDialog.getByRole('button', { name: 'Create supplier' }).click();
  await expect(supplierDialog.getByRole('alert')).toHaveText(
    'Supplier name is required.',
  );
  expect(state.supplierRequests).toHaveLength(0);

  // Case-insensitive duplicate check runs before the network call.
  await supplierDialog.getByRole('textbox').fill(' north roasters ');
  await supplierDialog.getByRole('button', { name: 'Create supplier' }).click();
  await expect(supplierDialog.getByRole('alert')).toHaveText(
    'A supplier with this name already exists.',
  );
  expect(state.supplierRequests).toHaveLength(0);

  await supplierDialog.getByRole('textbox').fill('Zeta Goods');
  await supplierDialog.getByRole('button', { name: 'Create supplier' }).click();

  await expect(supplierDialog).toBeHidden();
  expect(state.supplierRequests).toEqual([
    { name: 'Zeta Goods', active: true },
  ]);

  // The new supplier is appended, selected, revealed and focused.
  const supplierSelect = dialog.getByLabel('Supplier');
  await expect(supplierSelect).toHaveValue('3');
  await expect(supplierSelect.locator('option[value="3"]')).toHaveText(
    'Zeta Goods',
  );
  await expect(supplierSelect).toBeFocused();

  // Receipt fields were preserved while the modal was open.
  await expect(dialog.getByLabel('Quantity to receive')).toHaveValue('4');
  await expect(dialog.getByLabel('Unit cost')).toHaveValue('2.50');

  await dialog.getByRole('button', { name: 'Confirm receive' }).click();
  await expect(dialog).toBeHidden();
  expect(state.receiveRequests).toHaveLength(1);
  expect(state.receiveRequests[0].supplier).toBe(3);

  expectNoNetworkIssues(state);
});

test('inline supplier create surfaces a server-side name error and allows a retry', async ({
  page,
}) => {
  // A concurrent create (e.g. another register added the same supplier)
  // sails past the client-side duplicate check and is rejected by the API.
  const state = await openInventory(page, { supplierCreateFailures: 1 });

  await page
    .getByRole('button', { name: 'Receive stock for Espresso Beans' })
    .click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Quantity to receive').fill('6');
  await dialog.getByRole('button', { name: '+ New' }).click();

  const supplierDialog = page.getByRole('dialog', { name: 'New supplier' });
  // A name that is fresh client-side, so only the server can reject it.
  await supplierDialog.getByRole('textbox').fill('Gamma Trading');
  await supplierDialog.getByRole('button', { name: 'Create supplier' }).click();

  // The server's message is shown verbatim and the modal stays open.
  await expect(supplierDialog.getByRole('alert')).toHaveText(
    'A supplier with this name already exists.',
  );
  await expect(supplierDialog.getByRole('textbox')).toHaveValue(
    'Gamma Trading',
  );
  expect(state.supplierRequests).toHaveLength(0);

  // The receipt form survived the failed attempt.
  await expect(dialog.getByLabel('Quantity to receive')).toHaveValue('6');

  // A retry with a fresh name succeeds.
  await supplierDialog.getByRole('textbox').fill('Beta Goods');
  await supplierDialog.getByRole('button', { name: 'Create supplier' }).click();

  await expect(supplierDialog).toBeHidden();
  expect(state.supplierRequests).toEqual([{ name: 'Beta Goods', active: true }]);
  await expect(dialog.getByLabel('Supplier')).toHaveValue('3');

  expectNoNetworkIssues(state);
});

test('rejects a unit cost in exponent or signed format before submitting', async ({
  page,
}) => {
  const state = await openInventory(page);

  await page
    .getByRole('button', { name: 'Receive stock for Espresso Beans' })
    .click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Supplier').selectOption('1');
  await dialog.getByLabel('Quantity to receive').fill('1');

  await dialog.getByLabel('Unit cost').fill('1e3');
  await expect(dialog.getByTestId('receive-retail-price-suggested')).toHaveText(
    'Suggested price: none yet — enter a unit cost to see the 15% gross-margin price.',
  );
  await dialog.getByRole('button', { name: 'Confirm receive' }).click();
  await expect(dialog.getByRole('alert')).toHaveText(
    'Enter a unit cost (0 or greater).',
  );
  expect(state.receiveRequests).toHaveLength(0);

  await dialog.getByLabel('Unit cost').fill('-5');
  await dialog.getByRole('button', { name: 'Confirm receive' }).click();
  await expect(dialog.getByRole('alert')).toHaveText(
    'Enter a unit cost (0 or greater).',
  );
  expect(state.receiveRequests).toHaveLength(0);

  expectNoNetworkIssues(state);
});

test('retail price starts blank and the suggestion never fills it', async ({
  page,
}) => {
  const state = await openInventory(page);

  await page
    .getByRole('button', { name: 'Receive stock for Espresso Beans' })
    .click();
  const dialog = page.getByRole('dialog');
  const price = dialog.getByLabel('retail price');
  const suggestion = dialog.getByTestId('receive-retail-price-suggested');

  // A new receiving line has no price and the helper explains itself.
  await expect(price).toHaveValue('');
  await expect(suggestion).toHaveText(
    'Suggested price: none yet — enter a unit cost to see the 15% gross-margin price.',
  );

  await dialog.getByLabel('Supplier').selectOption('1');
  await dialog.getByLabel('Unit cost').fill('100');

  // 100.00 at the product's 15% margin -> 117.65, helper text only.
  await expect(suggestion).toHaveText(
    'Suggested price: $117.65 (15% gross margin)',
  );
  await expect(price).toHaveValue('');

  // Any typed value is kept as typed, even far below the suggestion.
  await price.fill('42.5');
  await expect(price).toHaveValue('42.5');
  await expect(suggestion).toHaveText(
    'Suggested price: $117.65 (15% gross margin)',
  );

  // Clearing leaves it blank: it never reverts to the suggestion.
  await price.fill('');
  await expect(price).toHaveValue('');
  await expect(suggestion).toHaveText(
    'Suggested price: $117.65 (15% gross margin)',
  );

  expect(state.receiveRequests).toHaveLength(0);
  expectNoNetworkIssues(state);
});

test('submits the typed retail price unchanged and a blank one as null', async ({
  page,
}) => {
  const state = await openInventory(page);

  const openReceive = async () => {
    await page
      .getByRole('button', { name: 'Receive stock for Espresso Beans' })
      .click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Supplier').selectOption('1');
    await dialog.getByLabel('Quantity to receive').fill('1');
    await dialog.getByLabel('Unit cost').fill('2.00');
    return dialog;
  };

  // Blank -> null: the server keeps deriving the price.
  let dialog = await openReceive();
  await dialog.getByRole('button', { name: 'Confirm receive' }).click();
  await expect(dialog).toBeHidden();
  await expect.poll(() => state.receiveBodies.length).toBe(1);
  expect(state.receiveBodies[0]).toHaveProperty('price', null);
  expect(state.receiveBodies[0]).not.toHaveProperty('retail_price');

  // Custom prices, including 0 and values below cost, are sent verbatim.
  for (const typed of ['0', '0.01', '999.99']) {
    dialog = await openReceive();
    await dialog.getByLabel('retail price').fill(typed);
    await dialog.getByRole('button', { name: 'Confirm receive' }).click();
    await expect(dialog).toBeHidden();
  }
  await expect.poll(() => state.receiveBodies.length).toBe(4);
  expect(state.receiveBodies.slice(1).map((body) => body.price)).toEqual([
    '0',
    '0.01',
    '999.99',
  ]);

  // More than two decimals is rejected before the request — trailing zeros
  // included, because the API's DecimalField(12, 2) rejects '12.500' too. The
  // dialog stays open on a validation error, so refill the same one.
  dialog = await openReceive();
  for (const typed of ['1.005', '12.500', '1.230']) {
    await dialog.getByLabel('retail price').fill(typed);
    await dialog.getByRole('button', { name: 'Confirm receive' }).click();
    await expect(dialog.getByRole('alert')).toHaveText(
      'Enter a retail price with at most 2 decimal places, or leave it blank.',
    );
    // The typed text is left alone so the manager can correct it.
    await expect(dialog.getByLabel('retail price')).toHaveValue(typed);
  }
  await expect.poll(() => state.receiveBodies.length).toBe(4);

  expectNoNetworkIssues(state);
});

test('enforces the quantity bounds before submitting', async ({ page }) => {
  const state = await openInventory(page);

  await page
    .getByRole('button', { name: 'Receive stock for Espresso Beans' })
    .click();

  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Supplier').selectOption('1');
  await dialog.getByLabel('Unit cost').fill('1.00');
  await dialog.getByLabel('Quantity to receive').fill('1000001');
  await dialog.getByRole('button', { name: 'Confirm receive' }).click();

  await expect(dialog.getByRole('alert')).toHaveText(
    'Enter a whole number of units between 1 and 1,000,000.',
  );
  expect(state.receiveRequests).toHaveLength(0);

  expectNoNetworkIssues(state);
});

test('supplier list failure blocks receiving until retry succeeds', async ({
  page,
}) => {
  const state = await openInventory(page, { supplierFailures: 1 });

  await page
    .getByRole('button', { name: 'Receive stock for Espresso Beans' })
    .click();

  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('alert')).toContainText(
    'Supplier service unavailable',
  );
  await expect(
    dialog.getByRole('button', { name: 'Confirm receive' }),
  ).toBeDisabled();
  await expect(dialog.getByRole('button', { name: '+ New' })).toBeDisabled();

  await dialog.getByRole('button', { name: 'Try again' }).click();

  await expect(dialog.getByLabel('Supplier').locator('option')).toHaveCount(3);
  await expect(
    dialog.getByRole('button', { name: 'Confirm receive' }),
  ).toBeEnabled();
  await expect(dialog.getByRole('button', { name: '+ New' })).toBeEnabled();

  expectNoNetworkIssues(state);
});

test('inline supplier create is unavailable to cashiers', async ({ page }) => {
  const state = await openInventory(page, { role: 'cashier' });

  await expect(
    page.getByRole('button', { name: /Receive stock for/i }),
  ).toHaveCount(0);
  await expect(page.getByRole('button', { name: '+ New' })).toHaveCount(0);

  expectNoNetworkIssues(state);
});
