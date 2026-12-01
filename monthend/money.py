"""Money helpers.

Every amount in the engine is a ``Decimal`` in dollars and cents. Rounding is half-up,
which is how invoices round tax: 2,110.50 x 13% = 274.365 becomes 274.37. Python's default
(half-even) would give 274.36 and put a false cent between an invoice and its payment.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")

# A printed amount with exactly two decimals, e.g. 1,234.56 or $61,842.17. A negative may be
# written -1,234.56, 1,234.56- or (1,234.56), as an overdrawn balance or a credit can be.
# Strict on purpose: "100-4471-882", "13%" and "2026" must not look like money.
_PRINTED = re.compile(r"^\(?-?\$?(?:\d{1,3}(?:,\d{3})*|\d+)\.\d{2}\)?-?$")


def money(value) -> Decimal:
    """Any number-like value as a Decimal rounded half-up to cents. None and '' are zero."""
    if value is None or value == "":
        return ZERO
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, bool):
        raise TypeError("a boolean is not an amount")
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        # repr() gives the shortest text that round-trips, so 1408.04 stays 1408.04.
        number = Decimal(repr(value))
    else:
        parsed = parse_money(str(value))
        if parsed is None:
            raise ValueError(f"not an amount: {value!r}")
        return parsed
    return number.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_money(text: str) -> Decimal | None:
    """Read '$1,234.56', '(1,234.56)', '1,234.56-', '-1,234.56' or '1,234.56 CR'.

    Returns None when the text is not an amount. Brackets, a leading or trailing minus
    and a trailing CR all mean negative.
    """
    if text is None:
        return None
    cleaned = str(text).strip().replace("−", "-")
    if not cleaned:
        return None
    negative = False
    if cleaned.upper().endswith("CR"):
        negative, cleaned = True, cleaned[:-2].strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        negative, cleaned = True, cleaned[1:-1].strip()
    if cleaned.endswith("-"):
        negative, cleaned = True, cleaned[:-1].strip()
    if cleaned.startswith("-"):
        negative, cleaned = True, cleaned[1:].strip()
    cleaned = cleaned.replace("$", "").replace(",", "").replace(" ", "")
    if not re.fullmatch(r"\d+(?:\.\d+)?", cleaned):
        return None
    try:
        number = Decimal(cleaned).quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None
    return -number if negative else number


def is_printed_amount(token: str) -> bool:
    """True for a token that is an amount as printed on a statement or invoice."""
    return bool(_PRINTED.match(token.strip()))


def percent_of(amount: Decimal, rate_percent: Decimal | int | str) -> Decimal:
    """``amount`` x ``rate_percent`` / 100, rounded half-up to cents."""
    return (Decimal(amount) * Decimal(str(rate_percent)) / Decimal(100)).quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(amount: Decimal | None, blank: str = "") -> str:
    """1234.5 -> '1,234.50'; negatives in brackets, the way accountants write them."""
    if amount is None:
        return blank
    amount = Decimal(amount)
    text = f"{abs(amount):,.2f}"
    return f"({text})" if amount < 0 else text


def total(amounts) -> Decimal:
    """Sum of amounts as a Decimal (an empty list is 0.00)."""
    result = ZERO
    for amount in amounts:
        result += Decimal(amount)
    return result.quantize(CENT, rounding=ROUND_HALF_UP)
