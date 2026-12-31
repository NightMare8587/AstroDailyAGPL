"""Public Terms and Privacy pages, opened inside the app (and readable in any browser).

DRAFT: plain-language text written from what the code actually does (see docs/privacy-and-data.md).
It has not been reviewed by a lawyer and must be before real users sign up. Change LAST_UPDATED when
the text changes, and bump the app's consent version so people are asked again.
"""
from html import escape

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from ..config import get_settings

router = APIRouter(prefix="/legal", tags=["legal"], include_in_schema=False)

SUPPORT_EMAIL = "support@astrodaily.co.in"  # the address on the website; LEGAL_CONTACT_EMAIL overrides it
LAST_UPDATED = "31 December 2026"

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{title} · AstroDaily</title>
<style>
:root {{ color-scheme: dark; }}
body {{ margin: 0; background: #07061A; color: #F5F4FF; font: 16px/1.65 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  background-image: radial-gradient(520px 340px at 85% -60px, #3A2B93, transparent 70%); }}
main {{ max-width: 680px; margin: 0 auto; padding: 28px 20px 64px; }}
h1 {{ font-size: 26px; line-height: 1.2; margin: 0 0 6px; letter-spacing: -.01em; }}
h2 {{ font-size: 17px; margin: 30px 0 6px; }}
p, li {{ color: #D9D7F2; }}
ul {{ padding-left: 20px; }}
li {{ margin: 4px 0; }}
.meta {{ color: #9B98C2; font-size: 13px; margin: 0 0 8px; }}
.draft {{ margin: 16px 0 0; padding: 10px 12px; border-radius: 12px; background: #211F40; color: #CDBFFF; font-size: 13px; }}
a {{ color: #8FB4FF; }}
</style></head>
<body><main>
<h1>{title}</h1>
<p class="meta">Last updated {updated}</p>
<p class="draft">This is a plain-language draft. It describes what the app does today and may change before launch.</p>
{body}
</main></body></html>
"""

_TERMS = """
<h2>What AstroDaily is</h2>
<p>AstroDaily gives you a daily Vedic horoscope, good and avoid times for the day, a birth chart, calming sounds, and Dhruv, an AI astrologer you can ask questions. It is made for reflection and interest.</p>

<h2>It is not advice</h2>
<ul>
<li>Nothing in the app is medical, legal, financial or mental-health advice. Do not use it to decide those things.</li>
<li>Horoscope text, scores and times come from rules that are still being checked by a Jyotish reviewer. They can be wrong.</li>
<li>Dhruv is an AI, not a person or an astrologer. It can make mistakes. Check anything important yourself.</li>
<li>If you feel unsafe or are thinking of harming yourself, please call Tele-MANAS on 14416, or 112 in an emergency.</li>
</ul>

<h2>Your account</h2>
<ul>
<li>You sign in with Google. Keep your Google account secure; you are responsible for what happens through your account.</li>
<li>Give us your own details, or those of someone who has agreed. Do not use the app to harass, deceive or harm anyone, or to try to break or overload it.</li>
<li>You can delete your account at any time from the Me tab. This removes your account and everything in it, with no recovery.</li>
</ul>

<h2>Premium</h2>
<ul>
<li>Premium is a subscription, monthly or yearly, paid through Google Play or through Razorpay auto-pay (UPI or card). The price shown before you pay is the price you pay.</li>
<li>A trial may start with a small first payment, shown before you pay. The plan price is then charged when the trial ends unless you cancel before that.</li>
<li>It renews until you cancel it: in Google Play, or for Razorpay auto-pay from the Premium page in the app or your UPI or bank app. Razorpay auto-pay also ends by itself after the number of payments you approved when setting it up; you keep what you paid for and can subscribe again. Cancelling stops the next renewal and keeps your access until the end of the period you paid for.</li>
<li>Refunds follow Google Play's rules for Google Play purchases. For a Razorpay payment, write to us.</li>
</ul>

<h2>Your content</h2>
<p>The details and messages you enter remain yours. We use them only to run the app for you, as described in the <a href="/legal/privacy">Privacy Policy</a>.</p>

<h2>Sounds</h2>
<p>Some recordings in the sound library are shared by their authors under Creative Commons licences. The credit for each one is shown in the app next to the sound.</p>

<h2>The service</h2>
<p>We try to keep AstroDaily available and accurate, but we do not promise it will always work or be error free. We may change or stop features. We may suspend an account that breaks these terms.</p>

<h2>Changes</h2>
<p>If these terms change in a way that matters, the app will tell you and ask you to agree again.</p>

{contact}
"""

_PRIVACY = """
<h2>What we keep</h2>
<ul>
<li><b>Sign-in:</b> your Google account id, email, name and picture link.</li>
<li><b>About you:</b> first name, last name, date of birth, gender (optional), language, and your home city.</li>
<li><b>Birth profiles:</b> the birth date, time and place (with its coordinates) that you enter for yourself, family or friends, and how each person is related to you if you say, up to 10 including you.</li>
<li><b>Chat:</b> the messages you send Dhruv and its replies, so a conversation can continue.</li>
<li><b>Chat photos:</b> if you attach a photo, it is sent to Google Gemini with your message to write the answer. We do not save the photo itself; the chat keeps only a "[photo]" marker and your text. Do not send photos of documents or people you do not have permission to share.</li>
<li>On Android, you can ask Dhruv from a notification, and the question and reply are saved in your chat.</li>
<li><b>Feedback:</b> thumbs up or down on a day's card, and whether it felt accurate.</li>
<li><b>Reminders:</b> once you allow notifications on your phone, the daily reminder, planet alerts and a few extra tips (birthday, Moon days, a Sunday week preview, a bedtime sound reminder and an evening look at tomorrow, at most one a day) are on by default, and a weekday worship reminder is there if you turn it on, and you can switch them off in the Me tab. The latest messages we sent you are kept for up to 30 days so the bell in the app can show one you missed. We keep your reminder time and your phone's notification token.</li>
<li><b>Subscription:</b> your plan, when it ends, whether it renews, and the store's purchase or subscription id. Google Play or Razorpay takes the payment; we never see or hold your card or bank details.</li>
<li><b>Offers:</b> We keep when you last opened the Premium page and use that and your Dhruv usage to decide when to send occasional Premium offers. You can turn them off with the Offers switch in Me.</li>
<li><b>Consent:</b> which version of these terms you agreed to, and when.</li>
<li><b>Usage and crashes:</b> which screens and features you use (for example opening a tab or playing a sound), your language, whether you have Premium, and crash reports with your phone model and Android version. This never includes your name, birth details or chat messages, and it is collected only after you sign in and agree to these terms. It also records whether the app was installed or opened after one of our ads, together with your phone's advertising ID, which goes to Meta (see below) so we can tell whether our ads work.</li>
</ul>
<p>We do not store your IP address (it is used briefly in memory to limit abuse).</p>

<h2>Why</h2>
<p>To sign you in, work out your Moon sign and chart, write your daily card, send the reminders you allow, answer your chat questions, give you the Premium features you paid for, find and fix crashes, see which features are used, and improve the rules and wording.</p>

<h2>Who else sees it</h2>
<ul>
<li><b>Nobody else sees your birth details.</b> We do not sell your data and we show no ads inside the app.</li>
<li><b>Razorpay</b>, if you pay through it, receives your email address and the payment details you enter in its checkout.</li>
<li><b>Google</b> handles sign-in and payments (Google Play). It also runs the AI model (Gemini) that writes Dhruv's answers. Your chat message and the recent conversation go to Gemini, together with a short summary of your day and chart (Moon sign, birth star, ascendant, current period, today's score and times, and your city), and, when you ask about compatibility or name a saved person, the names you gave your saved people with their Moon signs, birth stars and compatibility scores. If you attach a photo, the photo is sent to Gemini with that message to answer it; we do not store the photo. If you write your own question under "Something else" when you start, that text is sent to Gemini to work out its topic; we do not save it. We do <b>not</b> send your name, email, birth date, birth time or coordinates.</li>
<li><b>Google (Firebase)</b> delivers push notifications once you allow them on your phone.</li>
<li><b>Google (Firebase Analytics and Crashlytics)</b> receives that usage and crash information.</li>
<li><b>Meta (Facebook SDK)</b> receives whether the app was installed or opened and your phone's advertising ID, so we can measure our own ads on Facebook and Instagram. It is switched on only after you sign in and agree, and off when you sign out.</li>
<li><b>Railway</b> hosts our servers and database. Data may be stored outside India.</li>
<li><b>GitHub</b> hosts the sound files. When a sound loads, GitHub can see your device's IP address, as with any web file.</li>
<li>Messages about self-harm are never sent to the model. They get a fixed reply with the Tele-MANAS helpline.</li>
</ul>

<h2>How long we keep it</h2>
<p>Until you delete it. You can delete a birth profile, a chat, or your whole account at any time from the app. Deleting the account removes everything above, with no recovery. We do not yet delete inactive accounts automatically. See <a href="https://astrodaily.co.in/delete-account.html">how to delete your account</a>.</p>

<h2>Your choices</h2>
<ul>
<li>See everything we hold about you: the export option in your account.</li>
<li>Change your name, date of birth, gender, language and city in the app.</li>
<li>Turn reminders off, delete a chat or profile, or delete your account.</li>
</ul>

<h2>Security</h2>
<p>Sessions use short-lived tokens, and the app stores them in your phone's secure storage. Traffic to our servers is encrypted. No system is perfectly secure.</p>

<h2>Children</h2>
<p>AstroDaily is not designed for children.</p>

{contact}
"""


def _contact_block() -> str:
    email = get_settings().legal_contact_email or SUPPORT_EMAIL
    return f"<h2>Questions or complaints</h2>\n<p>Write to <a href=\"mailto:{escape(email)}\">{escape(email)}</a>.</p>"


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(_PAGE.format(title=title, updated=LAST_UPDATED, body=body.format(contact=_contact_block())),
                        headers={"Cache-Control": "public, max-age=300"})


@router.get("/terms")
def terms() -> HTMLResponse:
    return _page("Terms and Conditions", _TERMS)


@router.get("/privacy")
def privacy() -> HTMLResponse:
    return _page("Privacy Policy", _PRIVACY)
