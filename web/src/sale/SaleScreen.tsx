/**
 * `/sale` — the till (PRD §2-§7, §9, §11; frontend.md §2, §6).
 *
 * The screen's job is the cart: the session bar proves a session is open, the right column adds
 * products, the left column edits them, the tender panel (F4) splits the payment, and completion
 * turns the whole thing into a sale the server writes. Everything here is a seam onto something
 * already built — `apiFetch` for transport, TanStack Query for server state, `parseMoney`/
 * `formatMoney` for money, the query layer's `Resource` policy for freshness.
 *
 * Three things this screen deliberately does not do:
 *
 * 1. **It does not compute a sale.** The footer's figures and the tender split's due/change are
 *    hints; the authoritative subtotal, tax, discount, total and tenders arrive in the completion
 *    response and are what `/receipt/:number` renders (frontend.md §5).
 * 2. **It does not implement a session guard as a redirect.** With no open session the bar says so
 *    and the till is blocked; a redirect from here back to here is the loop frontend.md §2 forbids.
 * 3. **It does not decide who may approve an override.** It hides the no-op cases (a manager
 *    performs the action themselves) and otherwise collects the supervisor's username, PIN and
 *    reason; `users.services.verify_approver` decides, inside the completion (users PRD §4).
 *
 * `?mode=void&sale=<number>` is void mode (PRD §9) and `?mode=return&sale=<number>` is return mode
 * (PRD §10), both reached from Sales manager's hand-off. The route is the same; the mode is the
 * screen (sales spec §7). Return mode is manager/admin only (PRD §10.2), so a cashier who deep-links
 * its URL gets `/403` from the screen's own role gate — the server's refusal is the control, the
 * route guard is the affordance (frontend.md §2-§3).
 */

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useReducer, useRef, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { ErrorPanel } from "../api/ErrorPanel";
import { presentApiError } from "../api/errors";
import { useIntentKey } from "../api/idempotency";
import { invalidateResources, useResourceQuery } from "../api/query";
import { useSession } from "../auth/AuthProvider";
import type { Role } from "../auth/session";
import { parseMoney } from "../money/money";
import { useMoney } from "../money/Money";
import { toQuantitySubmission } from "../quantity/quantity";
import {
  completeSale,
  fetchCurrentSession,
  type ApprovalAction,
  type CompletionApproval,
  type CompletionRequest,
  type CompletionTender,
  type Productish,
  type SearchHit,
} from "./api";
import { ApprovalDialog, type ApprovalEntry } from "./ApprovalDialog";
import {
  cartReducer,
  cartTotals,
  EMPTY_CART,
  isPriceOverridden,
  lineTotals,
  type CartLine,
  type Discount,
} from "./cart";
import { CartPanel } from "./CartPanel";
import { ChangeDueDialog } from "./ChangeDueDialog";
import { ConfirmDialog } from "./ConfirmDialog";
import { CustomerDialog } from "./CustomerDialog";
import { PriceOverrideDialog } from "./PriceOverrideDialog";
import { ProductSearchPanel } from "./ProductSearchPanel";
import { QuantityPromptDialog } from "./QuantityPromptDialog";
import { SessionBar } from "./SessionBar";
import { ShortcutsDialog } from "./ShortcutsDialog";
import { TenderPanel } from "./TenderPanel";
import {
  EMPTY_TENDERS,
  onAccountIssue,
  settleTenders,
  tenderLines,
  type TenderInputs,
} from "./tender";
import { VoidMode } from "./VoidMode";
import { ReturnMode } from "./ReturnMode";

const RECENTS_LIMIT = 20;

/**
 * The completion body, exactly as validation.py accepts it — the catalogue price unless the
 * operator overrode it, one tender line per method, and an approval only for an action the sale
 * actually performs (the server refuses an approval for an action that is not happening).
 */
function completionRequest(
  cart: { customer: { id: number } | null; lines: readonly CartLine[] },
  tenders: CompletionTender[],
  approvals: CompletionApproval[],
): CompletionRequest {
  return {
    cart: {
      customer: cart.customer?.id ?? null,
      lines: cart.lines.map((line) => ({
        product_id: line.productId,
        qty: toQuantitySubmission(line.qty),
        ...(isPriceOverridden(line) ? { unit_price: line.unitPrice } : {}),
        ...(line.discount?.kind === "pct" ? { discount_pct: line.discount.value } : {}),
        ...(line.discount?.kind === "amount" ? { discount_amount: line.discount.value } : {}),
      })),
    },
    tenders,
    ...(approvals.length > 0 ? { approvals } : {}),
  };
}

/**
 * The actions a cashier may not perform alone (users PRD §4.1, sales spec §9 S6).
 *
 * An On Account tender is deliberately **not** one of them: paying on account is a cashier
 * capability, the customer's available credit is the ceiling and the server refuses an amount
 * above it (sales PRD §6.1, users PRD §4.1, decision S6). `CREDIT_OVERRIDE` stays in the action
 * union because historical sales carry those rows and the sales-manager detail renders them.
 */
function requiredApprovals(role: Role, lines: readonly CartLine[]): ApprovalAction[] {
  if (role !== "CASHIER") {
    return [];
  }
  const actions: ApprovalAction[] = [];
  if (lines.some(isPriceOverridden)) {
    actions.push("PRICE_OVERRIDE");
  }
  if (lines.some((line) => lineTotals(line).discount !== "0.00")) {
    actions.push("LINE_DISCOUNT");
  }
  // Do not add ON_ACCOUNT here: it put a manager's PIN in front of every credit sale, which the
  // capability matrix and the credit ceiling already govern. The tender panel's `onAccountIssue`
  // is where insufficient credit is refused, inline.
  return actions;
}

/** The mode the URL asks for: the sell screen, void mode or return mode (sales spec §7). */
export function SaleScreen() {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  const sale = params.get("sale");
  const mode = params.get("mode");
  const session = useSession();
  const role: Role | null = session.status === "authenticated" ? session.user.role : null;

  if (mode === "void" && sale) {
    return <VoidMode saleNumber={sale} />;
  }
  if (mode === "return" && sale) {
    // A return pays money back against takings already counted, so it is manager/admin only
    // (PRD §10.2). A cashier deep-linking the URL lands on `/403`, never a silently empty screen
    // (frontend.md §2-§3); the server refuses the call regardless.
    if (role !== "MANAGER" && role !== "ADMIN") {
      return <Navigate to="/403" replace />;
    }
    return <ReturnMode saleNumber={sale} />;
  }
  return <SellScreen />;
}

function SellScreen() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const sessionQuery = useResourceQuery("tradingSession", fetchCurrentSession);
  const session = sessionQuery.data?.session ?? null;

  const sessionState = useSession();
  const role: Role = sessionState.status === "authenticated" ? sessionState.user.role : "CASHIER";
  const { format } = useMoney();

  const [cart, dispatch] = useReducer(cartReducer, EMPTY_CART);
  const [recents, setRecents] = useState<Productish[]>([]);
  const [tenders, setTenders] = useState<TenderInputs>(EMPTY_TENDERS);
  const [tenderOpen, setTenderOpen] = useState(false);
  const [tenderError, setTenderError] = useState<string | null>(null);
  const [approvals, setApprovals] = useState<Partial<Record<ApprovalAction, ApprovalEntry>>>({});
  const [approvalAction, setApprovalAction] = useState<ApprovalAction | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [promptProduct, setPromptProduct] = useState<SearchHit | null>(null);
  const [customerOpen, setCustomerOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [pendingRemove, setPendingRemove] = useState<CartLine | null>(null);
  const [pendingPrice, setPendingPrice] = useState<CartLine | null>(null);
  const [focusedLineKey, setFocusedLineKey] = useState<string | null>(null);
  const [leaveTo, setLeaveTo] = useState<string | null>(null);
  // A cash sale has one more thing to say before the receipt: the change it recorded (PRD §7).
  const [pendingChange, setPendingChange] = useState<{
    number: string;
    changeDue: string;
  } | null>(null);

  const searchInputRef = useRef<HTMLInputElement>(null);
  // F5's target: the cart footer's Cash received field (PRD §11, spec §7).
  const cashInputRef = useRef<HTMLInputElement>(null);
  const qtyInputs = useRef(new Map<string, HTMLInputElement | null>());
  // A failure keeps the operator's intent open: the next attempt replays the same key (README §6),
  // and only a change to the cart starts a new intent with a new key.
  const failedIntent = useRef(false);

  const intent = useIntentKey("sales.complete");
  const totals = cartTotals(cart.lines);
  const settlement = settleTenders(totals.total, tenders);

  const completion = useMutation({
    mutationFn: (input: { body: CompletionRequest; key: string }) =>
      completeSale(input.body, input.key),
    onSuccess: (result) => {
      intent.end();
      failedIntent.current = false;
      dispatch({ type: "clear" });
      setTenders(EMPTY_TENDERS);
      setApprovals({});
      // A completed sale moved stock and the dashboard's takings; the receipt is its own read.
      void invalidateResources(queryClient, "stock", "dashboard");
      // A sale stops to acknowledge change when money went into the drawer: a cash tender above
      // zero, `0.00` change included. A `0.00` cash line is not a cash sale and opens nothing. The
      // figure is the receipt's own `change_due`, never the settlement the client just computed.
      const cashTaken = result.receipt.tenders.some(
        (tender) => tender.method === "CASH" && parseMoney(tender.amount).gt(0),
      );
      if (cashTaken) {
        setPendingChange({
          number: result.receipt.number,
          changeDue: result.receipt.change_due,
        });
        return;
      }
      void navigate(`/receipt/${result.receipt.number}`);
    },
    onError: (error) => {
      failedIntent.current = true;
      // The tender panel would cover the refusal it explains; the screen shows it instead.
      setTenderOpen(false);
      // A refused supervisor is a refusal about credentials, not about the cart: the entry is
      // dropped so the next attempt asks again rather than replaying the same wrong PIN.
      const presented = presentApiError(error);
      if (presented.code === "approver_ineligible" || presented.code === "locked") {
        setApprovals({});
      }
    },
  });

  useEffect(() => {
    if (failedIntent.current) {
      // The cart the operator is now holding is not the cart that failed, so it is a new intent —
      // and the refusal it produced no longer describes anything on screen.
      intent.end();
      failedIntent.current = false;
      completion.reset();
    }
  }, [cart, intent]);

  // PRD §1.5: when the register is closed under a cart, the cart is lost. Dropping it here is what
  // makes a later session start empty rather than resurrecting a sale nobody finished.
  const hadSession = useRef(false);
  useEffect(() => {
    if (session) {
      hadSession.current = true;
    } else if (hadSession.current) {
      hadSession.current = false;
      dispatch({ type: "clear" });
      setTenders(EMPTY_TENDERS);
      setApprovals({});
    }
  }, [session]);

  // An empty cart has nothing to tender: keeping the last sale's split would price the next one.
  useEffect(() => {
    if (cart.lines.length === 0) {
      setTenders(EMPTY_TENDERS);
      setApprovals({});
    }
  }, [cart.lines.length]);

  // A refresh loses the cart (ADR 0006), so the browser asks before it does.
  useEffect(() => {
    if (cart.lines.length === 0) {
      return;
    }
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [cart.lines.length]);

  // Leaving the till with a cart asks first, in the app as well as at the browser (frontend.md
  // §3, §9). The frame's links are plain anchors, so a capture-phase click is where the app can
  // catch them; the router has no data-router blocker in v1.
  useEffect(() => {
    if (cart.lines.length === 0) {
      return;
    }
    const intercept = (event: MouseEvent) => {
      if (event.defaultPrevented || event.button !== 0) {
        return;
      }
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
        return;
      }
      const anchor = (event.target as HTMLElement | null)?.closest?.("a");
      const href = anchor?.getAttribute("href");
      if (!href || !href.startsWith("/") || href.startsWith("//")) {
        return;
      }
      if (href === "/sale" || href.startsWith("/sale?")) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      setLeaveTo(href);
    };
    document.addEventListener("click", intercept, true);
    return () => document.removeEventListener("click", intercept, true);
  }, [cart.lines.length]);

  function remember(product: Productish) {
    setRecents((previous) =>
      [product, ...previous.filter((entry) => entry.id !== product.id)].slice(0, RECENTS_LIMIT),
    );
  }

  function addProduct(product: Productish, qty = "1") {
    if (!session) {
      return;
    }
    if (product.retail_price === null) {
      setNotice(`${product.sku} ${product.name} has no retail price — set one before selling it.`);
      return;
    }
    dispatch({ type: "add", product, qty });
    remember(product);
    setNotice(null);
    setPromptProduct(null);
    // The operator's next keystroke belongs in the search box, not on the button just tapped.
    searchInputRef.current?.focus();
  }

  function requestAdd(product: Productish) {
    if (product.retail_price === null) {
      setNotice(`${product.sku} ${product.name} has no retail price — set one before selling it.`);
      return;
    }
    if (product.kind === "STOCKED") {
      addProduct(product);
      return;
    }
    setPromptProduct(product);
  }

  function setTender(method: keyof TenderInputs, value: string) {
    setTenders((previous) => ({ ...previous, [method]: value }));
    setTenderError(null);
    if (completion.isError) {
      completion.reset();
    }
  }

  /**
   * Submit the split, collecting the approvals a cashier still needs first.
   *
   * The tender panel is where the split is entered, but Ctrl+Enter and the footer button can both
   * complete, so every rule the panel shows is re-checked here: a display hint that says "settled"
   * is not what makes the sale payable.
   */
  function submit(collected: Partial<Record<ApprovalAction, ApprovalEntry>>) {
    const lines = tenderLines(tenders, settlement);
    const required = requiredApprovals(role, cart.lines);
    const missing = required.filter((action) => collected[action] === undefined);
    if (missing.length > 0) {
      // One dialog at a time: the approval is the question, the tender split is already answered.
      setTenderOpen(false);
      setApprovalAction(missing[0] ?? null);
      return;
    }
    const sent: CompletionApproval[] = required
      .map((action) => collected[action])
      .filter((entry): entry is ApprovalEntry => entry !== undefined);
    setNotice(null);
    setTenderError(null);
    completion.mutate({ body: completionRequest(cart, lines, sent), key: intent.key() });
  }

  function complete() {
    if (completion.isPending || !session) {
      return;
    }
    if (cart.lines.length === 0) {
      setNotice("The cart is empty — add a product to sell.");
      return;
    }

    if (settlement.invalid.length > 0) {
      setTenderOpen(true);
      setTenderError("Enter amounts like 20.00.");
      return;
    }
    const credit = onAccountIssue(tenders, cart.customer);
    if (credit === "no_customer" || credit === "no_credit") {
      setTenderOpen(true);
      setTenderError("On Account needs a customer with a credit account — attach one with F2.");
      return;
    }
    if (credit === "over_credit") {
      setTenderOpen(true);
      const available = cart.customer?.available_credit ?? "0.00";
      setTenderError(
        `Only ${format === null ? available : format(available)} of credit is available.`,
      );
      return;
    }
    if (settlement.nonCashExceeds) {
      setTenderOpen(true);
      setTenderError("Card, cheque and On Account together are more than the sale.");
      return;
    }
    if (!settlement.complete) {
      setTenderOpen(true);
      const due = format === null ? settlement.amountDue : format(settlement.amountDue);
      setTenderError(`The sale is not settled — ${due} is still due.`);
      return;
    }

    submit(approvals);
  }

  /** The approver approved one action; the rest of the sale carries on where it stopped. */
  function approve(entry: ApprovalEntry) {
    const next = { ...approvals, [entry.action]: entry };
    setApprovals(next);
    setApprovalAction(null);
    submit(next);
  }

  function focusFirstLine() {
    const first = cart.lines[0];
    if (!first) {
      return;
    }
    setFocusedLineKey(first.key);
    const input = qtyInputs.current.get(first.key);
    // focus() then select(): the value is highlighted, so the next keystroke replaces the quantity
    // instead of appending to it (PRD §11's F3, spec §7's Shortcuts).
    input?.focus();
    input?.select();
  }

  function requestRemoveLine(line: CartLine | undefined) {
    if (line) {
      setPendingRemove(line);
    }
  }

  // A modal owns the focus while it is open: F5 must not take it, or reach the till behind it
  // (PRD §11's F5 row, spec §7's Shortcuts). The field stays mounted under a dialog, so the guard
  // is these flags rather than `document.activeElement`.
  const dialogOpen =
    tenderOpen ||
    customerOpen ||
    approvalAction !== null ||
    pendingPrice !== null ||
    pendingRemove !== null ||
    pendingChange !== null ||
    promptProduct !== null ||
    shortcutsOpen ||
    leaveTo !== null;

  // One window listener, re-attached each render so it always sees the current cart; the guard
  // skips the keys that belong to a text field (Delete must delete a character, not a line).
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      const typing =
        target !== null &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);

      if (event.key === "F1") {
        event.preventDefault();
        searchInputRef.current?.focus();
        return;
      }
      if (!session) {
        return;
      }
      if (event.key === "F2") {
        event.preventDefault();
        setCustomerOpen(true);
        return;
      }
      if (event.key === "F3") {
        event.preventDefault();
        focusFirstLine();
        return;
      }
      if (event.key === "F4") {
        event.preventDefault();
        setTenderOpen(true);
        return;
      }
      if (event.key === "F5") {
        // F5 reloads the page in every browser, so cancel it whatever happens next; the field then
        // takes the amount directly rather than opening the tender panel (PRD §11, spec §7).
        event.preventDefault();
        if (!dialogOpen) {
          cashInputRef.current?.focus();
        }
        return;
      }
      if (event.key === "Enter" && event.ctrlKey) {
        event.preventDefault();
        complete();
        return;
      }
      if (event.key === "Delete" && !typing) {
        event.preventDefault();
        const focused = cart.lines.find((line) => line.key === focusedLineKey) ?? cart.lines[0];
        requestRemoveLine(focused);
        return;
      }
      if (event.key === "?" && !typing && !event.ctrlKey && !event.metaKey) {
        event.preventDefault();
        setShortcutsOpen(true);
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  function registerQtyInput(key: string, node: HTMLInputElement | null) {
    if (node) {
      qtyInputs.current.set(key, node);
    } else {
      qtyInputs.current.delete(key);
    }
  }

  /** What the approval modal says the supervisor is authorising, in the operator's figures. */
  function approvalSummary(action: ApprovalAction): string {
    const money = (value: string) => (format === null ? value : format(value));
    if (action === "PRICE_OVERRIDE") {
      const changed = cart.lines.filter(isPriceOverridden);
      return `Reprice ${changed
        .map(
          (line) => `${line.sku} ${line.name}: ${money(line.cataloguePrice)} → ${money(line.unitPrice)}`,
        )
        .join("; ")}.`;
    }
    if (action === "LINE_DISCOUNT") {
      const changed = cart.lines.filter((line) => lineTotals(line).discount !== "0.00");
      return `Discount ${changed
        .map((line) => `${line.sku} ${line.name} −${money(lineTotals(line).discount)}`)
        .join("; ")}.`;
    }
    const charged =
      tenderLines(tenders, settlement).find((tender) => tender.method === "ON_ACCOUNT")?.amount ??
      "0.00";
    const available = cart.customer?.available_credit ?? "0.00";
    return `Charge ${money(charged)} to ${cart.customer?.name ?? "the customer"}'s account (${money(
      available,
    )} available).`;
  }

  const presented = completion.error ? presentApiError(completion.error) : null;
  // A 422's `fields` are either messages keyed by input (`tenders`, `cart.lines[1].qty`) or
  // figures about the refusal: `tender_mismatch` carries the amounts and words the sentence in
  // `message`, so the cash input binds that sentence rather than the bare figure.
  const cashFieldMessage =
    presented?.surface === "fields"
      ? (presented.fields.tenders ??
        presented.fields["tenders[1].amount"] ??
        presented.fields.amount ??
        (presented.code === "tender_mismatch" ? presented.message : undefined))
      : undefined;

  return (
    <Stack spacing={2}>
      <Typography variant="h4" component="h1">
        Sale Screen
      </Typography>

      <SessionBar
        session={session}
        loading={sessionQuery.isPending}
        error={sessionQuery.error}
        onRetry={() => void sessionQuery.refetch()}
      />

      {sessionQuery.isPending || sessionQuery.error ? null : session === null ? (
        <Card>
          <CardContent>
            <Stack spacing={1}>
              <Typography variant="subtitle1">
                The till is closed until a session is open
              </Typography>
              <Typography variant="body2" color="text.secondary">
                No trading session is open. Open one to start selling.
              </Typography>
            </Stack>
          </CardContent>
        </Card>
      ) : (
        <>
          {notice ? (
            <Alert severity="warning" onClose={() => setNotice(null)}>
              {notice}
            </Alert>
          ) : null}
          <ErrorPanel
            error={completion.error}
            onRetry={complete}
            onRefresh={() => void sessionQuery.refetch()}
          />

          <Box
            sx={{
              display: "grid",
              gap: 2,
              alignItems: "start",
              gridTemplateColumns: {
                xs: "minmax(0, 1fr)",
                lg: "minmax(0, 1.7fr) minmax(320px, 1fr)",
              },
            }}
          >
            <CartPanel
              lines={cart.lines}
              customer={cart.customer}
              totals={totals}
              amountDue={settlement.amountDue}
              changeDue={settlement.changeDue}
              cashReceived={tenders.CASH}
              onCashReceivedChange={(value) => setTender("CASH", value)}
              cashError={tenderError ?? cashFieldMessage ?? null}
              qtyError={(_, index) =>
                presented?.surface === "fields"
                  ? presented.fields[`cart.lines[${index + 1}].qty`]
                  : undefined
              }
              onQtyCommit={(key, qty) => dispatch({ type: "setQty", key, qty })}
              onDiscountCommit={(key, discount: Discount) =>
                dispatch({ type: "setDiscount", key, discount })
              }
              onPriceOverride={setPendingPrice}
              onRemove={requestRemoveLine}
              onOpenCustomer={() => setCustomerOpen(true)}
              onOpenTenders={() => setTenderOpen(true)}
              onComplete={complete}
              completing={completion.isPending}
              registerQtyInput={registerQtyInput}
              onFocusLine={setFocusedLineKey}
              cashInputRef={cashInputRef}
            />

            <ProductSearchPanel
              onAdd={requestAdd}
              searchInputRef={searchInputRef}
              recent={recents}
            />
          </Box>
        </>
      )}

      <ChangeDueDialog
        open={pendingChange !== null}
        // The placeholder is never painted: the dialog is only open when a sale is being shown.
        changeDue={pendingChange?.changeDue ?? "0.00"}
        onClose={() => {
          const number = pendingChange?.number ?? null;
          setPendingChange(null);
          if (number !== null) {
            void navigate(`/receipt/${number}`);
          }
        }}
      />

      <TenderPanel
        open={tenderOpen}
        total={totals.total}
        inputs={tenders}
        customer={cart.customer}
        canTakeCheque={role !== "CASHIER"}
        error={tenderError ?? cashFieldMessage ?? null}
        completing={completion.isPending}
        onChange={setTender}
        onComplete={complete}
        onClose={() => {
          setTenderOpen(false);
          setTenderError(null);
          searchInputRef.current?.focus();
        }}
      />

      <ApprovalDialog
        open={approvalAction !== null}
        action={approvalAction}
        summary={approvalAction === null ? "" : approvalSummary(approvalAction)}
        onApprove={approve}
        onClose={() => setApprovalAction(null)}
      />

      <PriceOverrideDialog
        line={pendingPrice}
        onClose={() => setPendingPrice(null)}
        onConfirm={(line, price) => {
          dispatch({ type: "setUnitPrice", key: line.key, price });
          setPendingPrice(null);
        }}
      />

      <QuantityPromptDialog
        product={promptProduct}
        onConfirm={(qty) => {
          if (promptProduct) {
            addProduct(promptProduct, qty);
          }
        }}
        onClose={() => {
          setPromptProduct(null);
          searchInputRef.current?.focus();
        }}
      />

      <CustomerDialog
        open={customerOpen}
        onClose={() => {
          setCustomerOpen(false);
          searchInputRef.current?.focus();
        }}
        onAttach={(customer) => {
          dispatch({ type: "attachCustomer", customer });
        }}
      />

      <ConfirmDialog
        open={pendingRemove !== null}
        title="Remove this line?"
        message={
          pendingRemove === null
            ? ""
            : `${pendingRemove.sku} ${pendingRemove.name} will be removed from the cart.`
        }
        confirmLabel="Remove line"
        onClose={() => setPendingRemove(null)}
        onConfirm={() => {
          if (pendingRemove) {
            dispatch({ type: "remove", key: pendingRemove.key });
          }
          setPendingRemove(null);
          searchInputRef.current?.focus();
        }}
      />

      <ShortcutsDialog open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />

      <ConfirmDialog
        open={leaveTo !== null}
        title="Leave the sale?"
        message="The cart is not kept — leaving this screen abandons it."
        confirmLabel="Leave"
        onClose={() => setLeaveTo(null)}
        onConfirm={() => {
          const href = leaveTo;
          setLeaveTo(null);
          dispatch({ type: "clear" });
          if (href) {
            void navigate(href);
          }
        }}
      />
    </Stack>
  );
}
