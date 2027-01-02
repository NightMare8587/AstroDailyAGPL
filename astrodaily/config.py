"""Backend configuration, read from environment variables (see .env.example)."""
import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache

from pydantic import Field, PrivateAttr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-0123456789"

_log = logging.getLogger(__name__)


def _whole_number(text: str) -> int | None:
    text = text.strip()
    return int(text) if re.fullmatch(r"[0-9]{1,10}", text) else None


FOREVER = datetime.max.replace(tzinfo=timezone.utc)  # a PREMIUM_EMAILS entry without a date
_INDIA = timezone(timedelta(hours=5, minutes=30))  # no daylight saving, and no time zone data needed to start
_AROUND = " \t\r\n\xa0\"'“”‘’"  # a pasted value keeps its quotes in Railway's field


def _premium_entry(entry: str) -> tuple[str, datetime] | None:
    """"email" or "email:YYYY-MM-DD" as the address and the last moment it is premium; None if it makes no sense."""
    email, colon, day = (part.strip(_AROUND) for part in entry.partition(":"))
    if not re.fullmatch(r'[^\s@"<>]+@[^\s@"<>]+', email):
        return None
    if not colon:
        return email.lower(), FOREVER
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
        return None
    try:
        last_day = date.fromisoformat(day)
    except ValueError:
        return None
    return email.lower(), datetime.combine(last_day, time.max, _INDIA)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    # The chat model is configuration, never hard-coded in logic.
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_api_key: str | None = None
    ephemeris_path: str | None = None
    # Shown on the public Terms and Privacy pages as the address for questions and complaints.
    legal_contact_email: str | None = None

    # Postgres. Railway provides DATABASE_URL as postgresql://...
    database_url: str | None = None

    # Google Sign-In: comma-separated OAuth client IDs (web, Android, iOS) allowed as token audience.
    google_client_ids: str = ""

    # Session tokens issued by this backend.
    jwt_secret: str | None = None
    access_token_minutes: int = 15
    # The home-screen widget refreshes in the background with its own narrow token (it can only read the widget card).
    widget_token_days: int = 30
    refresh_token_days: int = 60

    # Content library: show draft (unreviewed) wording. Keep false in production until a reviewer approves.
    content_allow_draft: bool = False
    # Meaning texts on the Chart tab (planets, houses, Lagna). Shown while still draft; set false to show only reviewed.
    chart_meanings_allow_draft: bool = True

    # Push notifications (Firebase Cloud Messaging). The service-account JSON, as one string. Without it the
    # dispatcher only logs what it would send.
    fcm_service_account_json: str | None = None
    # Secret for the hand-written push endpoint (POST /v1/admin/push). Unset: the endpoint does not exist.
    admin_api_key: str | None = None
    # Longest a daily message may be late (cron down, restarts) before the day is skipped, in minutes.
    notify_max_late_minutes: int = 180
    # The daily notification plan (docs/notifications.md): up to NOTIFY_PLAN_DAILY messages a day, for apps that can open
    # them. Off: everything behaves as before. Set both on the API service and on the cron.
    notify_plan_enabled: bool = False
    notify_plan_daily: int = 6
    offers_live: bool = False  # turn on after the app has the Offers switch
    offer_trial_live: bool = False  # turn on after Google Play makes the trial available

    # The hard paywall for NEW accounts (HARD_PAYWALL_FROM, an ISO time such as 2027-01-15T00:00:00Z). Accounts created at or
    # after it get one free answer and then need a subscription; older accounts never do. Unset: off for everyone.
    hard_paywall_from: datetime | None = None
    open_start_from: datetime | None = None
    early_paywall: bool = True
    open_start_chat_from: datetime = datetime(2026, 12, 29, 14, 52, 18, tzinfo=timezone.utc)
    # The clip on that paywall (PAYWALL_VIDEO): empty = none, "builtin" = the file in content/, or an https address.
    paywall_video: str = ""
    # Its captions as JSON, [{"from": 0.3, "to": 2.3, "text": "..."}]. Empty: those of the built-in clip, none for another address.
    paywall_video_captions: str = ""

    # App updates (docs/app-update.md), as Android build numbers. Builds below UPDATE_SOFT_BELOW are offered the update;
    # builds below UPDATE_HARD_BELOW, or listed in UPDATE_HARD_BUILDS (comma separated), must take it. Unset: off.
    update_soft_below: int | None = None
    update_hard_below: int | None = None
    update_hard_builds: str = ""

    # Subscriptions: which one gateway sells. "none": purchases are refused; "google": Google Play; "razorpay": Razorpay
    # auto-pay, offered only to apps that can open it; "fake": a stand-in store for testing (never with real users).
    billing_provider: str = "none"
    # Google Play (BILLING_PROVIDER=google): the app's package name, the service-account JSON (as one string) that may read
    # purchases in the Play Developer API, and how Google's real-time notifications (Pub/Sub push) are checked: the public
    # address Pub/Sub posts to (the token's audience) and the service-account e-mail the push is signed as.
    google_play_package_name: str = "com.consumers.astrodaily"
    google_play_service_account_json: str | None = None
    google_play_rtdn_audience: str | None = None
    google_play_rtdn_service_account: str | None = None
    # Razorpay: API keys, the webhook's secret and the plan ids made in the Razorpay dashboard. The first payment is
    # RAZORPAY_TRIAL_PAISE (100 = ₹1), the plan amount is charged RAZORPAY_TRIAL_HOURS later, and access runs
    # RAZORPAY_GRACE_HOURS past a charge date while the bank takes the money.
    # The names without TEST are the live keys. RAZORPAY_TEST_USERS (e-mails, comma separated) always get Razorpay with the
    # TEST keys and plans, whatever BILLING_PROVIDER says: no real money, for trying it on the live server.
    razorpay_test_users: str = ""
    razorpay_test_key_id: str | None = None
    razorpay_test_key_secret: str | None = None
    razorpay_test_webhook_secret: str | None = None
    razorpay_test_plan_id_monthly: str | None = None
    razorpay_test_plan_id_yearly: str | None = None
    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = None
    razorpay_webhook_secret: str | None = None
    razorpay_plan_id_monthly: str | None = None
    razorpay_plan_id_yearly: str | None = None
    razorpay_trial_paise: int = Field(100, ge=100)
    razorpay_trial_hours: int = Field(24, ge=1)
    razorpay_grace_hours: int = Field(24, ge=0)
    # How many charges a new auto-pay is set up for (RAZORPAY_MONTHLY_CYCLES 1-120, RAZORPAY_YEARLY_CYCLES 1-10). After the
    # last one the person subscribes again. Auto-pays that exist already keep the number they were made with.
    razorpay_monthly_cycles: int = 12
    razorpay_yearly_cycles: int = 2
    # The name UPI apps show as the receiver of a Razorpay payment (UPI_RECEIVER_NAME). The app explains it above the pay
    # button. Empty, longer than 60 characters or more than one line: the app says nothing about it.
    upi_receiver_name: str = ""
    # What the plans cost, in rupees (PLAN_MONTHLY_PRICE_INR, PLAN_YEARLY_PRICE_INR, PLAN_TRIAL_DAYS). With Google Play the
    # store's own price is what is charged; these are what the app shows and what was agreed.
    plan_monthly_price_inr: int = Field(49, ge=1)
    plan_yearly_price_inr: int = Field(399, ge=1)
    plan_trial_days: int = Field(7, ge=0)
    # Free Premium by e-mail (PREMIUM_EMAILS, docs/billing.md): "a@example.com, b@example.com:2027-03-31". Empty: off.
    premium_emails: str = Field("", repr=False)
    _premium_until: dict[str, datetime] = PrivateAttr(default_factory=dict)
    # What a person without a subscription gets.
    chat_free_daily_message_limit: int = 3    # user messages per rolling 24 hours; paying users have no daily limit
    chat_free_topic_message_limit: int = 3    # extra messages per 24 hours for chats opened from a screen ("Ask about this"); they do not use the main allowance
    free_calendar_days_ahead: int = 1         # days after today a free account can open (1 = today and tomorrow)
    datecheck_free_tasks: str = "travel,celebration,job"  # the "pick a date" activities a free account can check (comma separated); the rest are Premium
    daily_horoscope_requires_premium: bool = True  # the written paragraph, the planet cards and the time windows

    # AI chat. Cost and safety limits, all adjustable without a release.
    # Premium and trial accounts have no daily limit, only these, against bots: more than a person typing reaches.
    chat_premium_per_minute: int = Field(10, ge=1)
    chat_premium_per_hour: int = Field(120, ge=1)
    chat_max_message_chars: int = 1000
    chat_max_image_bytes: int = 4_000_000  # one JPEG/PNG photo per chat message, checked by content (not base64 size)
    chat_history_messages: int = 12           # most recent messages sent to the model as history
    chat_compact_keep_messages: int = 4       # when history reaches the limit, older messages are summarised and this many stay
    chat_max_output_tokens: int = 600
    chat_timeout_seconds: int = 30
    chat_max_conversations: int = 50          # per account; the oldest are not auto-deleted, new ones are refused

    # Dhruv notices an event the person mentions and, if they say yes, wishes them luck and asks how it went.
    # Off: nothing is noticed, offered or sent.
    dhruv_followups_enabled: bool = False

    # Written daily horoscope (Gemini, saved per profile, day and language). 0 free limit = no limit (everything free).
    daily_horoscope_free_limit: int = 0       # days of written horoscope one account gets free; later days need Pro
    daily_horoscope_max_output_tokens: int = 900
    # The early-morning job that writes today's horoscope for people who used the app recently.
    daily_horoscope_active_days: int = 7      # "active" = the app signed in or refreshed within this many days
    daily_horoscope_build_workers: int = 4    # model calls in parallel
    daily_horoscope_build_max_errors: int = 20  # stop the run after this many failures (outage or quota)

    # Most birth profiles one account may keep (the user's own plus family).
    max_profiles_per_user: int = 10

    # Rate limiting, requests per minute per client IP (sliding window, in memory).
    rate_limit_enabled: bool = True
    rate_limit_panchang_per_minute: int = 60
    rate_limit_auth_per_minute: int = 10
    rate_limit_default_per_minute: int = 120
    rate_limit_chat_per_minute: int = 10
    rate_limit_understand_per_account_hour: int = 30  # "Something else" questions: room for many honest rewrites
    # Header holding the real client IP, set by the platform's proxy. Railway overwrites any value the
    # client sends in X-Real-IP, so it is safe to trust there. Default: x-real-ip in production, none locally.
    client_ip_header: str | None = None

    @field_validator("hard_paywall_from", "open_start_from", mode="before")
    @classmethod
    def _empty_is_off(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("notify_plan_enabled", mode="before")
    @classmethod
    def _plan_on_or_off(cls, v: object) -> bool:
        text = str(v).strip(_AROUND).lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text not in ("", "0", "false", "no", "off", "none"):
            _log.warning("NOTIFY_PLAN_ENABLED is not true or false, so it is off")
        return False

    # A typo must not give more than was meant: anything that is not 0 to 6 sends the "Fewer" number.
    @field_validator("notify_plan_daily", mode="before")
    @classmethod
    def _daily_number(cls, v: object) -> int:
        if v is None or not str(v).strip():
            return 6
        number = _whole_number(str(v))
        if number is None or number > 6:
            _log.warning("NOTIFY_PLAN_DAILY is not a number from 0 to 6, so it is 2")
            return 2
        return number

    # A mistake in one of these must only switch it off, never stop the server from starting.
    @field_validator("update_soft_below", "update_hard_below", mode="before")
    @classmethod
    def _build_or_off(cls, v: object, info: ValidationInfo) -> int | None:
        if v is None or not str(v).strip():
            return None
        number = _whole_number(str(v))
        if number is None:
            _log.warning("%s is not a build number, so it is off", info.field_name.upper())
        return number

    @field_validator("razorpay_monthly_cycles", "razorpay_yearly_cycles", mode="before")
    @classmethod
    def _cycles_or_default(cls, v: object, info: ValidationInfo) -> int:
        default = cls.model_fields[info.field_name].default
        if v is None or not str(v).strip():
            return default
        most = 120 if info.field_name == "razorpay_monthly_cycles" else 10
        number = _whole_number(str(v))
        if number is None or not 1 <= number <= most:
            _log.warning("%s is not a number from 1 to %d, so it is %d", info.field_name.upper(), most, default)
            return default
        return number

    @field_validator("upi_receiver_name")
    @classmethod
    def _one_short_line_or_empty(cls, v: str) -> str:
        name = v.strip()
        if len(name) > 60 or len(name.splitlines()) > 1:
            _log.warning("UPI_RECEIVER_NAME is too long or has a line break, so it is off")
            return ""
        return name

    @field_validator("update_hard_builds", mode="before")
    @classmethod
    def _builds_or_off(cls, v: object) -> str:
        text = "" if v is None else str(v)
        parts = [part for part in text.split(",") if part.strip()]
        if any(_whole_number(part) is None for part in parts):
            _log.warning("UPDATE_HARD_BUILDS is not a list of build numbers, so it is off")
            return ""
        return text

    # Read once, here. A bad entry is left out on its own, and the log never holds its text: it is someone's address.
    @model_validator(mode="after")
    def _read_premium_emails(self) -> "Settings":
        # Positions count what is written between the separators: blanks, as in "a,,b", are not entries.
        entries = [e for e in re.split(r"[,;\r\n]", self.premium_emails) if e.strip(_AROUND)]
        for position, entry in enumerate(entries, 1):
            read = _premium_entry(entry)
            if read is None:
                _log.warning("PREMIUM_EMAILS entry %d is not an e-mail or e-mail:YYYY-MM-DD, so it is skipped", position)
                continue
            email, until = read
            self._premium_until[email] = max(until, self._premium_until.get(email, until))
        return self

    @property
    def premium_until(self) -> dict[str, datetime]:
        return self._premium_until

    @property
    def update_hard_build_set(self) -> set[int]:
        return {n for part in self.update_hard_builds.split(",") if (n := _whole_number(part)) is not None}

    def ip_header(self) -> str | None:
        if self.client_ip_header is not None:
            return self.client_ip_header.strip().lower() or None
        return "x-real-ip" if self.app_env == "production" else None

    @property
    def google_client_id_list(self) -> list[str]:
        return [c.strip() for c in self.google_client_ids.split(",") if c.strip()]

    def require_jwt_secret(self) -> str:
        if self.jwt_secret:
            return self.jwt_secret
        if self.app_env == "local":
            return _DEV_JWT_SECRET
        raise RuntimeError("JWT_SECRET must be set when APP_ENV is not 'local'")


@lru_cache
def get_settings() -> Settings:
    return Settings()
