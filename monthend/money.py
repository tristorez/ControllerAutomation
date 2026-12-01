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
# The French form, as Quebec invoices print it: 420,00 or 1 234,56 (the space may be non-breaking).
# Exactly two digits after the comma, so it can never be an English thousands group (1,234).
_SPACES = "  \u00a0\u202f"
_PRINTED_FR = re.compile(r"^\(?-?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+),\d{2}(?:[ \u00a0\u202f]?\$)?\)?-?$")
_FRENCH = re.compile(r"(\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+),(\d{2})")
# The European form, as a German, Dutch, Italian or Spanish invoice prints it: 1.234,56 (a point
# between thousands, a comma before the cents); and the Swiss: 1'234.56. Both need a thousands
# group, so neither can be taken for an English amount (1.23) or a date (12.09.2026).
_PRINTED_EU = re.compile(r"^\(?-?(?:\d{1,3}(?:\.\d{3})+,\d{2}|\d{1,3}(?:['\u2019]\d{3})+\.\d{2})\)?-?$")
_EUROPEAN = re.compile(r"(\d{1,3}(?:\.\d{3})+),(\d{2})")
_SWISS = re.compile(r"(\d{1,3}(?:['\u2019]\d{3})+)\.(\d{2})")
# A currency sign printed against an amount: "€1,234.56", "US$1,234.56", "1.234,56€", "£45.00". It
# says which currency the amount is in (see monthend.currency), not what it is.
_SIGN = re.compile(r"^(?:(?:US|U\.S\.|C|CA|CAN|CDN|A|AU|NZ|HK|S|R|MX)?\$|[€£¥₹₩₪₱]|CHF\s?)|(?:\s?[€£¥₹₩₪₱]|\s?\$)$")


def without_sign(text: str) -> str:
    """An amount with any currency sign printed against it taken off, inside a minus or brackets too: "-€45.00" is "-45.00"."""
    text = text.strip()
    for _ in range(2):
        lead = ""
        while text[:1] in {"(", "-"} and len(text) > 1:
            lead, text = lead + text[0], text[1:]
        trail = ""
        while text[-1:] in {")", "-"} and len(text) > 1:
            trail, text = text[-1] + trail, text[:-1]
        text = lead + _SIGN.sub("", text) + trail
    return text
_ENGLISH = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")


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
    """Read '$1,234.56', '(1,234.56)', '1,234.56-', '-1,234.56' or '1,234.56 CR'; also '€1.234,56' or "CHF 1'234.50".

    Returns None when the text is not an amount. Brackets, a leading or trailing minus
    and a trailing CR all mean negative.
    """
    if text is None:
        return None
    cleaned = without_sign(str(text).strip().replace("−", "-"))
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
    cleaned = cleaned.replace("$", "").strip(_SPACES)
    if european := _EUROPEAN.fullmatch(cleaned) or _SWISS.fullmatch(cleaned):
        cleaned = re.sub(r"[.'\u2019]", "", european.group(1)) + "." + european.group(2)
    elif french := _FRENCH.fullmatch(cleaned):
        cleaned = re.sub(f"[{_SPACES}]", "", french.group(1)) + "." + french.group(2)
    else:
        cleaned = re.sub(f"[{_SPACES}]", "", cleaned)
        # Commas only as thousands separators: '1,234,56' is a misread, and it is not guessed at.
        if not _ENGLISH.fullmatch(cleaned):
            return None
        cleaned = cleaned.replace(",", "")
    if not re.fullmatch(r"\d+(?:\.\d+)?", cleaned):
        return None
    try:
        number = Decimal(cleaned).quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None
    return -number if negative else number


# A number with whatever decimals it shows, then at most a unit: '11,888 kWh', '0.1212', '511 m3', '13%'.
_NUMBER = re.compile(r"^\(?-?\s*\$?\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)\)?(?:\s*[A-Za-z%/°µ][^\d\s]*\d?)*\s*$")


def parse_number(text) -> Decimal | None:
    """A quantity, a unit price or a rate as printed, kept to every decimal it shows.

    Only amounts of money are rounded to cents. A utility bill prices a kilowatt-hour at
    0.1212: rounded to cents that is 0.12, and 11,888 kWh no longer multiplies out to the
    1,440.83 on the bill. A unit after the number ('kWh', 'm3', '%') is ignored; anything
    else that is not a plain number gives None.
    """
    if text is None:
        return None
    cleaned = str(text).strip().replace("−", "-")
    match = _NUMBER.match(cleaned)
    if match is None:
        return None
    try:
        number = Decimal(match.group(1).replace(",", ""))
    except InvalidOperation:
        return None
    negative = cleaned.startswith(("-", "(")) or cleaned.lstrip("(").startswith("-")
    return -number if negative else number


def is_printed_amount(token: str) -> bool:
    """True for a token that is an amount as printed on a statement or invoice.

    The English form (1,234.56), the French (1 234,56), the European (1.234,56) and the Swiss
    (1'234.56) all count, with or without a currency sign against them ("€1,234.56", "1.234,56€").

    A minus printed as the true minus sign (U+2212), as some accounting systems and typeset
    PDFs print it, counts as a minus, as it does in ``parse_money``.
    """
    token = without_sign(token.strip().replace("\u2212", "-"))
    return bool(_PRINTED.match(token) or _PRINTED_FR.match(token) or _PRINTED_EU.match(token))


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
