import { expect, test, type Page } from '@playwright/test';

const BASE_URL =
  process.env.EIXNPOS_BASE_URL ?? 'http://127.0.0.1:4173';

const AUTH_ME = {
  user: { id: 1, username: 'maya', role: 'admin' },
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

const CUSTOMER = { id: 1, name: 'Alice', balance: '0.00', credit_limit: '100.00' };

const PRODUCT_COUNT = 40;

function makeProducts(count: number) {
  return Array.from({ length: count }, (_, index) => ({
    id: index + 1,
    name: `Product ${String(index + 1).padStart(2, '0')} with a descriptive name`,
    price: '10.00',
    quantity: 5,
    is_low_stock: false,
    non_stock: index % 5 === 0,
    active: true,
  }));
}

function money(value: number): string {
  return value.toFixed(2);
}

interface SaleLine {
  id: number;
  product: number;
  product_name: string;
  quantity: number;
  unit_price: string;
  discount_type: string;
  discount_value: string;
  discount_amount: string;
  line_total: string;
}

interface Payment {
  id: number;
  method: string;
  amount: string;
  tendered: string | null;
  change_due: string;
  manager_approved: boolean;
}

interface Sale {
  id: number;
  number: number;
  cashier: number;
  cashier_username: string;
  customer: number | null;
  status: string;
  subtotal: string;
  discount_total: string;
  total: string;
  lines: SaleLine[];
  payments: Payment[];
  created_at: string;
}

function json(data: unknown, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(data) };
}

/**
 * Install a stateful but minimal sales-screen API mock: creating a sale,
 * adding lines and fetching the sale all agree, so the cart renders exactly
 * the number of lines the test clicked.
 */
async function installSalesMocks(page: Page) {
  const products = makeProducts(PRODUCT_COUNT);
  let sale: Sale | null = null;

  const recalc = () => {
    if (!sale) return;
    const subtotal = sale.lines.reduce(
      (sum, line) => sum + Number(line.unit_price) * line.quantity,
      0,
    );
    sale.subtotal = money(subtotal);
    sale.total = money(subtotal);
    for (const line of sale.lines) {
      line.line_total = money(Number(line.unit_price) * line.quantity);
    }
  };

  await page.route('**/*', async (route) => {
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
      await route.fulfill(json({ open: true }));
      return;
    }
    if (path === '/api/sessions/') {
      await route.fulfill(json([{ id: 1, starting_cash: '100.00', status: 'open' }]));
      return;
    }
    if (path === '/api/business/') {
      await route.fulfill(json(BUSINESS_INFO));
      return;
    }
    if (path === '/api/products/') {
      await route.fulfill(json(products));
      return;
    }
    if (path === '/api/customers/') {
      await route.fulfill(json([CUSTOMER]));
      return;
    }
    if (path === '/api/sales/' && method === 'POST') {
      sale = {
        id: 1,
        number: 1001,
        cashier: 1,
        cashier_username: 'maya',
        customer: null,
        status: 'open',
        subtotal: '0.00',
        discount_total: '0.00',
        total: '0.00',
        lines: [],
        payments: [],
        created_at: '2026-01-01T10:00:00Z',
      };
      await route.fulfill(json(sale));
      return;
    }
    if (path === '/api/sales/' && method === 'GET') {
      await route.fulfill(json(sale ? [sale] : []));
      return;
    }
    if (path === '/api/sales/1/add_line/' && method === 'POST') {
      const payload = JSON.parse(request.postData() ?? '{}') as {
        product?: number;
        quantity?: number;
      };
      const product = products.find((item) => item.id === payload.product);
      if (!sale || !product) {
        await route.fulfill(json({ detail: 'No open sale' }, 400));
        return;
      }
      sale.lines.push({
        id: sale.lines.length + 1,
        product: product.id,
        product_name: product.name,
        quantity: payload.quantity ?? 1,
        unit_price: product.price,
        discount_type: 'none',
        discount_value: '0',
        discount_amount: '0.00',
        line_total: product.price,
      });
      recalc();
      await route.fulfill(json(sale));
      return;
    }
    if (/^\/api\/sales\/1\/lines\/\d+\/$/.test(path)) {
      const lineId = Number(path.split('/')[5]);
      if (!sale) {
        await route.fulfill(json({ detail: 'No open sale' }, 400));
        return;
      }
      if (method === 'DELETE') {
        sale.lines = sale.lines.filter((line) => line.id !== lineId);
      }
      if (method === 'PATCH') {
        const payload = JSON.parse(request.postData() ?? '{}') as { quantity?: number };
        const line = sale.lines.find((item) => item.id === lineId);
        if (line && payload.quantity !== undefined) {
          line.quantity = payload.quantity;
        }
      }
      recalc();
      await route.fulfill(json(sale));
      return;
    }
    if (path === '/api/sales/1/' && method === 'GET') {
      recalc();
      await route.fulfill(json(sale));
      return;
    }
    if (path === '/api/sales/1/set_payment/' && method === 'POST') {
      const payload = JSON.parse(request.postData() ?? '{}') as {
        method?: string;
        amount?: string;
        tendered?: string;
      };
      if (!sale) {
        await route.fulfill(json({ detail: 'No open sale' }, 400));
        return;
      }
      sale.payments.push({
        id: sale.payments.length + 1,
        method: payload.method ?? 'cash',
        amount: payload.amount ?? '0.00',
        tendered: payload.tendered ?? null,
        change_due: '0.00',
        manager_approved: false,
      });
      await route.fulfill(json(sale));
      return;
    }
    if (path === '/api/sales/1/complete/') {
      await route.fulfill(json(sale));
      return;
    }

    await route.fulfill(json({ detail: `No mock for ${method} ${path}` }, 404));
  });

  return products;
}

async function openSales(page: Page): Promise<void> {
  await installSalesMocks(page);
  await page.goto(`${BASE_URL}/sales`);
  await expect(page.locator('.app-shell')).toBeVisible();
  await expect(page.locator('.product-card')).toHaveCount(PRODUCT_COUNT);
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
}

async function addCartLines(page: Page, count: number): Promise<void> {
  for (let index = 0; index < count; index += 1) {
    await page.locator('.product-card').nth(index).click();
    await expect(page.locator('.cart-line')).toHaveCount(index + 1);
  }
}

async function layoutMetrics(page: Page) {
  return page.evaluate(() => {
    const rect = (selector: string) => {
      const element = document.querySelector(selector);
      if (!element) return null;
      const box = element.getBoundingClientRect();
      return {
        height: box.height,
        top: box.top,
        bottom: box.bottom,
        scrollHeight: element.scrollHeight,
        clientHeight: element.clientHeight,
        scrollTop: element.scrollTop,
      };
    };
    const completeButton = Array.from(document.querySelectorAll('button')).find((button) =>
      /Complete sale/i.test(button.textContent ?? ''),
    );
    const completeBox = completeButton
      ? completeButton.getBoundingClientRect()
      : null;
    return {
      viewportHeight: window.innerHeight,
      documentOverflow:
        document.documentElement.scrollHeight - window.innerHeight,
      productsPanel: rect('.products-panel'),
      productGrid: rect('.product-grid'),
      cartPanel: rect('.cart-panel'),
      cartLines: rect('.cart-lines'),
      completeButton: completeBox
        ? { top: completeBox.top, bottom: completeBox.bottom }
        : null,
      completeButtonVisible:
        completeBox !== null &&
        completeBox.top >= 0 &&
        completeBox.bottom <= window.innerHeight,
    };
  });
}

/**
 * The core layout contract: the Product Lookup panel is never taller than the
 * Cart panel, the document itself never scrolls, and the checkout actions stay
 * on screen while both lists scroll internally.
 */
async function expectCompactCheckout(page: Page): Promise<void> {
  const metrics = await layoutMetrics(page);
  expect(metrics.productsPanel).not.toBeNull();
  expect(metrics.cartPanel).not.toBeNull();
  expect(metrics.productGrid).not.toBeNull();

  expect(metrics.productsPanel!.height).toBeLessThanOrEqual(
    metrics.cartPanel!.height + 0.5,
  );
  expect(metrics.documentOverflow).toBeLessThanOrEqual(0);
  expect(metrics.completeButtonVisible).toBe(true);

  // Product Lookup owns its overflow instead of stretching the page.
  expect(metrics.productGrid!.scrollHeight).toBeGreaterThan(
    metrics.productGrid!.clientHeight,
  );
  // Cart lines own their overflow too once enough items are in the cart.
  expect(metrics.cartLines!.scrollHeight).toBeGreaterThanOrEqual(
    metrics.cartLines!.clientHeight,
  );
}

/**
 * The checkout action must be reachable without scrolling: fully inside the
 * viewport and inside the cart panel's visible box. Recorded payments grow the
 * payment section and short two-column viewports used to push the button below
 * both, so this is asserted separately from the height-parity contract.
 */
async function expectCompleteSaleReachable(page: Page): Promise<void> {
  const metrics = await layoutMetrics(page);
  expect(metrics.completeButton).not.toBeNull();
  expect(metrics.cartPanel).not.toBeNull();

  expect(metrics.completeButton!.top).toBeGreaterThanOrEqual(0);
  expect(metrics.completeButton!.bottom).toBeLessThanOrEqual(
    metrics.viewportHeight,
  );

  expect(metrics.completeButton!.top).toBeGreaterThanOrEqual(
    metrics.cartPanel!.top,
  );
  expect(metrics.completeButton!.bottom).toBeLessThanOrEqual(
    metrics.cartPanel!.bottom,
  );

  // The action is in view without the operator touching the cart panel.
  expect(metrics.cartPanel!.scrollTop).toBe(0);
  expect(metrics.documentOverflow).toBeLessThanOrEqual(0);
}

test('product lookup never grows past the cart at common checkout sizes', async ({
  page,
}) => {
  for (const viewport of [
    { width: 1366, height: 768 },
    { width: 1440, height: 1000 },
    { width: 1920, height: 1080 },
  ]) {
    await page.setViewportSize(viewport);
    await openSales(page);
    await addCartLines(page, 8);
    await expectCompactCheckout(page);
  }
});

test('many cart lines scroll inside the cart without pushing the page', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openSales(page);
  await addCartLines(page, 12);
  await expectCompactCheckout(page);
});

test('search still filters and selection still fills the cart', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openSales(page);

  await page.getByRole('searchbox', { name: 'Search products' }).fill('Product 07');
  await expect(page.locator('.product-card')).toHaveCount(1);
  await page.locator('.product-card').first().click();
  await expect(page.locator('.cart-line-name')).toHaveText(
    'Product 07 with a descriptive name',
  );

  await page.getByRole('searchbox', { name: 'Search products' }).fill('no such product');
  await expect(page.locator('.product-card')).toHaveCount(0);
  await expect(page.getByText('No products found.')).toBeVisible();
});

test('recorded cash payments do not push Complete sale out of the cart', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openSales(page);
  await addCartLines(page, 12);

  for (let index = 1; index <= 3; index += 1) {
    await page.getByLabel('Tendered').fill('10.00');
    await page.getByRole('button', { name: 'Cash', exact: true }).click();
    await expect(page.locator('.recorded-payment')).toHaveCount(index);
  }

  const metrics = await layoutMetrics(page);
  // Guard against a vacuous pass: the payment rows must actually overflow the
  // cart panel, which is exactly the state that used to hide the action.
  expect(metrics.cartPanel!.scrollHeight).toBeGreaterThan(
    metrics.cartPanel!.clientHeight,
  );

  await expectCompleteSaleReachable(page);
  await expectCompactCheckout(page);
});

test('short two-column viewports keep Complete sale in view without page scroll', async ({
  page,
}) => {
  for (const viewport of [
    { width: 1280, height: 600 },
    { width: 901, height: 600 },
    { width: 1100, height: 520 },
  ]) {
    await page.setViewportSize(viewport);
    await openSales(page);
    await addCartLines(page, 12);

    await expectCompleteSaleReachable(page);
    await expectCompactCheckout(page);
  }
});

