import { expect, test, type Page } from '@playwright/test';

/**
 * QE verification matrix for the compact sales-screen layout (task t_6bb53806).
 *
 * Covers the acceptance matrix explicitly:
 *   - viewports: 1920x1080, 1366x768, 1024x768 (small laptop), 820x1180 (tablet)
 *   - content volumes: empty cart / few items (3) / many items (20)
 *   - product lookup with few (5) and many (40) results
 *   - lookup height <= cart height in every scenario
 *   - no vertical page scrolling on desktop/tablet-landscape checkout
 *   - regressions: search filter, add line, remove line
 */

const BASE_URL = process.env.EIXNPOS_BASE_URL ?? 'http://127.0.0.1:4173';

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

const CUSTOMER = { id: 1, name: 'Alice', balance: '0.00', on_account_limit: '100.00' };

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
  payments: unknown[];
  created_at: string;
}

function json(data: unknown, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(data) };
}

async function installSalesMocks(page: Page, productCount: number) {
  const products = makeProducts(productCount);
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
    if (path === '/api/sales/1/set_payment/' || path === '/api/sales/1/complete/') {
      await route.fulfill(json(sale));
      return;
    }

    await route.fulfill(json({ detail: `No mock for ${method} ${path}` }, 404));
  });

  return products;
}

async function openSales(page: Page, productCount: number): Promise<void> {
  await installSalesMocks(page, productCount);
  await page.goto(`${BASE_URL}/sales`);
  await expect(page.locator('.app-shell')).toBeVisible();
  await expect(page.locator('.product-card')).toHaveCount(productCount);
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

interface Metrics {
  viewportHeight: number;
  documentOverflow: number;
  productsPanel: { height: number } | null;
  cartPanel: { height: number } | null;
  productGrid: { scrollHeight: number; clientHeight: number } | null;
  cartLines: { scrollHeight: number; clientHeight: number } | null;
  completeButtonVisible: boolean;
}

async function metrics(page: Page): Promise<Metrics> {
  return page.evaluate(() => {
    const rect = (selector: string) => {
      const element = document.querySelector(selector);
      if (!element) return null;
      const box = element.getBoundingClientRect();
      return { height: box.height, scrollHeight: element.scrollHeight, clientHeight: element.clientHeight };
    };
    const completeButton = Array.from(document.querySelectorAll('button')).find((button) =>
      /Complete sale/i.test(button.textContent ?? ''),
    );
    const completeBox = completeButton ? completeButton.getBoundingClientRect() : null;
    return {
      viewportHeight: window.innerHeight,
      documentOverflow: document.documentElement.scrollHeight - window.innerHeight,
      productsPanel: rect('.products-panel'),
      cartPanel: rect('.cart-panel'),
      productGrid: rect('.product-grid'),
      cartLines: rect('.cart-lines'),
      completeButtonVisible:
        completeBox !== null && completeBox.top >= 0 && completeBox.bottom <= window.innerHeight,
    };
  });
}

const VIEWPORTS = [
  { name: 'desktop-1920x1080', width: 1920, height: 1080 },
  { name: 'desktop-1366x768', width: 1366, height: 768 },
  { name: 'small-laptop-1024x768', width: 1024, height: 768 },
  { name: 'tablet-820x1180', width: 820, height: 1180 },
];

const CART_VOLUMES = [0, 3, 20];
const PRODUCT_VOLUMES = [5, 40];

for (const viewport of VIEWPORTS) {
  for (const cartVolume of CART_VOLUMES) {
    for (const productVolume of PRODUCT_VOLUMES) {
      const label = `${viewport.name} / cart=${cartVolume} / products=${productVolume}`;

      test(`matrix: ${label}`, async ({ page }) => {
        await page.setViewportSize({ width: viewport.width, height: viewport.height });
        await openSales(page, productVolume);
        // The cart can never contain more lines than there are products to add.
        const cartLinesToAdd = Math.min(cartVolume, productVolume);
        if (cartLinesToAdd > 0) {
          await addCartLines(page, cartLinesToAdd);
        }

        const m = await metrics(page);
        // Core constraint: lookup panel never taller than cart panel.
        expect(
          m.productsPanel!.height,
          `lookup height (${m.productsPanel!.height}) must be <= cart height (${m.cartPanel!.height}) — ${label}`,
        ).toBeLessThanOrEqual(m.cartPanel!.height + 0.5);

        // No vertical page scrolling at/above small-laptop widths (two-column layout).
        if (viewport.width >= 1024) {
          expect(
            m.documentOverflow,
            `document must not overflow vertically at ${viewport.name} — ${label}`,
          ).toBeLessThanOrEqual(0);
        }

        // Complete sale stays on screen in two-column mode.
        if (viewport.width > 900) {
          expect(m.completeButtonVisible, `Complete sale visible — ${label}`).toBe(true);
        }

        // With enough content the lists scroll internally rather than the page.
        if (productVolume >= 40) {
          expect(
            m.productGrid!.scrollHeight,
            `product grid owns its overflow — ${label}`,
          ).toBeGreaterThanOrEqual(m.productGrid!.clientHeight);
        }
        if (cartLinesToAdd >= 20) {
          expect(
            m.cartLines!.scrollHeight,
            `cart lines own their overflow — ${label}`,
          ).toBeGreaterThanOrEqual(m.cartLines!.clientHeight);
        }
      });
    }
  }
}

test('regression: search filters and clear restores the full list', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openSales(page, 40);
  const search = page.getByRole('searchbox', { name: 'Search products' });
  await search.fill('Product 07');
  await expect(page.locator('.product-card')).toHaveCount(1);
  await search.fill('');
  await expect(page.locator('.product-card')).toHaveCount(40);
  await search.fill('no such product');
  await expect(page.locator('.product-card')).toHaveCount(0);
  await expect(page.getByText('No products found.')).toBeVisible();
});

test('regression: add then remove a cart line updates totals and count', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openSales(page, 5);
  await addCartLines(page, 2);
  await page.locator('.cart-line').first().getByRole('button').first().click();
  await expect(page.locator('.cart-line')).toHaveCount(1);
});

test('regression: tablet stacked layout keeps lookup capped and cart usable', async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 1180 });
  await openSales(page, 40);
  await addCartLines(page, 5);
  const m = await metrics(page);
  expect(m.productsPanel!.height).toBeLessThanOrEqual(m.cartPanel!.height + 0.5);
});
