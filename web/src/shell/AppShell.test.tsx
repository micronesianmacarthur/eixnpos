import { screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { MENU_ENTRIES, ROUTE_TABLE } from "../navigation";
import { apiRefusal, apiUrl, server } from "../test/msw";
import { cashier, manager, renderApp, renderLiveApp, signedIn } from "../test/render";

const EXPECTED_ORDER = [
  "Dashboard",
  "Sale Screen",
  "Sales Manager",
  "Inventory",
  "Suppliers",
  "Customers",
  "Users",
  "App Settings",
  "Close Register",
];

function menuLinks(): HTMLElement[] {
  return within(screen.getByRole("navigation")).getAllByRole("link");
}

describe("the app frame and its flat menu", () => {
  it("shows base.md's nine areas, in that order, for a manager", () => {
    renderApp({ route: "/dashboard", session: signedIn(manager()) });

    expect(menuLinks().map((link) => link.textContent?.trim())).toEqual(EXPECTED_ORDER);
  });

  it("hides Users and App Settings from a cashier and keeps the other seven", () => {
    renderApp({ route: "/dashboard", session: signedIn(cashier()) });

    expect(menuLinks().map((link) => link.textContent?.trim())).toEqual(
      EXPECTED_ORDER.filter((label) => label !== "Users" && label !== "App Settings"),
    );
  });

  it("marks the current area, and only that one, in the expanded menu", () => {
    renderApp({ route: "/inventory", session: signedIn(manager()) });

    const current = menuLinks().filter((link) => link.getAttribute("aria-current") === "page");
    expect(current).toHaveLength(1);
    expect(current[0]).toHaveTextContent("Inventory");
  });

  it("collapses to an icon-only rail, keeps the accessible name, and remembers it per device", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/dashboard", session: signedIn(manager()) });

    await user.click(screen.getByRole("button", { name: "Collapse menu" }));

    // The labels are gone from the rail but every entry is still a named link.
    expect(screen.queryByText("Sales Manager")).not.toBeInTheDocument();
    const links = menuLinks();
    expect(links).toHaveLength(9);
    expect(links[0]).toHaveAccessibleName("Dashboard");
    expect(window.localStorage.getItem("eixnpos.sidebar.collapsed")).toBe("true");
    expect(screen.getByRole("button", { name: "Expand menu" })).toBeInTheDocument();
  });

  it("toggles the theme and stores the choice on the device, never server-side", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/dashboard", session: signedIn(manager()) });

    expect(window.localStorage.getItem("eixnpos.theme")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Switch to dark theme" }));

    expect(window.localStorage.getItem("eixnpos.theme")).toBe("dark");
    expect(screen.getByRole("button", { name: "Switch to light theme" })).toBeInTheDocument();
  });

  it("renders no remote image: the sidebar's vendor avatar stays off", () => {
    renderApp({ route: "/dashboard", session: signedIn(manager()) });

    expect(document.querySelector("img")).toBeNull();
  });

  it("heads the rail with the product wordmark, linked to the dashboard", () => {
    renderApp({ route: "/inventory", session: signedIn(manager()) });

    const brand = screen.getByRole("link", { name: "eixnPOS — Dashboard" });
    expect(brand).toHaveTextContent("eixnPOS");
    expect(brand).toHaveAttribute("href", "/dashboard");
  });

  it("keeps the wordmark's accessible name in the icon-only rail", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/dashboard", session: signedIn(manager()) });

    await user.click(screen.getByRole("button", { name: "Collapse menu" }));

    const brand = screen.getByRole("link", { name: "eixnPOS — Dashboard" });
    expect(brand).not.toHaveTextContent("eixnPOS");
  });

  it("names the current area in the frame header", () => {
    renderApp({ route: "/users", session: signedIn(manager()) });

    expect(within(screen.getByRole("banner")).getByText("Users")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Users" })).toBeInTheDocument();
  });

  it("takes the bare address to the dashboard (frontend.md §2)", () => {
    renderApp({ route: "/", withProbe: true });

    expect(screen.getByTestId("location")).toHaveTextContent("/dashboard");
  });

  it("sends a signed-out visitor from the bare address to sign-in, meaning the dashboard", () => {
    renderApp({ route: "/", session: { status: "anonymous" }, withProbe: true });

    expect(screen.getByTestId("location")).toHaveTextContent("/login?returnTo=%2Fdashboard");
  });

  it("returns to /login after a successful sign out (frontend.md §3)", async () => {
    let signedInNow = true;
    server.use(
      http.get(apiUrl("/auth/me"), () =>
        signedInNow
          ? HttpResponse.json(manager())
          : apiRefusal(401, "unauthenticated", "You are signed out."),
      ),
      http.post(apiUrl("/auth/logout"), () => {
        signedInNow = false;
        return new HttpResponse(null, { status: 204 });
      }),
    );

    const user = userEvent.setup();
    renderLiveApp({ route: "/dashboard" });

    // Sign out lives in the user menu (users spec §6): open it first.
    await user.click(await screen.findByRole("button", { name: "Mary Manager" }));
    await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/login"));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });
});

describe("the top bar's user menu", () => {
  it("opens from the display name and shows the identity block", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/dashboard", session: signedIn(manager()) });

    const trigger = screen.getByRole("button", { name: "Mary Manager" });
    expect(trigger).toHaveAttribute("aria-haspopup", "menu");
    expect(trigger).toHaveAttribute("aria-expanded", "false");

    await user.click(trigger);

    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const menu = screen.getByRole("menu");
    expect(within(menu).getByText("Mary Manager")).toBeInTheDocument();
    expect(within(menu).getByText("mary.manager")).toBeInTheDocument();
    expect(within(menu).getByText("Manager")).toBeInTheDocument();
  });

  it("offers App Settings to a manager, linking to /settings", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/dashboard", session: signedIn(manager()) });

    await user.click(screen.getByRole("button", { name: "Mary Manager" }));

    const settings = await screen.findByRole("menuitem", { name: "App Settings" });
    expect(settings).toHaveAttribute("href", "/settings");
  });

  it("hides App Settings from a cashier", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/dashboard", session: signedIn(cashier()) });

    await user.click(screen.getByRole("button", { name: "Carl Cashier" }));

    const menu = screen.getByRole("menu");
    expect(within(menu).queryByRole("menuitem", { name: "App Settings" })).not.toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "Sign out" })).toBeInTheDocument();
  });

  it("offers My account to every role, above App Settings", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/dashboard", session: signedIn(manager()) });

    await user.click(screen.getByRole("button", { name: "Mary Manager" }));

    const items = screen
      .getAllByRole("menuitem")
      .map((item) => item.textContent?.trim());
    expect(items).toEqual(["My account", "App Settings", "Sign out"]);
    expect(screen.getByRole("menuitem", { name: "My account" })).toHaveAttribute(
      "href",
      "/account",
    );
  });

  it("lands a cashier on /account, with no App Settings above it", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/dashboard", session: signedIn(cashier()), withProbe: true });

    await user.click(screen.getByRole("button", { name: "Carl Cashier" }));

    const items = screen
      .getAllByRole("menuitem")
      .map((item) => item.textContent?.trim());
    expect(items).toEqual(["My account", "Sign out"]);

    await user.click(screen.getByRole("menuitem", { name: "My account" }));

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/account"));
    expect(screen.getByRole("heading", { level: 1, name: "My account" })).toBeInTheDocument();
    expect(screen.getByText("carl.cashier")).toBeInTheDocument();
  });

  it("closes on Escape and returns focus to the trigger", async () => {
    const user = userEvent.setup();
    renderApp({ route: "/dashboard", session: signedIn(manager()) });

    const trigger = screen.getByRole("button", { name: "Mary Manager" });
    await user.click(trigger);
    expect(screen.getByRole("menu")).toBeInTheDocument();

    await user.keyboard("{Escape}");

    await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
    await waitFor(() => expect(trigger).toHaveFocus());
  });
});

describe("the fixed shell (frontend.md §7)", () => {
  it("is one clipped viewport tall, with the routed area as its only scroller", () => {
    renderApp({ route: "/inventory", session: signedIn(manager()) });

    const main = screen.getByRole("main");
    const column = main.parentElement as HTMLElement;
    const shell = column.parentElement as HTMLElement;

    // A viewport tall and clipped, so the window never scrolls. jsdom resolves both `vh` and
    // `dvh` to the viewport height, so the unit is asserted against the injected rule: `dvh`,
    // not `vh`, keeps the header on screen while a mobile browser's toolbar is showing.
    expect(getComputedStyle(shell).height).toBe(`${window.innerHeight}px`);
    const css = Array.from(document.styleSheets)
      .flatMap((sheet) => Array.from(sheet.cssRules))
      .map((rule) => rule.cssText)
      .join("\n");
    expect(css).toContain("100dvh");
    expect(getComputedStyle(shell).overflow).toBe("hidden");
    // A flex child needs `min-height: 0` to shrink to its parent; without it the column keeps its
    // content's height and `main` never gets a scrollbar.
    expect(getComputedStyle(column).minHeight).toBe("0px");
    expect(getComputedStyle(main).minHeight).toBe("0px");
    expect(getComputedStyle(main).overflowY).toBe("auto");
    // The header is held by the layout, not by `position: sticky`.
    expect(getComputedStyle(screen.getByRole("banner")).position).toBe("static");
  });
});

describe("the route table", () => {
  it("declares every path of frontend.md §2 and nothing else", () => {
    expect(ROUTE_TABLE.map((route) => route.path)).toEqual([
      "/",
      "/login",
      "/change-password",
      "/dashboard",
      "/sale",
      "/sales-manager",
      "/inventory",
      "/inventory/products/:id",
      "/inventory/receive",
      "/repack",
      "/opening-stock",
      "/inventory/adjustments",
      "/inventory/adjustments/report",
      "/inventory/adjustments/:id",
      "/suppliers",
      // suppliers spec §7: one supplier is a page in the path, reached from the list's View.
      "/suppliers/:id",
      "/customers",
      "/customers/:id",
      "/users",
      // users spec §6 owns the detail screen (`/users` list + `/users/:id` detail); frontend §2
      // lists the area, and a deep link to one account must not be a 404.
      "/users/:id",
      // The owner's own account (users spec §6): reached from the user menu, not the flat menu.
      "/account",
      "/settings",
      "/close",
      "/receipt/:number",
      "/403",
      "*",
    ]);
  });

  it("takes the menu straight from the table, with Users and App Settings staff-only", () => {
    expect(MENU_ENTRIES.map((entry) => entry.label)).toEqual(EXPECTED_ORDER);
    const staffOnly = MENU_ENTRIES.filter((entry) => !entry.roles.includes("CASHIER"));
    expect(staffOnly.map((entry) => entry.label)).toEqual(["Users", "App Settings"]);
  });

  it("guards /repack with auth, so every role may execute (inventory spec §8)", () => {
    // Only the mapping write is manager/admin; the screen hides that itself.
    expect(ROUTE_TABLE.find((route) => route.path === "/repack")?.guard).toBe("auth");
  });
});
