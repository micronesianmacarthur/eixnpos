import {
  IconCashRegister,
  IconLayoutDashboard,
  IconLock,
  IconPackages,
  IconReceipt2,
  IconSettings,
  IconTruck,
  IconUserShield,
  IconUsers,
  type TablerIcon,
} from "@tabler/icons-react";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { Component, type ErrorInfo, type PropsWithChildren, type ReactNode } from "react";
import { Link, Navigate } from "react-router";

import { DASHBOARD_PATH } from "./auth/guards";
import type { Role } from "./auth/session";
import { CloseScreen } from "./close/CloseScreen";
import { DashboardScreen } from "./dashboard/DashboardScreen";
import { AdjustmentListScreen } from "./inventory/AdjustmentListScreen";
import { AdjustmentScreen } from "./inventory/AdjustmentScreen";
import { InventoryScreen } from "./inventory/InventoryScreen";
import { OpeningStockScreen } from "./inventory/OpeningStockScreen";
import { ProductScreen } from "./inventory/ProductScreen";
import { ReceiveScreen } from "./inventory/ReceiveScreen";
import { RepackScreen } from "./inventory/RepackScreen";
import { VarianceReportScreen } from "./inventory/VarianceReportScreen";
import { Account } from "./screens/Account";
import { ChangePassword } from "./screens/ChangePassword";
import { Forbidden } from "./screens/Forbidden";
import { NotFound } from "./screens/NotFound";
import { ReceiptScreen } from "./screens/Receipt";
import { SignIn } from "./screens/SignIn";
import { SaleScreen } from "./sale/SaleScreen";
import { SalesManagerScreen } from "./salesManager/SalesManagerScreen";
import { CustomerListScreen } from "./customers/CustomerListScreen";
import { CustomerScreen } from "./customers/CustomerScreen";
import { SupplierListScreen } from "./suppliers/SupplierListScreen";
import { SupplierScreen } from "./suppliers/SupplierScreen";
import { SettingsScreen } from "./settings/SettingsScreen";
import { UserListScreen } from "./users/UserListScreen";
import { UserScreen } from "./users/UserScreen";

/**
 * The shell's navigation contract: the route table of frontend.md §2 and the flat menu of
 * base.md "Navigation", in one place so a screen card adds a row instead of inventing a route.
 *
 * Menu order is the declaration order of the entries that carry `menu`, so the two documents
 * cannot drift apart.
 */

/** Users and App Settings are Manager/Admin only (base.md "Visibility by role"). */
export const STAFF_ROLES = ["MANAGER", "ADMIN"] as const satisfies readonly Role[];

export type RouteGuard = "none" | "public" | "auth" | "staff";

export type RouteEntry = {
  path: string;
  /** The screen's title in the frame's header. */
  screen: string;
  /** The document that owns the screen, quoted on the placeholder until that card lands. */
  owner: string;
  guard: RouteGuard;
  element: ReactNode;
  menu?: { label: string; icon: TablerIcon };
};

export const ROUTE_TABLE: readonly RouteEntry[] = [
  // The bare address means the landing view: the shop types `host:port` and arrives on the
  // dashboard, and a signed-out visitor is then sent to sign-in by the frame's guard
  // (frontend.md §2-§3).
  {
    path: "/",
    screen: "Dashboard",
    owner: "docs/prd/dashboard.md",
    guard: "none",
    element: <Navigate to="/dashboard" replace />,
  },
  // `public` — outside the app frame: a signed-out visitor's route, which a signed-in caller is
  // sent past.
  {
    path: "/login",
    screen: "Sign in",
    owner: "docs/prd/users.md §3.1",
    guard: "public",
    element: <SignIn />,
  },
  // `auth` — inside the frame. The forced-change route is the one route the flag leaves open.
  {
    path: "/change-password",
    screen: "Change password",
    owner: "docs/prd/users.md §3.6",
    guard: "auth",
    element: <ChangePassword />,
  },
  {
    path: "/dashboard",
    screen: "Dashboard",
    owner: "docs/prd/dashboard.md",
    guard: "auth",
    element: <DashboardScreen />,
    menu: { label: "Dashboard", icon: IconLayoutDashboard },
  },
  // A trading session is not an authentication fact: the till carries the "signed in + session"
  // gate of §2 itself, as the session bar's prompt, because it is the screen that opens a session.
  {
    path: "/sale",
    screen: "Sale Screen",
    owner: "docs/prd/sales.md",
    guard: "auth",
    element: <SaleScreen />,
    menu: { label: "Sale Screen", icon: IconCashRegister },
  },
  {
    path: "/sales-manager",
    screen: "Sales Manager",
    owner: "docs/prd/sales-manager.md",
    guard: "auth",
    element: <SalesManagerScreen />,
    menu: { label: "Sales Manager", icon: IconReceipt2 },
  },
  {
    path: "/inventory",
    screen: "Inventory",
    owner: "docs/prd/inventory.md",
    guard: "auth",
    element: <InventoryScreen />,
    menu: { label: "Inventory", icon: IconPackages },
  },
  {
    path: "/inventory/products/:id",
    screen: "Product",
    owner: "docs/prd/inventory.md",
    guard: "auth",
    element: <ProductScreen />,
  },
  {
    path: "/inventory/receive",
    screen: "Receive stock",
    owner: "docs/prd/inventory.md",
    guard: "staff",
    element: <ReceiveScreen />,
  },
  // `/repack` and `/opening-stock` are top-level in §2's table, not children of `/inventory`.
  // Executing a repack is every signed-in role's business (inventory PRD §4.5, spec §8); only the
  // mapping write is manager/admin, and the screen gates that itself.
  {
    path: "/repack",
    screen: "Repack",
    owner: "docs/prd/inventory.md",
    guard: "auth",
    element: <RepackScreen />,
  },
  {
    path: "/opening-stock",
    screen: "Opening stock",
    owner: "docs/prd/inventory.md",
    guard: "staff",
    element: <OpeningStockScreen />,
  },
  // Any signed-in user may count; only a manager posts (inventory-adjustments.md).
  {
    path: "/inventory/adjustments",
    screen: "Stock counts",
    owner: "docs/prd/inventory-adjustments.md",
    guard: "auth",
    element: <AdjustmentListScreen />,
  },
  {
    path: "/inventory/adjustments/report",
    screen: "Variance report",
    owner: "docs/prd/inventory-adjustments.md",
    guard: "auth",
    element: <VarianceReportScreen />,
  },
  {
    path: "/inventory/adjustments/:id",
    screen: "Stock count",
    owner: "docs/prd/inventory-adjustments.md",
    guard: "auth",
    element: <AdjustmentScreen />,
  },
  {
    path: "/suppliers",
    screen: "Suppliers",
    owner: "docs/prd/suppliers.md",
    guard: "auth",
    element: <SupplierListScreen />,
    menu: { label: "Suppliers", icon: IconTruck },
  },
  // One supplier's page (suppliers spec §7). Reached from the list's View, so no menu entry:
  // the id in the path is what makes a supplier a URL a manager can send and a refresh can keep.
  {
    path: "/suppliers/:id",
    screen: "Supplier detail",
    owner: "docs/prd/suppliers.md",
    guard: "auth",
    element: <SupplierScreen />,
  },
  {
    path: "/customers",
    screen: "Customers",
    owner: "docs/prd/customers.md",
    guard: "auth",
    element: <CustomerListScreen />,
    menu: { label: "Customers", icon: IconUsers },
  },
  {
    path: "/customers/:id",
    screen: "Customer",
    owner: "docs/prd/customers.md",
    guard: "auth",
    element: <CustomerScreen />,
  },
  {
    path: "/users",
    screen: "Users",
    owner: "docs/prd/users.md §5",
    guard: "staff",
    element: <UserListScreen />,
    menu: { label: "Users", icon: IconUserShield },
  },
  // users spec §6 owns the detail route; frontend §2's table lists the area, not every screen.
  {
    path: "/users/:id",
    screen: "User",
    owner: "docs/prd/users.md §5.2",
    guard: "staff",
    element: <UserScreen />,
  },
  // The owner's own account and nothing else: reached from the user menu, never the flat menu
  // (users spec §6 — the menu is the only door to it).
  {
    path: "/account",
    screen: "My account",
    owner: "docs/prd/users.md §5.3",
    guard: "auth",
    element: <Account />,
  },
  {
    path: "/settings",
    screen: "App Settings",
    owner: "docs/prd/app-settings.md",
    guard: "staff",
    element: <SettingsScreen />,
    menu: { label: "App Settings", icon: IconSettings },
  },
  {
    path: "/close",
    screen: "Close Register",
    owner: "docs/prd/close.md",
    guard: "auth",
    element: <CloseScreen />,
    menu: { label: "Close Register", icon: IconLock },
  },
  {
    path: "/receipt/:number",
    screen: "Receipt",
    owner: "docs/spec/sales.md §7",
    guard: "auth",
    element: <ReceiptScreen />,
  },
  // The two routes with no guard at all (§2): the 403 page a role gate renders, and the not-found
  // page for an address that is not a screen.
  {
    path: "/403",
    screen: "Forbidden",
    owner: "docs/base.md “Navigation”",
    guard: "none",
    element: <Forbidden />,
  },
  {
    path: "*",
    screen: "Not found",
    owner: "docs/base.md “Navigation”",
    guard: "none",
    element: <NotFound />,
  },
];

/** The frame's routes: everything guarded by `auth` or `staff`. */
export const FRAME_ROUTES: readonly RouteEntry[] = ROUTE_TABLE.filter(
  (route) => route.guard === "auth" || route.guard === "staff",
);

/** The flat menu, in base.md's order, with the roles each area is visible to. */
export type MenuEntry = {
  path: string;
  label: string;
  icon: TablerIcon;
  roles: readonly Role[];
};

export const MENU_ENTRIES: readonly MenuEntry[] = ROUTE_TABLE.filter((route) => route.menu).map(
  (route) => ({
    path: route.path,
    label: route.menu!.label,
    icon: route.menu!.icon,
    roles: route.guard === "staff" ? STAFF_ROLES : (["CASHIER", "MANAGER", "ADMIN"] as const),
  }),
);

/** The title of the screen at `pathname`, longest matching pattern first. */
export function screenTitleFor(pathname: string): string | null {
  const matches = ROUTE_TABLE.filter((route) => matchRoute(route.path, pathname));
  const best = matches.reduce<RouteEntry | null>(
    (current, route) => (current === null || route.path.length > current.path.length ? route : current),
    null,
  );
  return best?.screen ?? null;
}

/** A tiny, dependency-free pattern match for `:param` segments — the table is the authority. */
export function matchRoute(pattern: string, pathname: string): boolean {
  const patternParts = pattern.split("/").filter(Boolean);
  const pathParts = pathname.split("/").filter(Boolean);
  if (patternParts.length !== pathParts.length) {
    return false;
  }
  return patternParts.every((part, index) => part.startsWith(":") || part === pathParts[index]);
}

/** What the boundary keeps instead of a white page when a screen throws while rendering. */
type ScreenFailure = { error: unknown; failed: boolean };

function failureMessage(error: unknown): string {
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return String(error);
}

/**
 * The one route-level boundary of frontend.md §7 "A crash is contained": a screen that throws
 * while rendering shows this in-shell panel instead of unmounting the frame into a white page.
 *
 * It wraps the routed element inside `App` (and therefore inside `AppShell`'s `<Outlet />`), so the
 * rail and the header survive; `App` keys it on the location, so a crash on one screen does not
 * poison the next. A failed *request* is §4's error table and never reaches here — this is for the
 * failures nobody planned, which is why there is no per-component `try`/`catch` either.
 */
export class ScreenErrorBoundary extends Component<PropsWithChildren, ScreenFailure> {
  state: ScreenFailure = { error: null, failed: false };

  static getDerivedStateFromError(error: unknown): ScreenFailure {
    return { error, failed: true };
  }

  componentDidCatch(error: unknown, info: ErrorInfo): void {
    // The panel says what the operator can act on; the console keeps the stack, so the crash is
    // reported rather than swallowed (frontend.md §7).
    console.error("A screen failed to render:", error, info.componentStack);
  }

  render(): ReactNode {
    if (!this.state.failed) {
      return <>{this.props.children}</>;
    }
    return (
      <Box component="section" role="alert" sx={{ maxWidth: 560, mx: "auto", py: { xs: 4, md: 8 } }}>
        <Stack spacing={2}>
          <Typography variant="overline" color="text.secondary">
            Screen error
          </Typography>
          <Typography variant="h4" component="h1">
            This screen failed.
          </Typography>
          <Typography variant="body2" color="text.secondary">
            {failureMessage(this.state.error)}
          </Typography>
          <Box>
            <Button component={Link} to={DASHBOARD_PATH} replace variant="contained">
              Back to the dashboard
            </Button>
          </Box>
        </Stack>
      </Box>
    );
  }
}
