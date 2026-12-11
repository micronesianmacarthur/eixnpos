import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { cashier, manager, renderApp, signedIn } from "../test/render";

describe("/403 and the not-found route", () => {
  it("renders the 403 page on a direct URL, even with no session", () => {
    renderApp({ route: "/403", session: { status: "anonymous" } });

    expect(
      screen.getByRole("heading", { level: 1, name: "You are not allowed to do that" }),
    ).toBeInTheDocument();
    expect(screen.getByText("403")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to the dashboard" })).toBeInTheDocument();
  });

  it("renders the 403 page for a cashier's direct URL into a staff area, never a silent redirect", () => {
    renderApp({ route: "/users", session: signedIn(cashier()), withProbe: true });

    expect(
      screen.getByRole("heading", { level: 1, name: "You are not allowed to do that" }),
    ).toBeInTheDocument();
    // The address stays where the caller went, and the staff screen is not rendered — the frame
    // stays, so the caller can move on to an area their role does cover.
    expect(screen.getByTestId("location")).toHaveTextContent("/users");
    expect(screen.queryByRole("heading", { level: 1, name: "Users" })).not.toBeInTheDocument();
    expect(screen.queryAllByRole("link", { name: "Users" })).toHaveLength(0);
  });

  it("renders the 403 page for a cashier's direct URL into a staff-only stock flow", () => {
    renderApp({ route: "/inventory/receive", session: signedIn(cashier()), withProbe: true });

    expect(
      screen.getByRole("heading", { level: 1, name: "You are not allowed to do that" }),
    ).toBeInTheDocument();
    // The address stays put; the stock screen never renders.
    expect(screen.getByTestId("location")).toHaveTextContent("/inventory/receive");
    expect(
      screen.queryByRole("heading", { level: 1, name: "Receive stock" }),
    ).not.toBeInTheDocument();
  });

  it("lets a manager into the same area", () => {
    renderApp({ route: "/settings", session: signedIn(manager()) });

    expect(screen.getByRole("heading", { level: 1, name: "App Settings" })).toBeInTheDocument();
  });

  it("renders the not-found page for an address that is not a screen", () => {
    renderApp({ route: "/there-is-no-such-screen", session: { status: "anonymous" } });

    expect(screen.getByRole("heading", { level: 1, name: "Page not found" })).toBeInTheDocument();
    expect(screen.getByText("404")).toBeInTheDocument();
  });
});
