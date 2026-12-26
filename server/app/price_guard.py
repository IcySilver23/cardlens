from __future__ import annotations

import re
from typing import Any

# Common Marketplace placeholder asks. These are not real asking prices, so the app
# must not compare them with market value or use them in profit and ROI math.
_SEQUENCE_PLACEHOLDERS = {
    "123", "1234", "12345", "123456",
    "321", "4321", "54321", "654321",
    "987", "9876", "98765", "987654",
}
_FREE_WORD = re.compile(r"\b(free|freebie|giveaway|giving away|no charge)\b", re.I)
_FREE_EXTRAS = re.compile(r"\bfree\s+(shipping|delivery|pickup|pick-up|local|drop\s*off)\b", re.I)
_DOLLAR_AMOUNT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)")


def placeholder_price_reason(value: Any) -> str | None:
    """Return a short reason if a number is a common placeholder, else None."""
    try:
        f = float(value)
    except Exception:
        return None
    if f != f or f < 0:
        return None
    if f == 0:
        return "it is listed as $0"
    if f == 1:
        return "single-dollar asks are common placeholders"
    if f != int(f) or f < 0:
        return None
    digits = str(int(f))
    if len(digits) >= 2 and len(set(digits)) == 1:
        return "repeated digits"
    if digits in _SEQUENCE_PLACEHOLDERS:
        return "counting digits"
    return None


def is_free_price_text(text: Any) -> bool:
    """True when text offers the item for free, ignoring phrases like free shipping."""
    s = str(text or "")
    if not _FREE_WORD.search(s):
        return False
    s = _FREE_EXTRAS.sub(" ", s)
    return bool(_FREE_WORD.search(s))


def placeholder_display(value: Any) -> str:
    try:
        f = float(value)
        if f == int(f):
            return f"${int(f):,}"
        return f"${f:,.2f}"
    except Exception:
        return str(value)


def placeholder_note(display: str, reason: str) -> str:
    if reason == "free":
        return (
            'The listing says "free", which is often a placeholder rather than a real asking price. '
            "Enter the real asking price to judge the deal."
        )
    return (
        f"The listing shows {display}, which looks like a placeholder price ({reason}), not a real asking price. "
        "Enter the real asking price to judge the deal."
    )


def placeholder_input_error(reason: str) -> str:
    if reason == "free":
        return "Free is not a firm asking price. Enter the real asking price in dollars, or leave the field empty."
    return (
        f"That price looks like a placeholder ({reason}). "
        "Enter the real asking price in dollars, or leave the field empty."
    )


def find_real_dollar_amount(text: str) -> float | None:
    """Find the first dollar amount in text that is not a placeholder."""
    for m in _DOLLAR_AMOUNT.finditer(str(text or "")):
        try:
            value = float(m.group(1).replace(",", ""))
        except Exception:
            continue
        if 0 <= value < 1_000_000 and placeholder_price_reason(value) is None:
            return round(value, 2)
    return None
