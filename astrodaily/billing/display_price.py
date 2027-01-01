"""The Play price displayed by the app, separate from purchase verification."""
from decimal import Decimal

from babel.numbers import format_currency, get_currency_symbol, is_currency
from typing_extensions import TypedDict


class DisplayPrice(TypedDict):
    amount_micros: int
    currency: str


MAX_PRICE_MICROS = 10_000_000 * 1_000_000


def checked_price(value: object) -> DisplayPrice | None:
    if not isinstance(value, dict):
        return None
    amount, currency = value.get("amount_micros"), value.get("currency")
    if type(amount) is not int or not 0 < amount <= MAX_PRICE_MICROS:
        return None
    if not isinstance(currency, str) or len(currency) != 3 or not is_currency(currency) or currency in {"XTS", "XXX"}:
        return None
    return {"amount_micros": amount, "currency": currency}


def formatted_price(price: DisplayPrice) -> str:
    amount = Decimal(price["amount_micros"]).scaleb(-6)
    currency = price["currency"]
    separator = " " if get_currency_symbol(currency, locale="en_US") == currency else ""
    return format_currency(amount, currency, f"¤{separator}#,##0.######", currency_digits=False, locale="en_US")
