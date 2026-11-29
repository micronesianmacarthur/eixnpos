const { chromium } = require('playwright');

const AUTH_ME = {
  user: { id: 1, username: 'maya', role: 'admin' },
  must_change_password: false,
  business_info_complete: true,
};
const BUSINESS_INFO = { company_name: 'eixn Corner Store', phone: '555-0100', email: 'hello@eixn.test', address: '12 Market Street', website: '' };
const CUSTOMER = { id: 1, name: 'Alice', balance: '0.00', credit_limit: '100.00' };

function makeProducts(count) {
  return Array.from({ length: count }, (_, i) => ({
    id: i + 1,
    name: `Product ${String(i + 1).padStart(2, '0')} with a descriptive name`,
    price: '10.00',
    quantity: 5,
    is_low_stock: false,
    non_stock: i % 5 === 0,
    active: true,
  }));
}

(async () => {
  const browser = await chromium.launch();
  const shots = [
    { name: 'desktop-1920x1080', w: 1920, h: 1080, products: 5, cart: 0 },
    { name: 'desktop-1366x768', w: 1366, h: 768, products: 40, cart: 20 },
    { name: 'small-laptop-1024x768', w: 1024, h: 768, products: 40, cart: 3 },
    { name: 'tablet-820x1180', w: 820, h: 1180, products: 40, cart: 5 },
  ];
  for (const s of shots) {
    const ctx = await browser.newContext({ viewport: { width: s.w, height: s.h } });
    const page = await ctx.newPage();
    const products = makeProducts(s.products);
    const json = (data, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(data) });
    let sale = null;
    const recalc = () => {
      if (!sale) return;
      const subtotal = sale.lines.reduce((sum, l) => sum + Number(l.unit_price) * l.quantity, 0);
      sale.subtotal = subtotal.toFixed(2);
      sale.total = sale.subtotal;
    };
    await page.route('**/*', async (route) => {
      const url = new URL(route.request().url());
      if (url.origin !== 'http://127.0.0.1:4173' || !url.pathname.startsWith('/api/')) {
        await route.continue();
        return;
      }
      const p = url.pathname;
      const method = route.request().method();
      if (p === '/api/auth/me/') return route.fulfill(json(AUTH_ME));
      if (p === '/api/sessions/current/') return route.fulfill(json({ open: true }));
      if (p === '/api/sessions/') return route.fulfill(json([{ id: 1, starting_cash: '100.00', status: 'open' }]));
      if (p === '/api/business/') return route.fulfill(json(BUSINESS_INFO));
      if (p === '/api/products/') return route.fulfill(json(products));
      if (p === '/api/customers/') return route.fulfill(json([CUSTOMER]));
      if (p === '/api/sales/' && method === 'POST') {
        sale = { id: 1, number: 1001, cashier: 1, cashier_username: 'maya', customer: null, status: 'open', subtotal: '0.00', discount_total: '0.00', total: '0.00', lines: [], payments: [], created_at: '2026-01-01T10:00:00Z' };
        return route.fulfill(json(sale));
      }
      if (p === '/api/sales/' && method === 'GET') return route.fulfill(json(sale ? [sale] : []));
      if (p === '/api/sales/1/add_line/' && method === 'POST') {
        const payload = JSON.parse(route.request().postData() || '{}');
        const prod = products.find((x) => x.id === payload.product);
        sale.lines.push({ id: sale.lines.length + 1, product: prod.id, product_name: prod.name, quantity: payload.quantity ?? 1, unit_price: prod.price, discount_type: 'none', discount_value: '0', discount_amount: '0.00', line_total: prod.price });
        recalc();
        return route.fulfill(json(sale));
      }
      if (p === '/api/sales/1/' && method === 'GET') { recalc(); return route.fulfill(json(sale)); }
      return route.fulfill(json({ detail: 'no mock' }, 404));
    });
    await page.goto('http://127.0.0.1:4173/sales');
    await page.waitForSelector('.product-card', { timeout: 20000 });
    for (let i = 0; i < Math.min(s.cart, s.products); i++) {
      await page.locator('.product-card').nth(i).click();
    }
    await page.waitForTimeout(500);
    const m = await page.evaluate(() => {
      const h = (sel) => {
        const e = document.querySelector(sel);
        return e ? e.getBoundingClientRect().height : null;
      };
      return {
        lookup: h('.products-panel'),
        cart: h('.cart-panel'),
        overflow: document.documentElement.scrollHeight - window.innerHeight,
      };
    });
    await page.screenshot({ path: `../report/evidence-${s.name}.png` });
    console.log(
      `${s.name}: lookup=${m.lookup?.toFixed(1)} cart=${m.cart?.toFixed(1)} docOverflow=${m.overflow}`,
    );
    await ctx.close();
  }
  await browser.close();
})();
