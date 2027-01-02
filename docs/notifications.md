# Notifications (status: backend built 2026-11-27; planet change alerts added 2026-11-28; nothing sent yet)

Two message kinds: **the daily card** and **planet change alerts** (below). The daily card is sent at a local time the user picks (default 07:30), off until
they opt in (it is on by default once the phone allows notifications, and can be switched off in the app). It shows the first suggestion in the user's language and the best time window.

## API (all under `/v1/me`, login required; writing needs consent)
- `GET /notifications`: daily on/off, time, language, devices (no tokens), `ready_to_send`.
- `PUT /notifications` `{daily_enabled?, daily_time?, transit_enabled?}`: opt in or out, choose the time (local, `HH:MM`). The two switches are independent; both are **on by default** (07:30). A message still needs the phone's own permission: a user without a registered device gets nothing. The settings row is created with these defaults when the first device registers (or on the first `PUT`). Accounts that already had a row keep what they chose.
- `POST /devices` `{token, platform: android|ios|web, dhruv?: boolean}`: register the FCM token. The flag defaults to
  false on each registration. Same token again refreshes it;
  a token that was on another account moves here (a token belongs to the phone). Max 10 per account.
- `DELETE /devices/{id}`: remove one. Someone else's device returns 404.
- `GET /export` now lists notification settings and devices, never the tokens.
- Deleting the account removes devices, settings and send history.

## How delivery works
`python -m astrodaily.tools.send_notifications [--dry-run]` is a separate run, started every 5 to 10 minutes by a
scheduler, never inside the web process. For each opted-in, consented user with a birth profile and an active
device it asks: has this user's send time passed in their own timezone (home city, else birth place), within
`NOTIFY_MAX_LATE_MINUTES` (default 180)? If so it **claims** that local day in `notification_log` (unique per
user, kind and date), builds the card (same wording and rotation as the app), sends to every active device,
and records `sent` or `failed`. Failed sends retry on the next runs, 3 attempts in all. A token that FCM says
is dead is disabled. Four concurrent runs against Postgres sent exactly one message.

`--dry-run` works out who would be messaged and writes and sends nothing.

## Dhruv reminders

Registered Dhruv devices receive scheduled reminders as high-priority data-only pushes. The data includes
`dhruv: "1"`, `title: "Dhruv"`, `body`, `click_action: "dhruv"`, `conversation_id` and the original reminder type.
One assistant message is saved to the conversation before each new send, and retries reuse that message.

The scheduler allows up to two Dhruv-started reminders per user per local day from 07:00 up to 21:00.
A requested worship reminder goes out from 07:00 and is exempt from the cap. Dhruv's bedtime nudge starts at
20:30. Other devices use the original timetable and delivery format. Premium offers and custom messages use
the app's copy and delivery format.

Each message is one fact from the chart or the calendar, what it is about, and one easy question with two or three
answers to tap (`notify/dhruv_texts.py`, at least three wordings per type and language, never the same one twice in a row
for a person). The worship reminder keeps its own words, without a question.

**Follow-ups** (`notify/followups.py`): for an event the person accepted, good luck at 08:00 that day and "how did it go?"
at 19:00, or at 11:00 the day after a trip or an event of several days. They count in the daily limit and go first: their
places are kept from the morning on, and the question goes before the good wishes. Not sent when the person already said how it went or
that it was called off. The push only says "Dhruv has a question for you"; its `type` is `followup`.

**Quiet when ignored.** `POST /v1/me/dhruv/seen` says Dhruv's message or tab was opened; a message to Dhruv counts too.
After three of his messages in a row that were neither, he writes at most once in seven days; after three more, not at all
until the person opens or writes to him. Only for accounts that ever called `seen`. Follow-ups, worship and fast reminders
are not held back and do not count.

**`dhruv_frequency`** in `GET`/`PUT /v1/me/notifications`: `daily` (default), `important` (follow-ups, birthday, a new life
period, big planet changes; at most one a day, not counting follow-ups) or `off` (Dhruv starts nothing, follow-ups included). Worship and fast
reminders have their own switches: neither setting stops them, and they do not use the one message of `important`. The
limit of two a day (worship not counted) and the hours stay the same for them.

**Totals:** `python -m astrodaily.tools.dhruv_stats [--days 14]` prints, per message type, sent, seen, answered within 24
hours and answered with a chip, and the accounts by frequency and by quiet state. It only reads.

## The morning message: "see how <planet> affects you today"
With a birth time, the daily message names the area of the day with the highest score and the planet behind it
(Career: Saturn, Money: Jupiter, Relationships: Venus, Health and energy: Mars, Mind and learning: Mercury), for example
"See how Saturn affects you today" / "Your career score today is 4 out of 5, led by Saturn (patience and hard work). Tap to see why."
Ties are shared out over the days so the same planet does not come up every morning. A tap opens that planet's card in
the app (`click_action` `planet:<area>`). Without a birth time (the cards need it) the plain "Your day ahead" message
is sent. A free account can read only the Career card in full, so its message is always about Career; a tap on another
planet's card shows the lock.

## Planet change alerts (`notify/transit.py`)
Sent at 09:00 local time on the day of the event, once per event (`notification_log.kind` is `tr:<planet>:<in|rx|dr>`),
by the same `send_notifications` run. Events: Mars, Mercury, Jupiter, Venus, Saturn and Rahu (Ketu moves with it)
changing sign, and Mars, Mercury, Jupiter, Venus and Saturn turning retrograde or direct. Sun and Moon are left out
(a sign change every month or every two days is noise). The text names the planet, the sign and the house counted
from the person's Moon sign; it gives no reading. Needs a birth profile (a Moon sign) and an active device.
The text says what the event touches in plain words (the area of life, not the house number) and a tap opens the Sky page
(`click_action` `sky`). The big events also get a **heads-up the morning before** (`notification_log.kind` `th:<planet>:<in|rx>`):
every turn to retrograde, and sign changes of Jupiter, Saturn and Rahu (about eight a year). Draft: which planets to
include, and the 09:00 time, are choices for the product owner.

## Hand-written messages (testing and announcements)
`POST /v1/admin/push` with the header `X-Admin-Key: <ADMIN_API_KEY>`. The endpoint does not exist (404) until `ADMIN_API_KEY` is set on the server.

```
curl -X POST https://<backend>/v1/admin/push -H "X-Admin-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"title": "Hello", "body": "A test", "click_action": "sounds", "email": "me@example.com"}'
```
- Target (exactly one): `email` (every active phone of that account), `token` (one FCM token) or `everyone: true` with `confirm_everyone: true`.
- `click_action` (optional): `today`, `chart`, `ask`, `sounds`, `me` or `premium`. A tap opens that screen; without it a tap opens the app as it was. The app needs build 1.0.0+2 or later for this.
- `dry_run: true` counts the phones and sends nothing. The answer says `sender: "fcm"` (really sent) or `"log"` (no credentials: nothing went out).
- Title up to 100 characters, body up to 500. The payload is `type: custom` and the `click_action`.
- The same thing as a script, from inside the service: `python -m astrodaily.tools.send_push --title ... --body ... --click-action sounds --email me@example.com [--dry-run]`.

## Accounts behind the hard paywall
While an account is locked (`billing/paywall.py`) the daily reminder, extras and Dhruv's own messages are skipped: a tap would
only reach the paywall. The one message left is the "saw Premium, did not buy" offer (next day 19:00, usual caps), which
then says what is waiting, for example "Your dates for the job are waiting."

## The extra messages (`notify/extras.py`)
One switch (`extras_enabled`, on by default; "Tips and reminders" in the Me tab). At most ONE extra goes to a person per
local day; the most important one that applies is chosen, then sent at its own time:
1. birthday 10:00 (their birth date) 2. a new main or shorter life period (dasha) 10:00, 3. Full Moon, New Moon or
Ekadashi 08:30, 4. the Moon enters their own sign 10:00 (first day only), 5. "ask the guide" on the day of a big planet
change 18:00, 6. Sunday week preview 18:00 (names the best and slow day for Premium only; taps open the week screen),
7. bedtime sound nudge 21:30 (one evening in four), 8. evening "tomorrow at a glance" 20:00 (opens the Calendar).
Logged under `x:<name>`, once per local day. The run is part of `send_notifications` (every 5 minutes).

## The worship reminder (`notify/worship.py`)
"Tuesday is Hanuman's day. A two-minute mantra and japa for today. Tap to begin." at 06:45 local time, tap opens the
worship screen (`click_action: worship`). Religious, so it is OFF until the person turns it on (`worship_enabled`; the
switch is in the Me tab and on the worship screen). Its own message: not part of the "one extra a day" rule. Weekday to
deity is the common traditional one (Mon Shiva, Tue Hanuman, Wed Ganesha, Thu Vishnu, Fri Lakshmi, Sat Shani, Sun Surya).

## The bell (inbox)
App notifications are also kept in `inbox_messages` (title, body, click_action; the latest 50 and nothing older
than 30 days per person) so the bell in the app can show one that was missed. `GET /v1/me/inbox` lists them with the
unread count; `POST /v1/me/inbox/read` marks all read. Deleted with the account.

## Privacy
Lock screens are public: the message holds one suggestion line and a time window, no name, no birth details. The
data payload is only `type`, `date`, `score`. The log keeps no message text.

## The daily plan
Up to six messages a day in six places (`notify/plan.py`; texts `notify/plan_texts.py`, sky positions
`notify/plan_sky.py`). Off unless `NOTIFY_PLAN_ENABLED=true`, set on the API **and** the cron. Off: nothing here runs and
every other module sends as described above.

**Who gets it.** An account with at least one active phone registered with `plan: 1` (app build 28 on). Older apps cannot
open every target, have no All/Fewer/Off setting or the new channels, and do not report being opened, so their accounts
keep exactly the old messages. A plan account is left out of the daily, transit, extra, fast, worship and offer runs, and
its older phones get no pushes.

| Place | Local time | Pool | Takes the place first | Channel |
|---|---|---|---|---|
| m1 | 07:30 or their time (07:00 to 21:00) | planet card; "Your day ahead" without a birth time | | morning |
| m2 | 10:00 | colour, food, travel, haircut, your day, Rahu Kaal, horoscope, best time | trial ends, dasha, planet change, Moon day, birthday; worship at 07:00 | morning |
| e1 | 17:00 | check a date, love match, fasts, calendar, love reading, good timings | Sunday: the week | evening |
| e2 | 18:45 | yogas, dasha, chart, ask Dhruv | fast reminder 19:00, Dhruv follow-up, offer | evening |
| n1 | 20:15, or 45 minutes after a later sunset | 3D sky | | night |
| n2 | 21:45 | sounds, tomorrow, next sky events | | night |

- Nothing from 22:00 to 07:00. A message over 45 minutes late is dropped. A push lives one hour, never past 22:00.
- At least 90 minutes apart (60 for n2 after a sky message that had to wait). Worship, fasts and trial end ignore gaps.
- Daily number `NOTIFY_PLAN_DAILY` (6). Places close in the order n2, m2, e2, e1, n1, m1.
- Worship, fast reminders, trial end: always sent, each uses a place. Worship takes the 10:00 place, so on a day that also
  has a 10:00 event the event still goes and the count drops the last pool message.
- Offers: free accounts, 18:45 only, at most one in 7 days. The old week offer is not sent (Sunday 17:00 replaces it).
- Days without opening the app (full days): 0-1 six, 2-3 four, 4-6 two, 7-29 Sunday 17:00 only, 30+ none.
- Setting `push_level`: all, fewer (2), off (only worship, fasts, trial end). Someone who had chosen Dhruv "off" is off;
  "important" gets at most a life period, planet change or birthday until they choose again. The older per-kind switches
  still count: `daily_enabled` is 07:30, `extras_enabled` the other pool places, `transit_enabled` planet changes.
- A text goes out only when it is true at that moment and the account can read what the tap opens. Repeats: same text 14
  days, same feature one full day (not planets or sky); a feature ignored three times rests 14 days.
- One `notification_log` row per person, place and day (`p:<place>`, template = text number), claimed before sending.

API for the app: `GET /notifications` adds `plan`, `push_level`, `notified_today`; `PUT` takes `push_level`;
`POST /app-activity {opened, features}`; `POST /notifications/{nid}/tapped {opened}` (`nid` and `text` are in the push data).

Recorded, without personal data: text sent (`template`), `tapped_at`, `opened_at` (the screen was reached), the time
each feature was last opened (`feature_opens`), the time the app was last opened. All are in the export and go with the account. The privacy page (and the website's) names these records.

Deploy: run migration 0037 (adds only), deploy, then set the two variables when build 28 is out.

## To go live (needs you)
1. Create a Firebase project and a service account with the Cloud Messaging role; set its JSON as
   `FCM_SERVICE_ACCOUNT_JSON` on Railway. Until then the run only logs.
2. Add a Railway cron service from the same image with start command
   `python -m astrodaily.tools.send_notifications` and schedule `*/5 * * * *`.
3. The Flutter app registers its token after login and consent (`POST /v1/me/devices`).

## Not built yet
Quiet hours for legacy reminders, a switch for each extra kind, and delivery metrics for legacy messages.
