# AstroDaily: notes for Claude

Open fixes and release steps are in `CLAUDE_CHANGELOG.md` (same folder).

## Who sees what (build 26, server live 2027-01-01)

- One open app for everyone and one offer: ₹299 a month with a 3-day free trial; yearly ₹1,299 has no trial. No ad or
  organic detection. The app itself also refuses a trial on yearly (`lib/core/billing/store.dart`).
- `OPEN_START_FROM` (UTC time) turns the open app on for accounts made after it; while set, the hard paywall is off for
  all. `EARLY_PAYWALL` shows the closable paywall once after the first answer. `OPEN_START_CHAT_FROM` decides which
  accounts get the new Dhruv limits: 3 questions on day one, then 1 a day; Premium 30.
- Set these on **both** `AstroDailyAGPL` and `notifications-cron`. Roll back by clearing `OPEN_START_FROM` on both.
- Trial-end push (`astrodaily/notify/trial_end.py`): the day before, 10:00 to 20:00 local. The cron asks Google Play first,
  so it needs `BILLING_PROVIDER=google` and `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON` (a reference to the API service's value).
- Wording: notifications never tell people to cancel. Only the paywall and the Premium page in Me say how, in one line.
- Google Play sends renewals and cancellations to `POST /v1/billing/google/notifications`; 204 means accepted.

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
