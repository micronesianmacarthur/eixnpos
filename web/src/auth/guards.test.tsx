import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { cashier, manager, renderApp, signedIn } from "../test/render";

describe("the shell's guards (frontend.md §3)", () => {
  it("sends a signed-out visitor to /login with the path they wanted", () => {
    renderApp({ route: "/inventory/products/12?tab=stock", session: { status: "anonymous" }, withProbe: true });

    expect(screen.getByTestId("location")).toHaveTextContent(
      "/login?returnTo=%2Finventory%2Fproducts%2F12%3Ftab%3Dstock",
    );
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Sign in");
  });

  it("forces /change-password when the account must change it, whatever the target", () => {
    renderApp({
      route: "/dashboard",
      session: signedIn(cashier({ must_change_password: true })),
      withProbe: true,
    });

    expect(screen.getByTestId("location")).toHaveTextContent("/change-password");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Change password");
  });

  it("sends a signed-in visitor on from /login to the dashboard, never back to returnTo", () => {
    renderApp({ route: "/login?returnTo=%2Fclose", session: signedIn(manager()), withProbe: true });

    expect(screen.getByTestId("location")).toHaveTextContent("/dashboard");
  });

  it("puts a forced password change ahead of the dashboard a signed-in visitor would land on", () => {
    renderApp({
      route: "/login",
      session: signedIn(manager({ must_change_password: true })),
      withProbe: true,
    });

    expect(screen.getByTestId("location")).toHaveTextContent("/change-password");
  });

  it("says the server is unreachable instead of pretending the caller is signed out", () => {
    renderApp({ route: "/dashboard", session: { status: "unavailable", message: "Timed out." } });

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Can't reach the server");
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
  });

  it("waits, rather than flashing a login screen, while the session is still loading", () => {
    renderApp({ route: "/dashboard", session: { status: "loading" } });

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Signing you in…");
  });
});
