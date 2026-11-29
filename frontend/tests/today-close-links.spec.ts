/**
 * Regression tests for the dashboard today-list close links (t_5cbc8083).
 *
 * Contract under test (decided on t_6ddaef8f, implemented by t_f57ffd96 +
 * t_a574e586 + t_d8deb21e):
 *   1. Every rendered `<a[href^="/close?session="]>` in the TODAY list points
 *      at the row's own `session_id`, and only rows the caller may actually
 *      close (server-sent `can_close: true`) render a link at all. A row the
 *      caller cannot operate is listed (managers see every shift) but must be
 *      read-only — no close link whatsoever.
 *   2. Following an accessible row's link resolves the CLOSE page against
 *      that exact session (`?session=<id>` -> GET /api/sessions/<id>/) and
 *      closing it POSTs to that same session's close endpoint — never to a
 *      sibling register's session.
 *
 * These are API-mocked Playwright tests in the existing dashboard/close e2e
 * pattern (same style as tests/dashboard-access.spec.ts and
 * tests/close.spec.ts): every /api request is intercepted and fulfilled
 * without a backend, so the tests exercise the real router, the real
 * SessionSummaryCard rows, the RequireOpenSession guard and the real
 * ClosePage — not the server's permission classes (those are covered by the
 * backend dashboard suite). No Playwright visual snapshots are produced or
 * compared here.
 */
import { expect, test, type Page, type Route } from '@playwright/test';

const BASE_URL = 'http://127.0.0.1:4173';

interface NetworkMonitor {
  external: string[];
  failed: string[];
  requests: Array<{ method: string; path: string; body?: string }>;
}

const AUTH_ME = {
  user: { id: 2, username: 'marta', role: 'manager' },
  must_change_password: false,
  business_info_complete: true,
};

const BUSINESS_INFO = {
  company_name: 'eixn Corner Store',
  phone: '555-0100',
  email: 'hello@eixn.test',
  address: '12 Market Street',
  website: 'https://eixn.example',
  backup_path: '/backup',
};

/**
 * Two open shifts for the business day on two registers. The caller (marta,
 * a manager) may operate register 1 ("Front") but register 2 ("Back") lists
 * only other cashiers, so the server marks session 12 `can_close: false`.
 * Managers still SEE every shift — visibility is unchanged; only the close
 * link is gated.
 */
const TODAY_SESSIONS = [
  {
    session_id: 11,
    register_name: 'Front',
    register: { id: 1, name: 'Front', identifier: 'front-1' },
    opened_at: '2026-11-29T08:00:00Z',
    opened_at_local: '2026-11-29 09:00',
    started_at: '2026-11-29T08:00:00Z',
    started_at_local: '2026-11-29 09:00',
    business_day: '2026-11-29',
    opened_by: { id: 2, username: 'marta', role: 'manager' },
    cashier: { id: 2, username: 'marta', role: 'manager' },
    cashiers: ['marta'],
    starting_cash: '100.00',
    can_close: true,
  },
  {
    session_id: 12,
    register_name: 'Back',
    register: { id: 2, name: 'Back', identifier: 'back-2' },
    opened_at: '2026-11-29T07:30:00Z',
    opened_at_local: '2026-11-29 08:30',
    started_at: '2026-11-29T07:30:00Z',
    started_at_local: '2026-11-29 08:30',
    business_day: '2026-11-29',
    opened_by: { id: 3, username: 'omar', role: 'cashier' },
    cashier: { id: 3, username: 'omar', role: 'cashier' },
    cashiers: ['omar'],
    starting_cash: '80.00',
    can_close: false,
  },
];

/** Session 11's detail payload — the object ClosePage renders for ?session=11. */
const SESSION_11_DETAIL = {
  id: 11,
  cashier: 2,
  starting_cash: '100.00',
  status: 'open',
  opened_at: '2026-11-29T08:00:00Z',
  closed_at: null,
  cash_counts: {},
  cash_removed: '0.00',
  expected_cash: '0.00',
  counted_cash: '0.00',
  variance: '0.00',
  sales_total: '0.00',
  notes: '',
};

const SESSION_11_SUMMARY = {
  session: {
    id: 11,
    cashier: 'marta',
    status: 'open',
    opened_at: '2026-11-29T08:00:00Z',
    closed_at: null,
  },
  summary: {
    sale_count: 0,
    item_count: 0,
    gross_sales: '0.00',
    discounts: '0.00',
    tax_total: '0.00',
    revenue: '0.00',
    cost_of_goods: '0.00',
    profit_loss: '0.00',
    profit_margin: 0,
    by_payment: {},
    by_category: {},
  },
  warnings: {
    invalid_sale_amounts: 0,
    invalid_line_amounts: 0,
    invalid_payment_amounts: 0,
  },
};

const OVERVIEW = {
  business_day: '2026-11-29',
  generated_at: '2026-11-29T09:12:00+11:00',
  business_timezone: 'Pacific/Noumea',
  period: {
    scope: 'today',
    start: '2026-11-29T00:00:00+11:00',
    end: '2026-11-29T09:12:00+11:00',
  },
  today: {
    sales_count: 0,
    revenue: '0.00',
    cash_sales: '0.00',
    invoice_count: 0,
    invoice_total: '0.00',
    void_count: 0,
    refund_count: 0,
    avg_basket: '0.00',
    open_count_today: 2,
  },
  session: {
    open: true,
    count: 2,
    business_day: '2026-11-29',
    sessions: TODAY_SESSIONS,
    session: TODAY_SESSIONS[0],
  },
  inventory: {
    generated_at: '2026-11-29T09:12:00+11:00',
    low_stock_count: 0,
    items: [],
    threshold_source: {
      field: 'min_stock',
      rule: 'quantity <= min_stock',
      non_stock_excluded: true,
    },
  },
};

const TOP_ITEMS = { scope: 'today', total_items: 0, top_items: [] };
const MONTHLY = { months_requested: 6, periods: [], latest_period: null };
const LOW_STOCK = {
  generated_at: '2026-11-29T09:12:00+11:00',
  threshold_source: {
    field: 'min_stock',
    rule: 'quantity <= min_stock',
    non_stock_excluded: true,
  },
  low_stock_count: 0,
  items: [],
};
const BACKUP_STATUS = {
  backup_path_configured: true,
  last_backup_at: '2026-11-28T21:00:00Z',
  last_backup_at_local: '2026-11-29T08:00:00+11:00',
  last_backup_path: '/backups/eixn-20261129.dump',
};

function json(data: unknown, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(data) };
}

async function installApiMocks(page: Page): Promise<NetworkMonitor> {
  const monitor: NetworkMonitor = { external: [], failed: [], requests: [] };

  page.on('requestfailed', (request) => {
    const url = new URL(request.url());
    if (url.origin === BASE_URL) {
      monitor.failed.push(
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
    if (url.origin !== BASE_URL) {
      monitor.external.push(url.href);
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
      await route.fulfill(json(AUTH_ME));
      return;
    }
    if (path === '/api/business/') {
      await route.fulfill(json(BUSINESS_INFO));
      return;
    }
    if (path === '/api/dashboard/') {
      await route.fulfill(json(OVERVIEW));
      return;
    }
    if (path === '/api/dashboard/sales/top/') {
      await route.fulfill(json(TOP_ITEMS));
      return;
    }
    if (path === '/api/dashboard/sales/monthly/') {
      await route.fulfill(json(MONTHLY));
      return;
    }
    if (path === '/api/dashboard/inventory/low-stock/') {
      await route.fulfill(json(LOW_STOCK));
      return;
    }
    if (path === '/api/dashboard/backup/') {
      await route.fulfill(json(BACKUP_STATUS));
      return;
    }
    if (path === '/api/sessions/current/') {
      // The RequireOpenSession guard resolves the caller's default register
      // (register 1, the accessible one) — it holds open session 11.
      await route.fulfill(
        json({
          open: true,
          sessionId: '11',
          startedAt: '2026-11-29T08:00:00Z',
          startingCash: '100.00',
          register: 1,
          day: '2026-11-29',
        }),
      );
      return;
    }
    if (path === '/api/sessions/11/') {
      await route.fulfill(json(SESSION_11_DETAIL));
      return;
    }
    if (path === '/api/sessions/12/') {
      // Session 12 must never even be requested by the UI; if it is, fail
      // loudly rather than silently answer with a sibling's shift.
      await route.fulfill(json({ detail: 'Not found.' }, 404));
      return;
    }
    if (path === '/api/sessions/11/summary/' && method === 'GET') {
      await route.fulfill(json(SESSION_11_SUMMARY));
      return;
    }
    if (path === '/api/sessions/11/close/' && method === 'POST') {
      await route.fulfill(
        json({ ...SESSION_11_DETAIL, status: 'closed', counted_cash: '100.00' }),
      );
      return;
    }
    if (path === '/api/sales/') {
      await route.fulfill(json([]));
      return;
    }
    if (path === '/api/products/' || path === '/api/customers/' || path === '/api/suppliers/') {
      await route.fulfill(json([]));
      return;
    }

    await route.fulfill(json({ detail: `No mock for ${method} ${path}` }, 404));
  });

  return monitor;
}

function expectNoNetworkIssues(monitor: NetworkMonitor) {
  expect(monitor.external, `external requests: ${monitor.external.join(', ')}`).toEqual([]);
  expect(monitor.failed, `failed requests: ${monitor.failed.join(', ')}`).toEqual([]);
}

/**
 * Every today-list close link, keyed by the register name shown in its row.
 * Rows live in `.dashboard-session-list-item` (multi-shift list) or the
 * single-session header; either way each row renders exactly one optional
 * `.dashboard-session-close` anchor.
 */
async function closeLinksByRow(page: Page): Promise<Record<string, string>> {
  return page.evaluate(() => {
    const rows = Array.from(
      document.querySelectorAll<HTMLElement>('.dashboard-session-list-item'),
    );
    const map: Record<string, string> = {};
    for (const row of rows) {
      const name = row.querySelector('.dashboard-session-subtitle')?.textContent ?? '';
      const register = /Register ([^·]+?)(?: ·|$)/.exec(name)?.[1]?.trim() ?? '';
      const link = row.querySelector<HTMLAnchorElement>('a[href^="/close?session="]');
      map[register] = link ? link.getAttribute('href') ?? '' : '';
    }
    return map;
  });
}

test('today list: only the accessible register row carries a close link, and it closes its own session', async ({
  page,
}) => {
  const monitor = await installApiMocks(page);
  await page.goto(`${BASE_URL}/`);
  await expect(page.getByRole('heading', { level: 1, name: 'Dashboard' })).toBeVisible();
  await expect(page.locator('.dashboard-session-list-item')).toHaveCount(2);

  // Row-level assertion: the accessible register's row shows a close link
  // pointing at its OWN session; the excluded register's row shows none.
  const links = await closeLinksByRow(page);
  expect(links['Front']).toBe('/close?session=11');
  expect(links['Back']).toBe('');

  // Follow the accessible row's link into the close flow.
  await page
    .locator('.dashboard-session-list-item')
    .filter({ hasText: 'Register Front' })
    .locator('a[href^="/close?session="]')
    .click();
  await expect(page).toHaveURL(/\/close\?session=11$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Close' })).toBeVisible();

  // ClosePage resolved the TARGET session (?session=11), not the fallback.
  const detailFetch = monitor.requests.find(
    (r) => r.method === 'GET' && r.path === '/api/sessions/11/',
  );
  expect(detailFetch, 'close page must fetch the ?session= target').toBeTruthy();

  // Drive the real close flow to its final step and close it.
  await page.getByRole('button', { name: 'Continue to Summary' }).click();
  await page.getByRole('button', { name: 'Continue to Close & Backup' }).click();
  await page.getByRole('button', { name: 'Close Session & Print Z-Report' }).click();
  await expect(page.locator('.close-closed-notice')).toContainText('Session closed');

  // The close POST targeted exactly that session; the excluded register's
  // session 12 was never loaded or closed by this caller.
  const closeReq = monitor.requests.find(
    (r) => r.method === 'POST' && /\/api\/sessions\/\d+\/close\/$/.test(r.path),
  );
  expect(closeReq?.path).toBe('/api/sessions/11/close/');
  expect(
    monitor.requests.some((r) => r.method === 'POST' && r.path === '/api/sessions/12/close/'),
    'must never close the excluded register session',
  ).toBe(false);
  expect(
    monitor.requests.some((r) => r.method === 'GET' && r.path === '/api/sessions/12/'),
    'excluded register session must never even be loaded',
  ).toBe(false);

  expectNoNetworkIssues(monitor);
});

test('today list: every close link points at its own row session and non-closable rows render no link', async ({
  page,
}) => {
  const monitor = await installApiMocks(page);
  await page.goto(`${BASE_URL}/`);
  await expect(page.getByRole('heading', { level: 1, name: 'Dashboard' })).toBeVisible();
  await expect(page.locator('.dashboard-session-list-item')).toHaveCount(2);

  // Invariant scan over the rendered today list: every close link's href
  // resolves (well-formed target) and equals the row's own session_id.
  const rendered = await page
    .locator('.dashboard-session-list-item')
    .evaluateAll((rows) =>
      rows.map((row) => ({
        register:
          /Register ([^·]+?)(?: ·|$)/
            .exec(row.querySelector('.dashboard-session-subtitle')?.textContent ?? '')
            ?.[1]?.trim() ?? '',
        href:
          row.querySelector<HTMLAnchorElement>('a[href^="/close?session="]')
            ?.getAttribute('href') ?? null,
      })),
    );
  const expected: Record<string, string | null> = {
    Front: '/close?session=11',
    Back: null, // can_close=false -> no close link at all (read-only row)
  };
  for (const row of rendered) {
    expect(row.href, `close link for register ${row.register}`).toBe(expected[row.register]);
  }
  // Exactly one link exists in the whole today list — the closable row's.
  await expect(page.locator('a[href^="/close?session="]')).toHaveCount(1);

  // No previous-day rows in this fixture, so no other /close link can exist.
  expectNoNetworkIssues(monitor);
});
