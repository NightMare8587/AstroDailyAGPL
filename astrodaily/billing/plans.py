"""The plans on sale. Prices here are what the app shows with the fake store; with Google Play the store's own
(localised) price is shown, and these stay the record of what was agreed."""
from dataclasses import dataclass

from ..config import get_settings


@dataclass(frozen=True)
class Plan:
    id: str
    period_days: int
    price_inr: int
    trial_days: int


def get_plans() -> dict[str, Plan]:
    """The plans on sale, with the prices from the settings (so a price change is an environment variable)."""
    s = get_settings()
    return {
        "monthly": Plan("monthly", 30, s.plan_monthly_price_inr, s.plan_trial_days),
        "yearly": Plan("yearly", 365, s.plan_yearly_price_inr, s.plan_trial_days),
    }
