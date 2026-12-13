import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { MENU_ENTRIES, ROUTE_TABLE } from "../navigation";
import { cashier, manager, renderApp, signedIn } from "../test/render";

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

  it("names the current area in the frame header", () => {
    renderApp({ route: "/users", session: signedIn(manager()) });

    expect(within(screen.getByRole("banner")).getByText("Users")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Users" })).toBeInTheDocument();
  });
});

describe("the route table", () => {
  it("declares every path of frontend.md §2 and nothing else", () => {
    expect(ROUTE_TABLE.map((route) => route.path)).toEqual([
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
      "/customers",
      "/customers/:id",
      "/users",
      // users spec §6 owns the detail screen (`/users` list + `/users/:id` detail); frontend §2
      // lists the area, and a deep link to one account must not be a 404.
      "/users/:id",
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
});
