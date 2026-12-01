# Runbook: remove a recorded payment before completing a sale

For anyone working the Sales screen. Use this when a payment was recorded with
the wrong method or amount and you need to correct it without voiding the sale.

## Before you start

- Log in with an active **Cashier**, **Manager**, or **Admin** account. All three
  roles can remove a recorded payment; no manager approval is needed.
- The sale must still be open. You can remove payments only **before** you choose
  **Complete sale**. Once the sale is completed, its payments are locked.
- The payment you want to remove must appear under **Recorded payments** in the
  cart panel.

## Remove a payment

1. In the cart panel, find **Recorded payments**. Each recorded payment is one
   row showing the method (**Cash**, **Card**, or **Invoice**), the amount, and
   for cash, the change.
2. Choose the **×** button on the row you want to remove.
3. The row disappears. The remaining balance and change are recalculated
   immediately, so you do not need to re-enter the other payments.
4. Check the remaining balance, then record the correct payment or choose
   **Complete sale** as usual.

If the sale has several recorded payments, the other rows stay in place.
Removing a payment does not change the cart items.

## Constraints

- **Timing:** the **×** button is available only before the sale is completed.
  After **Complete sale**, use the void/refund flow instead: ask a Manager or
  Admin to void or refund the sale, then ring it up again.
- **Roles:** every signed-in Cashier, Manager, and Admin can remove a recorded
  payment. There is no extra approval step for this action.
- **Totals stay valid:** removing a payment raises the remaining balance by that
  payment's amount and never leaves a negative balance or invalid sale total.
- **Change follows the payments:** cash change is recalculated from the payments
  that remain. Check it again before handing money to the customer.
- **Completion is still gated:** if the remaining balance is above zero,
  **Complete sale** stays unavailable until another payment is recorded.

## If something looks wrong

| What you see | What to do |
| --- | --- |
| The payment is missing from **Recorded payments** | It may not have been recorded. Check for an error message, then record it again. |
| **Complete sale** is disabled after a removal | The remaining balance is above zero. Record another payment for the unpaid amount. |
| The sale is already completed and the payment is wrong | Ask a Manager or Admin to void or refund the sale, then re-ring it. Do not try to remove the payment afterward. |
