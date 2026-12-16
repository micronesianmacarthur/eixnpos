import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { apiUrl, server } from "./test/msw";
import { manager, renderApp, signedIn } from "./test/render";
import { SUPPLIER_PAGE } from "./test/suppliers";

/**
 * frontend.md §7 "A crash is contained": a screen that throws while rendering must not take the
 * app with it.
 *
 * The failure the dogfood pass found is mocked at the component boundary — a customer screen that
 * throws the way `<Money>` did when `parseMoney` called `.trim()` on a numeric `total_cost`. What
 * is under test is the shell's containment, not the customer screen, so the throw is the seam.
 */
const failing = vi.hoisted(() => ({ message: "total_cost.trim is not a function" }));

vi.mock("./customers/CustomerScreen", () => ({
  CustomerScreen: function ThrowingCustomerScreen() {
    throw new Error(failing.message);
  },
}));

/** The panel's own heading — never the frame header's screen name. */
function screenFailedPanel(): HTMLElement {
  return screen.getByRole("heading", { name: "This screen failed." });
}

describe("a screen that throws stays inside the shell", () => {
  it("shows the in-shell panel and keeps the rail, the header and the stack", () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});

    renderApp({ route: "/customers/1", session: signedIn(manager()) });

    expect(screenFailedPanel()).toBeInTheDocument();
    expect(screen.getByText(failing.message)).toBeInTheDocument();

    // The frame survived: the rail still carries every area and the header still names the route.
    expect(screen.getByRole("navigation", { name: "Main navigation" })).toBeInTheDocument();
    expect(within(screen.getByRole("navigation")).getAllByRole("link")).toHaveLength(9);
    expect(within(screen.getByRole("banner")).getByText("Customer")).toBeInTheDocument();

    // The crash is reported, not swallowed: the console gets the error and its stack.
    const reported = logged.mock.calls.find((call) => call[0] === "A screen failed to render:");
    expect(reported).toBeDefined();
    const error = reported?.[1] as Error;
    expect(error.message).toBe(failing.message);
    expect(error.stack).toContain(`Error: ${failing.message}`);
    expect(reported?.[2]).toContain("ThrowingCustomerScreen");
  });

  it("lands on the dashboard from the panel, and the next screen renders normally", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const user = userEvent.setup();

    renderApp({ route: "/customers/1", session: signedIn(manager()), withProbe: true });
    await user.click(screen.getByRole("link", { name: "Back to the dashboard" }));

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/dashboard"));
    expect(
      screen.queryByRole("heading", { name: "This screen failed." }),
    ).not.toBeInTheDocument();
    expect(await screen.findByRole("heading", { level: 1, name: "Dashboard" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Main navigation" })).toBeInTheDocument();
  });

  it("clears the failure when the rail moves to another screen", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    server.use(http.get(apiUrl("/suppliers"), () => HttpResponse.json(SUPPLIER_PAGE)));
    const user = userEvent.setup();

    renderApp({ route: "/customers/1", session: signedIn(manager()), withProbe: true });
    await user.click(
      within(screen.getByRole("navigation")).getByRole("link", { name: "Suppliers" }),
    );

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/suppliers"));
    expect(
      screen.queryByRole("heading", { name: "This screen failed." }),
    ).not.toBeInTheDocument();
    expect(await screen.findByRole("heading", { level: 1, name: "Suppliers" })).toBeInTheDocument();
  });
});
