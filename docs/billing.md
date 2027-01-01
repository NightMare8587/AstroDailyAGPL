# Subscriptions

## What is free and what is paid
| Free | Premium |
|---|---|
| Chart, planets, yogas | Good time and go-easy time windows |
| Today's and tomorrow's score, area bars, suggestions | The whole written horoscope paragraph and the other four planet cards |
| The opening (two sentences) of the written horoscope; one planet card (Venus, relationships) in full | |
| Calendar: past days, today and tomorrow | Calendar days after tomorrow |
| Chat: either the legacy rolling limits or the build 26 local-day allowance below | Chat: 30 messages, and 30 more in chats opened from a screen |
| | Muhurta: the best days and times for a task (`402 premium_required` for a free account) |

The fake store uses `PLAN_MONTHLY_PRICE_INR` (49), `PLAN_YEARLY_PRICE_INR` (399) and `PLAN_TRIAL_DAYS` (7) by default.
Google Play supplies the actual price and trial terms. Limits are settings (`CHAT_FREE_DAILY_MESSAGE_LIMIT`, `FREE_CALENDAR_DAYS_AHEAD`, `DAILY_HOROSCOPE_REQUIRES_PREMIUM`), so
they change without a release. Not gated yet: the love reading (a partner's chart does not exist yet).
The paid parts are enforced on the server: a free account gets `402 premium_required` for a day after tomorrow; the card,
widget and daily push leave the time windows out (the app shows nothing in their place on Today). The written horoscope
(`GET /v1/me/horoscope/text`) comes back with `locked: true` and only its first two sentences; the planet cards
(`GET /v1/me/horoscope/planets`) come back with every card but only `relationships` has its words and score, the others are
`locked: true` with empty text. The rest is never sent. The model still writes the full text and all five cards for a free
account (one call each per day, saved), which is what a preview costs. The widget endpoints still need Premium for both.
The month view
returns later days as `locked: true` (score 0, tithi and festivals still shown, they are the same for everyone).

## API
- `GET /v1/plans` (public): `{provider, plans: [{id, period_days, price_inr, trial_days}]}`. `provider` is `none`,
  `fake`, `google` or `razorpay`. Also `upi_receiver`: a name or null (see Razorpay below).
- `GET /v1/me/subscription`: `{premium, plan, expires_at, auto_renewing, trial, provider, renewal_price}`.
- `POST /v1/me/subscription` `{product_id: monthly|yearly (optional with Google), purchase_token}`: the server checks the token with the
  store; the app's word is not enough. The same token again changes nothing; a token already used by another account is
  409; a token the store does not know is 422; with no store configured it is 503.
- `POST /v1/me/subscription/fake/cancel` and `/fake/expire`: test store only (404 otherwise).

## Who is premium
Anyone with a subscription row that is not revoked and has not expired, and anyone in `PREMIUM_EMAILS` (below), both in
`billing/service.py`. The expiry date is the
server's: the app only reads it. Cancelling in the store sets `auto_renewing` false and access runs to `expires_at`;
a refund sets `revoked_at` and ends access at once. A written horoscope saved during a subscription is hidden again
once it ends.

## Free Premium by e-mail (`PREMIUM_EMAILS`; empty = off)
    PREMIUM_EMAILS=friend@example.com, tester@example.com:2027-03-31
- **Which e-mail:** the Google address the person signs in with (verified). Capitals and spaces around it do not matter.
  Someone who has not signed up yet gets Premium when they do.
- **Dates:** without one, Premium lasts until the entry is removed. With `:YYYY-MM-DD` it lasts to the end of that day,
  India time. Listed twice, the longer one counts.
- **Separators:** commas, semicolons or new lines.
- **Quotes** do not matter: straight or curly ones around the value or an entry are ignored.
- **Mistakes:** a bad entry is skipped and the others work. The log names its position (1 = the first; blanks
  such as `,,` are not counted), never the text.
  A date that cannot be read does not become "no end".
- **Changing it:** saving the variable on Railway restarts the server, which reads it then. To remove someone, delete
  their entry and save; they see the normal paywall again and have not used up their trial.
- **What they get:** everything paid, no offers, and no checkout on the server. No database row is written, so it is not a
  purchase: not in the data export or any count of buyers. `GET /v1/me/subscription` says `premium: true` with no plan and
  no source. A purchase that renews is still shown as itself, so it can be cancelled.
- A listed account cannot be used to test the paywall or a purchase.

## The fake store (`BILLING_PROVIDER=fake`)
A purchase token `fake:<plan>:<trial|paid>:<anything>` is believed. **Anyone can make one, so the fake store must not
be on in production with real users.** The default is `none`: purchases are refused.

## Google Play (`BILLING_PROVIDER=google`; built 2026-11-29, not yet tried against the real Play Console)
- **Verifier** (`billing/google_play.py`): reads the purchase token from the Play Developer API
  (`purchases.subscriptionsv2.get`) with a service account. The plan is the base plan id (`monthly` or `yearly`) and must
  match what the app said; the expiry and auto-renewal come from Google. Active, cancelled (access to the end) and grace
  period give access; on hold, paused and expired do not; pending is refused. A new purchase is acknowledged here
  (Google refunds an unacknowledged purchase after three days). Google not knowing the token is `422`; Google not
  reachable or the credentials missing is `503`.
- **Real-time notifications** (`api/google_billing_routes.py`, `POST /v1/billing/google/notifications`): Pub/Sub push,
  signed by the service account named in `GOOGLE_PLAY_RTDN_SERVICE_ACCOUNT` for the audience
  `GOOGLE_PLAY_RTDN_AUDIENCE`; off (404) until both are set. A notification only says something changed: the server asks
  Google again and updates the expiry, the renewal flag, or ends access at once on a refund (type 12). Notifications for
  purchases we do not have are ignored. If Google cannot be asked the push returns 503 and Pub/Sub retries.
- **Settings:** `GOOGLE_PLAY_PACKAGE_NAME` (default `com.consumers.astrodaily`), `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON`,
  `GOOGLE_PLAY_RTDN_AUDIENCE`, `GOOGLE_PLAY_RTDN_SERVICE_ACCOUNT`.
- **No trial** is read from Google for now (`trial` is always false).

## Razorpay auto-pay (`BILLING_PROVIDER=razorpay`)
- **Checkout's answer** goes to `POST /v1/me/subscription` as `rzp:<payment id>:<signature>:<subscription id>`. A good
  signature is proof of payment. If it is missing or wrong the server asks Razorpay with its own key and accepts only a
  subscription of this same account that Razorpay calls `authenticated` or `active`. One already recorded for this account
  (also if cancelled since) is answered with 200 and changes nothing, so the app stops sending it. Everything else is 422;
  Razorpay not reachable is 503.
- **Log:** every refusal and every bad signature writes one warning, `Razorpay purchase accepted|refused (reason): signature
  missing|wrong length|mismatch|ok|not checked, mode live|test, subscription <status>`. Never the token, ids, e-mail or keys.
- **Length of an auto-pay:** `RAZORPAY_MONTHLY_CYCLES` (default 12, 1 to 120) and `RAZORPAY_YEARLY_CYCLES` (default 2, 1 to
  10) charges. A bad value means the default, with a warning. Only new auto-pays use it; an unpaid checkout made with another
  number is not opened again. After the last charge the person keeps the period they paid for and can then subscribe again,
  without a second trial.
- **The name in the UPI app** (`UPI_RECEIVER_NAME`; empty = off): UPI apps show the account holder's name, not AstroDaily.
  `GET /v1/plans` sends it as `upi_receiver` and the app explains it above the pay button. It is null whenever this person is
  not offered Razorpay. Spaces around it are cut; more than 60 characters or a line break counts as empty.

## The hard paywall for new accounts (`HARD_PAYWALL_FROM`; off by default)
Set it to an ISO time (`2027-01-15T00:00:00Z`) and accounts created at or after that moment get one free answer from Dhruv
(`/v1/me/decision`, words in `horoscope/decision.py`) and then need a trial or subscription. Older accounts and anyone with a
running subscription are never locked. Empty it to unlock everybody at once.
- `GET /v1/me` says `hard_paywall` (applies to this account) and `locked` (right now). Both are false while it is off.
- The refusals (`402 premium_required`, `billing/paywall.py`, wired in `main.py`) start for an account when an app that knows
  the screens first calls `GET /v1/me/decision`. An app from before the paywall never does, so it keeps working.
- **The clip** (`PAYWALL_VIDEO`; empty = none): `builtin` plays `astrodaily/content/paywall-20s-hi.mp4`, served publicly at
  `/v1/media/paywall-20s-hi.mp4`; an `https://` address plays that file instead. `GET /v1/plans` hands the app the address and
  the timed captions (`paywall_video`), so neither needs an app update. Captions: `content/paywall_video.json`, or
  `PAYWALL_VIDEO_CAPTIONS` (JSON), which another address needs if it is to have any.
- The free answer is stored once per account (`decision_answers`). The dates are not stored and not sent while locked: `when`
  is null until the account has paid, then it is worked out with the muhurta rules on every request.
- **The choices:** `marriage` (someone in mind, needs their birth details), `single`, `trouble`, `job`, `money`, `family`,
  `studies`, `other` and `date`. Released apps send `marriage`, `job`, `money` and `date`.
- **"Something else":** `POST /v1/me/decision/understand` `{text, lang}` answers `{kind, topic, line}`; the app then asks with
  `choice: "other"` and that `topic`. The model only picks the topic (`horoscope/decision_understand.py`). A crisis message gets
  the fixed reply and never reaches the model; if the model fails or is unsure the topic is `general`. The words are not kept.
  Up to 600 code points; `RATE_LIMIT_UNDERSTAND_PER_ACCOUNT_HOUR` (30) per account, crisis messages excepted. If the app cannot
  reach this call it asks the person to try again; it never answers a typed question the server has not seen.

## Build 26 open start

- With `OPEN_START_FROM` empty, the hard paywall and chat limits keep their existing behavior. Setting it to a UTC
  timestamp disables the whole-app lock immediately, including for accounts gated since 29 December. Accounts created
  at or after the timestamp get `open_start=true` in user responses.
- `EARLY_PAYWALL=true` allows the app to show its paywall automatically once to an eligible free account. After
  `POST /v1/me/paywall-seen`, `early_paywall` is false on every phone. Set `EARLY_PAYWALL=false` to turn off the
  automatic paywall by itself.
- The saved decision answer gives free open-start accounts the earliest good date and a `more_dates` count. Premium
  accounts get all dates. Standard Premium features continue to check the subscription.
- With open start enabled, free accounts created from `OPEN_START_CHAT_FROM=2026-12-29T14:52:18Z` get three Dhruv
  messages on the account's first local calendar day and one each day after that. Main, topic and quick ask share
  the allowance. It resets at midnight in the home city's time zone, falling back to the primary birth profile and
  then India time. Dhruv's one free reply and the rolling Premium allowances still apply. A quota response includes
  `limit_kind` (`first_day` or `daily`) and `retry_after_seconds`.
- The Today card includes `rahu_kaal` as `{start, end}` in the time-window format, or null when unavailable.
  A free card's Best time and avoid lists remain locked.
- A Google Play purchase can include `shown_price: {amount_micros, currency}` for the recurring phase displayed to
  the buyer. The server validates and stores it for display only. The subscription's `renewal_price` has the same shape
  when known. GET reads the stored value.
- The notification job sends a service reminder from 10:00 through 20:00 on the local calendar day before the stated end.
  It rechecks the trial, end and renewal with Google before claiming one send per purchase token. The message uses the
  stored display price if available, respects phone permission and opens Today. The Offers preference controls the
  separate marketing campaigns.
- The export includes the stored display price and trial reminder claim timestamp per subscription. Deleting the account
  removes the subscription with both fields.

### Build 26 release order

1. Apply Alembic revision `0036` before deploying the API or notification job. The nullable addition can run with the old
   code still serving traffic.
2. Deploy the API and notification job with `OPEN_START_FROM` unset. Keep the existing Google Play and FCM credentials
   and verify Play notifications reach the server. Run the notification job every 5–10 minutes.
3. In Play Console, confirm the `monthly` plan has the 3-day trial, ₹299 per month in India and the approved local prices.
   Test the build 26 app against the staged server with a test purchase, including renewal and cancellation.
4. When ready to release, set `BILLING_PROVIDER=google`, `OPEN_START_CHAT_FROM=2026-12-29T14:52:18Z`,
   `EARLY_PAYWALL=true`, and `OPEN_START_FROM` to the agreed release instant in ISO UTC
   (`YYYY-MM-DDTHH:MM:SSZ`) on both the API and notification job. Clear `HARD_PAYWALL_FROM` if rolling back should
   keep formerly gated accounts unlocked. Check one formerly locked account and one new account, then release build 26.
   To roll back build 26 server behavior, unset `OPEN_START_FROM` on both services.

## First-time Google Play setup
1. Play Console: create the app, then one subscription `premium` with two base plans whose ids are exactly `monthly`
   (49 rupees, monthly renewal) and `yearly` (399 rupees, yearly renewal). Activate both.
2. Google Cloud: a service account; in Play Console, Setup, API access, link the project and give that account
   "View financial data" and "Manage orders and subscriptions". Put its JSON key in `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON`.
3. Real-time notifications: in Play Console, Monetisation setup, set a Pub/Sub topic; add a push subscription to
   `https://<backend>/v1/billing/google/notifications` with authentication as a service account, and set
   `GOOGLE_PLAY_RTDN_AUDIENCE` (the same URL) and `GOOGLE_PLAY_RTDN_SERVICE_ACCOUNT` (that account's e-mail).
4. Upload a build with the billing library to internal testing, add yourself as a licence tester, then set
   `BILLING_PROVIDER=google` on Railway.
