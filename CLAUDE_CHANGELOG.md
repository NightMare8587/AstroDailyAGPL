# Claude changelog: AstroDaily

Last updated: 2027-01-01. This repo is public: no keys, customer details or payment ids here.

## Where things stand

| Part | State |
|---|---|
| Server | `main` at `5e082fa`, live on Railway; open app on since 2027-01-01 13:12 UTC (migration 0036) |
| App | 1.0.0+26 (`b90bf24`, branch `NightMare8587/build-26-app`, not pushed yet), bundle built and uploaded to Play by the owner; real app not tested on a phone yet |
| Payments | Google Play: ₹299 a month with 3 days free, ₹1,299 a year with no trial. Play's test notification reached the server on 2027-01-01. Razorpay is off, kept for later |
| Website | astrodaily.co.in, `cc78d1a`, live |
| Ads | Not started. First: about ₹5,000, India only, after build 26 is live and one real trial works |

## To fix or check

- [ ] **Google Pay auto-pay** (2026-12-31). Still fails: 3 live tries, all "could not complete in time" at the approval step, the third (14:26) after auto-pay was cut from 10 years to 12 payments. So length alone was not the cause. Paytm works. Next: another person's Google Pay, PhonePe, and a Razorpay support ticket.
- [ ] **Why the app's payment proof failed its signature check** (2026-12-31). People who paid no longer see an error, because the server now asks Razorpay. The cause is still unknown. Look for `Razorpay purchase accepted` or `refused` in the Railway logs after the next payment.
- [ ] **UPI apps show the account holder's name, not AstroDaily.** The website is verified in Razorpay, but it still refuses the brand name AstroDaily: owner asks support. Build 21 explains the name above the pay button.
- [ ] **Old hard-paywall tests depend on the date** (2026-12-30). 3 tests in `test_hard_paywall` fail on some days; not caused by newer changes.
- [ ] **Dates in the paywall clip** need a refresh before 16 April 2027.

## Build 26: after Google approves it

- [ ] Tester trial on the owner's phone (Play Billing Lab, test card), then check that it reached the server.
- [ ] One real trial from a Google account that is not a tester, with UPI: AutoPay, Meta and Firebase count it once, and the "Your Premium continues tomorrow" push arrives.
- [ ] Walk the real build 26 on a phone, English and Hindi, also with large text.
- [x] Website says the app is open, English and Hindi (2027-01-01).
- [ ] Play listing text for the open app.
- [ ] Push the app branch.
- [ ] `/v1/plans` still lists `trial_days: 3` for yearly. The app ignores it; correct it in the next server change.

## Test build 21 on a phone (includes everything in build 20)

- [ ] "Remind me" appears, also after a restart (its Android receivers were missing since 2026-12-23).
- [ ] First Google sign-in works without a second tap.
- [ ] Premium chat shows no "messages left today".
- [ ] ₹1 trial, also with the internet off right after paying.

## Build 21: Dhruv starts conversations

- [x] "Name in your UPI app" line above the pay button (749 app tests passed; not seen on a phone).
- [x] Server part combined with `2d653bf` (migration 0033): 1,195 tests passed, only the 3 old date tests fail.
- [x] Version 1.0.0+21 committed, pushed to `main` and built.
- [x] Server part live 2026-12-31 (`bcfd12b`, migration 0033 applied).
- [ ] Owner uploads build 21 to internal testing.
- [ ] Before setting `DHRUV_FOLLOWUPS_ENABLED=true`: update the public privacy page and test with the real AI. Off by default.

## Build 22 (in progress)

- [ ] Paywall video keeps playing when the notification panel is pulled down.
- [ ] After a failed Razorpay payment: "Try again with another UPI app, like Paytm or PhonePe."
- [ ] The name shown above the pay button comes from the server (`UPI_RECEIVER_NAME`); empty, or Play billing, means no line.

## Next feature: My Family (queued 2026-12-31, not started)

Goal: a person adds their family once, then sees each one's chart, day and match from one place.
Owner picks the coder before work starts. Checked against `origin/main` (server `805e3b4`, app `f0d539e`, 1.0.0+23).

**Already there**
- Server: save, list, edit and delete people (`/v1/profiles`), each person's chart and daily card, matching. Unknown birth time and approximate birth place work.
- App: "Add a person" exists only inside Compatibility. Saved people also show as chips on the Chart tab (Premium only).

**Missing**
- No Family page, and no relation (mother, son): only a name.
- The app cannot edit a saved person's details (only add a missing time or city) or delete them. At the limit the app shows only the general "could not save" message.
- Adding a person demands an exact birth time, though the server does not.
- Limit is 5 people including the user (`max_profiles_per_user`).

**Step 1: add and manage**
- [ ] Server: optional `relation` on `birth_profiles` (spouse, mother, father, son, daughter, brother, sister, grandparent, friend, other), with a migration, the export and tests. Old profiles stay valid with none.
- [ ] Server: raise the limit (suggested 10 including the user).
- [ ] App: "My family" row on Me, opening a list with add, edit and delete (delete asks first).
- [ ] App: relation picker on the add form, "I don't know the birth time", and a clear message at the limit.
- [ ] App: Compatibility and the Chart tab use the same people. No second list.
- [ ] "Me" stays the user's own profile: it cannot be deleted from the family list or used as a relative's name.

**Step 2: use it**
- [ ] Person page: their day, chart and running dasha, and "Match with me" where it makes sense (not for parents, children or siblings).
- [ ] "Family today" strip on Today: one line per person.
- [ ] Dhruv: "Ask about Mum". He knows the relation and never does marriage matching between close relatives.

**Step 3: later, only if people use it**
- [ ] Family birthdays and dasha changes as notifications, off by default.

**Owner decides**
- [ ] Limit: 10?
- [x] Free or Premium: no split needed. New accounts must be on Premium or the trial because of the hard paywall (owner, 2026-12-31). Accounts made before `HARD_PAYWALL_FROM` can still be free: they keep today's locks (other people's charts), and this feature adds no new ones.

**Before release**
- [ ] Lawyer: other people's birth details, and children under 18. India's DPDP rules on parental consent and tracking children are reported to apply from May 2027. Until checked: no notifications or analytics about a child's profile.
- [ ] Update the privacy page and `docs/privacy-and-data.md`.

## Next after My Family: daily cards, widget prompt, six choices (approved 2026-12-31, not started)

Coder: Claude Sonnet 5.6, medium (owner). Starts when My Family step 1 is finished, on top of its branch.

**"For today" on the Today screen**
- [ ] One row swiped sideways, under the area scores. One card at a time with the next one peeking in. Read only: no arrows, nothing to tap.
- [ ] Order: colour to wear, good time (and the time to go easy), food to skip, travel direction, hair and nails. A card with nothing to say that day is left out.
- [ ] Server: work these out per day and city. Tithi, Rahu Kaal, Abhijit and Disha Shool exist; colour, food and hair rules are new. Use the tithi at sunrise for the whole day.
- [ ] An astrologer checks the colour, food, hair and travel rules before release (sources disagree).

**Widget prompt**
- [ ] Bottom sheet with three widgets to choose from: Colour and more (new), Your day, Planets.
- [ ] Shown on the 3rd launch, or the 2nd if it is on a later day, once Today has loaded. Never over another popup or when a widget is already added.
- [ ] "Not now" waits 14 days; after two it stops. The button on Me stays.
- [ ] Android: ask for the chosen widget (today it can only ask for one). Where the phone cannot, show the manual steps.

**Onboarding question**
- [ ] Six choices, two per row with icons: Love & marriage, Job or business, Money, Family, Studies, Something else.
- [ ] "Something else" opens a text box; Dhruv picks the topic and the user confirms or changes it.
- [ ] After Love & marriage: someone in mind, waiting to meet someone, or having problems. Only the first asks for another person's birth details.

## Before ads

- [ ] One real Google Play trial from an account that is not a licence tester: name on the UPI screen, Premium opens, cancel works.
- [x] Website Pricing, Refunds and Terms describe Google Play billing and the 3-day trial (`461c316`, 2027-01-01).
- [ ] Google Pay works.
- [ ] One real trial is counted once in Meta (StartTrial).
- [ ] Google Play alternative billing: enrol, or the owner accepts the risk. In India another gateway is only allowed next to Play billing.
- [ ] Check `HARD_PAYWALL_FROM` on Railway (API and both crons). The API still has the internal-testing time, 2026-12-29T14:52:18Z.
- [ ] Ad version of the video.
- [ ] New website screenshots without a name or birth details.

## Done

### 2027-01-01

- **Build 26 server** (`02af067`, `5e082fa`, migration 0036): open app, one closable paywall, new Dhruv limits, trial-end reminder, price shown as Google Play shows it. Live 18:42 IST.
- **Build 26 app** (`e7672de`, `b90bf24`): first good date free, one live Dhruv reply, a simpler paywall with the trial video and one button, calmer Today, whole prices (₹299), one shared gradient Premium button, no trial on yearly.
- **Tests**: 1,019 passed, 17 skipped, 2 failed on `e7672de`. Both were faults in the tests, fixed in `b90bf24`; those two files pass. The full set was not run again, as no app code changed.
- **Reminder job fixed**: `notifications-cron` was on `BILLING_PROVIDER=fake` with no Google Play key, so the trial-end push could never have been sent.
- **Website and privacy**: Google Play billing, 3-day trial and full Hindi privacy (`461c316`, server `47c9208`).

### 2026-12-31

- **Payment error after a successful payment** (`2d653bf`): the server asks Razorpay when the proof doesn't check out, and logs the reason. New settings `RAZORPAY_MONTHLY_CYCLES` (12) and `RAZORPAY_YEARLY_CYCLES` (2).
- **App updates decided by the server** (`149aac5`, app build 20): `UPDATE_SOFT_BELOW`, `UPDATE_HARD_BELOW`, `UPDATE_HARD_BUILDS`. None set, so nobody is asked to update.
- **Auto-pay date** on the Premium screen was a day late (`ab5fd64`).
- **Double auto-pay** closed (`bd2a14b`, migration 0032; app `2f57fcf`, build 19): one mandate per person.
- **Razorpay switched to live** with live keys, plans and webhook. First real ₹1 trial worked with Paytm and was cancelled the same day.
- **New paywall clip** with app screens and captions (`572f4c5`). It replaces the one that said "Dhruv" twice.
- **App build 20**: Google sign-in retry, reminder fix, premium chat counter, update screens.
- **Website**: new home page with Dhruv (`0ea9a87`); About, Pricing, Refunds and Contact pages, and Razorpay named in the legal pages (`7f993cf`).

### Earlier

- 2026-12-30: Razorpay backend deployed (`f943870`): second gateway, ₹1 trial, test users, webhook, cancel.
- 2026-12-29: Hard paywall backend deployed (`0921ebe`); app committed (`6a9dceb`), version 1.0.0+17 uploaded to Play internal testing; owner confirmed the paywall works.
