# AstroDaily: notes for Claude

Open fixes and release steps are in `CLAUDE_CHANGELOG.md` (same folder).

## Payments: two gateways, one sells at a time

- `BILLING_PROVIDER` on Railway picks `google` (Play, current) or `razorpay`. Razorpay is offered only to apps that call
  `/v1/plans?gateways=razorpay`; older builds keep getting Google Play.
- Razorpay: ₹1 at checkout, the plan amount 24 hours later (`RAZORPAY_TRIAL_HOURS`), UPI Autopay or card. Access runs
  24 hours past a charge date (`RAZORPAY_GRACE_HOURS`) because the bank debits late.
- **Autopay needs no notify calls and no cron from us.** Razorpay Subscriptions sends the pre-debit notice and charges.
  It tells us the result through `POST /v1/billing/razorpay/webhook` (all `subscription.*` events).
- Test users: e-mails in `RAZORPAY_TEST_USERS` get Razorpay with the `RAZORPAY_TEST_*` keys and plans, whatever
  `BILLING_PROVIDER` says. Live keys use the same names without `TEST_`. Test rows have source `rzp_test`.
- Subscriptions are not made by hand in the Razorpay dashboard: only the plans are. The app shows the plan's price.
- Cancel: in the app (`POST /v1/me/subscription/cancel`). Deleting an account cancels auto-pay first.
- Code: `astrodaily/billing/razorpay.py`, `astrodaily/api/razorpay_routes.py`, `tests/test_razorpay.py`; app
  `lib/core/billing/razorpay_store.dart`.
- Google Play policy (India): another gateway is allowed only alongside Play billing, after enrolling in alternative
  billing. Selling only through Razorpay risks removal of the app.
