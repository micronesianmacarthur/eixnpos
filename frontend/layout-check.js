import { chromium } from 'playwright';

const BASE = 'http://127.0.0.1:4173';

const OVERVIEW = {
  business_day: '2026-11-24', generated_at: '2026-11-24T09:12:00+11:00',
  business_timezone: 'Pacific/Noumea', period: { scope: 'today', start: '2026-11-24T00:00:00+11:00', end: '2026-11-24T09:12:00+11:00' },
  today: { sales_count: 12, revenue: '1234.56', cash_sales: '567.89', invoice_count: 2, invoice_total: '600.00', void_count: 0, refund_count: 0, avg_basket: '102.88', open_count_today: 3 },
  session: { open: true, count: 1, business_day: '2026-11-24', sessions: [], session: null },
  inventory: { generated_at: '2026-11-24T09:12:00+11:00', low_stock_count: 2, items: [], threshold_source: { field: 'min_stock', rule: 'quantity <= min_stock', non_stock_excluded: true } },
};
const TOP_ITEMS = { scope: 'today', total_items: 3, top_items: [
  { rank: 1, product_id: 101, product_name: 'Espresso', units_sold: 45, revenue: '225.00', avg_unit_price: '5.00' },
  { rank: 2, product_id: 102, product_name: 'Cappuccino', units_sold: 30, revenue: '150.00', avg_unit_price: '5.00' },
  { rank: 3, product_id: 103, product_name: 'Latte', units_sold: 25, revenue: '125.00', avg_unit_price: '5.00' }] };
const MONTHLY = { months_requested: 6, periods: [{ period: '2026-05', label: 'Mon 2026-05', sale_count: 100, revenue: '5000.00', cash_sales: '2000.00', avg_basket: '50.00', mom_revenue: '10.00', mom_revenue_pct: 10.0 }], latest_period: '2026-06' };
const LOW_STOCK = { generated_at: '2026-11-24T09:12:00+11:00', threshold_source: { field: 'min_stock', rule: 'quantity <= min_stock', non_stock_excluded: true }, low_stock_count: 2, items: [
  { product_id: 104, product_name: 'Mocha', quantity_on_hand: 2, min_stock: 10, category: 'Coffee' },
  { product_id: 105, product_name: 'Flat White', quantity_on_hand: 4, min_stock: 8, category: 'Coffee' }] };
const BACKUP_STATUS = { backup_path_configured: true, last_backup_at: '2026-11-23T21:00:00Z', last_backup_at_local: '2026-11-24T08:00:00+11:00', last_backup_path: '/backups/eixn-20261124.dump' };

async function main() {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const errors = [];
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });

  await page.route('**/*', async (route) => {
    const req = route.request();
    const url = req.url();
    if (url.startsWith(BASE + '/api/')) {
      const path = url.replace(BASE, '');
      if (path === '/api/auth/me/') { await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ user: { id: 1, username: 'maya', role: 'admin' }, must_change_password: false, business_info_complete: true }) }); return; }
      if (path === '/api/dashboard/') { await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(OVERVIEW) }); return; }
      if (path.startsWith('/api/dashboard/sales/top/')) { await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(TOP_ITEMS) }); return; }
      if (path.startsWith('/api/dashboard/sales/monthly/')) { await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(MONTHLY) }); return; }
      if (path === '/api/dashboard/inventory/low-stock/') { await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(LOW_STOCK) }); return; }
      if (path === '/api/dashboard/backup/') { await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(BACKUP_STATUS) }); return; }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({}) });
      return;
    }
    await route.continue();
  });

  await page.goto(BASE + '/', { waitUntil: 'networkidle' });
  await page.waitForTimeout(800);

  const desktop = await page.evaluate(() => {
    const grid = document.querySelector('.dashboard-panels');
    const cs = getComputedStyle(grid);
    const cards = Array.from(grid.querySelectorAll('.mm-card'));
    return {
      cols: cs.gridTemplateColumns, cardCount: cards.length,
      cardOrder: cards.map(c => (c.textContent || '').trim().split(/\s+/).filter(Boolean).join(' ')),
      scrollW: grid.scrollWidth, clientW: grid.clientWidth,
      panelsGrid: grid.className,
    };
  });
  console.log('=== DESKTOP 1280w ==='); console.log(JSON.stringify(desktop, null, 2));
  const overflow = desktop.scrollW > desktop.clientW;
  console.log('HORIZONTAL OVERFLOW (desktop):', overflow);

  await page.setViewportSize({ width: 768, height: 1024 }); await page.waitForTimeout(300);
  const tablet = await page.evaluate(() => {
    const grid = document.querySelector('.dashboard-panels'); const cs = getComputedStyle(grid);
    return { cols: cs.gridTemplateColumns, scrollW: grid.scrollWidth, clientW: grid.clientWidth };
  });
  console.log('=== TABLET 768w ==='); console.log(JSON.stringify(tablet));

  await page.setViewportSize({ width: 375, height: 812 }); await page.waitForTimeout(300);
  const mobile = await page.evaluate(() => {
    const grid = document.querySelector('.dashboard-panels'); const cs = getComputedStyle(grid);
    return { cols: cs.gridTemplateColumns, scrollW: grid.scrollWidth, clientW: grid.clientWidth };
  });
  console.log('=== MOBILE 375w ==='); console.log(JSON.stringify(mobile));

  await page.screenshot({ path: '/tmp/layout-desktop.png' });
  await page.setViewportSize({ width: 768, height: 1024 }); await page.waitForTimeout(300); await page.screenshot({ path: '/tmp/layout-tablet.png' });
  await page.setViewportSize({ width: 375, height: 812 }); await page.waitForTimeout(300); await page.screenshot({ path: '/tmp/layout-mobile.png' });

  await browser.close();
  console.log('console errors:', errors.length ? errors : 'none');
}

main().catch(e => { console.error('FATAL', e); process.exit(1); });
