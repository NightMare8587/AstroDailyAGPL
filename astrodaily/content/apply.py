"""Add library wording to a card without touching the cached core."""
from typing import Any

from .catalog import Catalog

_LISTS = ("dos", "donts", "why")
_SINGLE = ("theme", "coming_up")


def _with_text(sig: dict[str, Any], catalog: Catalog, lang: str, seed: str) -> dict[str, Any]:
    from ..horoscope import hindi

    line = catalog.pick(sig["id"], sig["params"], lang, seed)
    if line is None and lang == "hi":
        text = sig.get("reason_hi") or hindi.signal_reason_hi(sig["id"], sig.get("params") or {})
        if text:
            return {**sig, "text": text, "text_lang": "hi"}
    if line is None and lang not in ("en", "hi"):
        line = catalog.pick(sig["id"], sig["params"], "en", seed)
    return {**sig, "text": line.text if line else None, "text_lang": line.lang if line else None}


def _localize_windows(windows: dict[str, Any] | None, lang: str) -> dict[str, Any] | None:
    if lang != "hi" or not windows:
        return windows
    from ..horoscope import hindi

    def one(w: dict[str, Any]) -> dict[str, Any]:
        label = w.get("label", "")
        return {**w, "label": w.get("label_hi") or hindi.window_label_hi(label),
                "reason": w.get("reason_hi") or hindi.window_reason_hi(label)}

    # Published apps find Rahu Kaal by its English name, else take the first avoid window: keep it first.
    avoid = sorted(windows.get("avoid", []), key=lambda w: w.get("label") != "Rahu Kaal")
    return {**windows, "best": [one(w) for w in windows.get("best", [])], "avoid": [one(w) for w in avoid]}


def localize(card: dict[str, Any], catalog: Catalog, lang: str, seed: str) -> tuple[dict[str, Any], bool]:
    """Return (card with ``text``/``text_lang`` on every signal, fully_in_requested_language).

    With no library line for Hindi, the engine's own Hindi wording fills ``text`` (``text_lang`` hi), so an
    older app shows Hindi without needing new fields. For English, no snippet keeps ``text`` None as before.
    The flag is true only when every shown suggestion has wording in the requested language.
    """
    out = dict(card)
    for name in _LISTS:
        out[name] = [_with_text(s, catalog, lang, seed) for s in card[name]]
    for name in _SINGLE:
        out[name] = _with_text(card[name], catalog, lang, seed) if card[name] else None
    if "windows" in card:
        out["windows"] = _localize_windows(card.get("windows"), lang)
    shown = out["dos"] + out["donts"] + ([out["theme"]] if out["theme"] else [])
    in_lang = bool(shown) and all(s["text_lang"] == lang for s in shown)
    return out, in_lang
