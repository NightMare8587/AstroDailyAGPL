# Claude changelog: AstroDaily

## To fix

- [ ] **Paywall video stutter** (noted 2026-12-29). She says "Dhruv" twice in "ध्रुव से पूछिए" (roughly 6-8 s, where clip 1 joins clip 2).
  - Cut the repeat, check with speech-to-text, and re-time the captions in `astrodaily/content/paywall_video.json`.
  - Served by the backend (`astrodaily/content/paywall-20s-hi.mp4`, `PAYWALL_VIDEO=builtin`), so a backend deploy is enough. No app update.
  - Source clips: `~/Downloads/clip1.mp4`, `clip2.mp4`, `clip3.mp4`. Current join: `~/Downloads/astrodaily-ads/paywall-20s-hi.mp4`.

- [ ] **Razorpay double auto-pay** (2026-12-30). If the app's confirm fails and the webhook is late, a second tap on buy can create a second mandate. Fix before adding live keys.
- [ ] **Old hard-paywall test is date-dependent** (2026-12-30). `test_no_date_is_sent_while_locked_and_real_ones_after_buying` fails when today is one of the good dates (matches `created_at`).

## Razorpay: left to do

- [ ] Check the test plan prices (Play sells ₹29 / ₹99; a ₹299 test plan was seen in the dashboard).
- [ ] Build the app (branch `feat/razorpay`, committed, not pushed) with a new version and test the ₹1 payment on the phone.
- [ ] Review the payment code.
- [ ] Before live: KYC, live keys, plans and webhook; decide on Play alternative billing; check real debit timing.

## Before public release of the hard paywall

- [ ] Move `HARD_PAYWALL_FROM` on Railway (API and both crons) to the release time. It is set to 2026-12-29T14:52:18Z for internal testing.

## Done

- 2026-12-30: Razorpay backend deployed (`f943870`): second gateway, ₹1 trial, test users, webhook, cancel. `BILLING_PROVIDER` stays `google`. App side committed, not pushed or built.
- 2026-12-29: Hard paywall backend deployed (`0921ebe`); app committed (`6a9dceb`), version 1.0.0+17 uploaded to Play internal testing; owner confirmed the paywall works.
