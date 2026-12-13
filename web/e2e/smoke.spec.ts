/**
 * The e2e smoke — frontend.md §9: "Playwright joins when the sale screen exists: one end-to-end
 * path (sign in, ring a sale, void it) as the smoke test CI can run."
 *
 * The path, as the card words it: **sign in, open a session, ring a cash sale, void it** against
 * a running backend with a seeded database (see playwright.config.ts for what must already be
 * running, and what stays outside the suite: real shop-LAN connectivity, the CSP in the deployed
 * image, and printing — out of scope in v1).
 */
import { expect, test } from "@playwright/test";

const PRODUCT = {
  name: "E2E TEST COFFEE",
  kind: "STOCKED",
  is_pass_through: false,
  retail_price: "5.00",
  cost_price: "2.00",
  min_stock_level: "0.000",
};

/** Node's fetch joins every Set-Cookie into one string; only name=value pairs may go back. */
function cookiePairs(rawSetCookie: string): string {
  return rawSetCookie
    .split(/,(?=[^;]+?=)/) // a comma before the next name=value is a new cookie, not an expires date
    .map((c) => c.trim())
    .filter((c) => /^(csrftoken|sessionid)=/.test(c))
    .map((c) => c.split(";")[0])
    .join("; ");
}

/** Seed the one product the path rings, and stock it — idempotent enough for a dev database. */
async function seedProduct(baseURL: string) {
  const login = await fetch(`${baseURL}/api/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: "manager", secret: "manager" }),
  });
  expect(login.status).toBeLessThan(300);
  const cookie = cookiePairs(login.headers.get("set-cookie") ?? "");
  const csrf = /csrftoken=([^;]+)/.exec(cookie)?.[1] ?? "";

  const found = await fetch(
    `${baseURL}/api/products/search?search=${encodeURIComponent("E2E TEST COFFEE")}`,
    { headers: { Cookie: cookie } },
  );
  const hits = (await found.json()) as Array<{ id: number; on_hand_qty: string }>;
  let productId: number;
  if (hits.length > 0) {
    productId = hits[0]!.id;
  } else {
    const created = await fetch(`${baseURL}/api/products`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: cookie, "X-CSRFToken": csrf },
      body: JSON.stringify(PRODUCT),
    });
    productId = ((await created.json()) as { id: number }).id;
  }
  // Stock it whenever the drawer has none — the path rings one unit, so "0 on hand" is a 422.
  if (!Number(hits[0]?.on_hand_qty ?? "0")) {
    const stocked = await fetch(`${baseURL}/api/products/${productId}/opening-stock`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Cookie: cookie, "X-CSRFToken": csrf },
      body: JSON.stringify({ qty: "10.000", unit_cost: "2.00", note: "E2E smoke seed" }),
    });
    expect(stocked.status, "opening-stock must stock the seeded product").toBeLessThan(300);
  }
  return { cookie, csrf, productId };
}

test("sign in, open a session, ring a cash sale, void it", async ({ page, baseURL }) => {
  const seed = await seedProduct(baseURL!);
  expect(seed.productId, "the seeded product must exist for the path to ring it").toBeGreaterThan(0);

  // The path: sign in. /login's GET plants the CSRF cookie the SPA's own POSTs echo.
  await page.goto("/login");
  await page.getByLabel("Username").fill("manager");
  await page.getByLabel("Secret").fill("manager");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Dashboard" })).toBeVisible();

  // …open a session.
  await page.goto("/sale");
  const bar = page.getByTestId("session-bar");
  await expect(bar).toBeVisible();
  // The bar resolves /api/session/current async — wait for either answer, not a snapshot.
  const noSession = page.getByTestId("no-session");
  const sessionRef = page.getByTestId("session-ref");
  await expect(noSession.or(sessionRef)).toBeVisible();
  if (await noSession.isVisible()) {
    await page.getByRole("button", { name: "Open session" }).click();
    const dialog = page.getByRole("dialog", { name: "Open trading session" });
    await expect(dialog).toBeVisible();
    // The dialog's transition and its suggested-float read must both settle before the click —
    // clicking mid-transition lands on the backdrop and closes the dialog without a POST.
    await expect(dialog.getByLabel("Opening float")).not.toHaveValue("");
    await dialog.getByRole("button", { name: "Open session" }).click();
  }
  await expect(sessionRef).toBeVisible();
  const saleRef = (await sessionRef.textContent())!;
  expect(saleRef).toMatch(/^S-\d+$/);

  // …ring a cash sale: find the seeded coffee, one line, cash tender (the panel opens on F4).
  await page.getByLabel("Search products").fill("E2E TEST COFFEE");
  const hit = page.getByTestId(/search-hit-/).first();
  await hit.waitFor();
  await hit.click();
  const total = (await page.getByTestId("cart-total").textContent())!;
  expect(total).toMatch(/\$/);
  await page.keyboard.press("F4");
  const tenders = page.getByRole("dialog", { name: "Tenders" });
  await tenders.getByLabel("Cash amount").fill(total.trim().replace(/[^0-9.]/g, ""));
  await tenders.getByRole("button", { name: /Complete sale/ }).click();
  await expect(page.getByTestId("receipt-title")).toBeVisible();
  const number = /receipt\/(\d+)/.exec(page.url())?.[1];
  expect(number, "the till hands over to the receipt for the sale it just made").toBeTruthy();

  // …void it, from the hand-off the sales-manager screen starts (void mode reads the hand-off).
  await page.goto(`/sale?mode=void&sale=${number}`);
  await expect(page.getByTestId("void-sale-number")).toBeVisible();
  await page.getByLabel(/^Reason/).fill("E2E SMOKE VOID");
  await page.getByRole("button", { name: /Void this sale/ }).click();
  await expect(page).toHaveURL(new RegExp(`/receipt/${number}`));
  await expect(page.getByTestId("receipt-title")).toContainText(/RECEIPT/);
});
