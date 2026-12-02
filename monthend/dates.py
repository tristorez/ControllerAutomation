"""Reading dates and periods as they appear on statements, invoices and exports."""

from __future__ import annotations

import calendar
import datetime as dt
import re

_MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.lower(): number for number, name in enumerate(calendar.month_abbr) if name})
_MONTHS["sept"] = 9
# French, as a Quebec vendor prints it: "20 octobre 2026".
_MONTHS.update({"janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
                "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12})

_MONTH_WORD = r"(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"

_MONTH_DAY_YEAR = re.compile(rf"\b({_MONTH_WORD})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b", re.IGNORECASE)
_DAY_MONTH_YEAR = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_WORD})\.?(?:,?\s+(\d{{4}}))?\b", re.IGNORECASE)
# A day, a month and a two-digit year: "30 Sep 26". Not a month and a day with the year after them ("1 September
# 26, 2026" is September 26).
_DAY_MONTH_SHORT_YEAR = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_WORD})\.?\s+(\d{{2}})\b(?!\s*,?\s*\d)",
                                   re.IGNORECASE)
_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_SLASHED = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})\b")


def _safe(year: int, month: int, day: int) -> dt.date | None:
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def parse_date(value, default_year: int | None = None, near: dt.date | None = None,
               order: str | None = None) -> dt.date | None:
    """Read a date from a cell or a piece of text.

    ``default_year`` fills in a missing year ("Sep 01" on a statement). ``order`` says how an
    all-number date such as 03/10/2026 is written, when the file it comes from has settled it:
    "dmy" (day first) or "mdy" (month first). Without it, ``near`` settles one that could be
    either: the reading closer to ``near`` wins.
    """
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    text = str(value).strip()
    if not text:
        return None

    if m := _ISO.search(text):
        return _safe(int(m.group(1)), int(m.group(2)), int(m.group(3)))

    # "30 Sep 26": read as a day, a month and a year only when that year is the one expected, so a page number
    # before a month and a day ("Page 1 September 30") is not taken for a date thirty years off.
    expected = default_year or (near.year if near else None)
    if expected and (m := _DAY_MONTH_SHORT_YEAR.search(text)) and abs(2000 + int(m.group(3)) - expected) <= 1:
        return _safe(2000 + int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)))

    # "Sep 1, 2026", then "1 September 2026": the groups that hold the month and the day.
    for pattern, month_at, day_at in ((_MONTH_DAY_YEAR, 1, 2), (_DAY_MONTH_YEAR, 2, 1)):
        if m := pattern.search(text):
            year = int(m.group(3)) if m.group(3) else (default_year or (near.year if near else None))
            if year:
                return _safe(year, _MONTHS[m.group(month_at).lower()], int(m.group(day_at)))

    if m := _SLASHED.search(text):
        a, b, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if year < 100:
            year += 2000
        month_first, day_first = _safe(year, a, b), _safe(year, b, a)
        if order == "dmy":
            return day_first
        if order == "mdy":
            return month_first
        candidates = [d for d in (month_first, day_first) if d]
        if not candidates:
            return None
        if len(candidates) == 1 or candidates[0] == candidates[1] or near is None:
            return candidates[0]   # month first is the default reading in Canada and the US
        return min(candidates, key=lambda d: abs((d - near).days))
    return None


def parse_period(text: str) -> tuple[dt.date, dt.date] | None:
    """Read 'September 1 to September 30, 2026' (or similar) as a start and end date."""
    if not text:
        return None
    m = re.search(
        rf"({_MONTH_WORD}\.?\s+\d{{1,2}})(?:,?\s+(\d{{4}}))?\s*(?:to|through|until|-|–|—)\s*({_MONTH_WORD}\.?\s+\d{{1,2}}),?\s+(\d{{4}})",
        text,
        re.IGNORECASE,
    )
    if m:
        end = parse_date(f"{m.group(3)} {m.group(4)}")
        start_year = int(m.group(2)) if m.group(2) else (end.year if end else None)
        start = parse_date(m.group(1), default_year=start_year)
        if start and end:
            if start > end:   # "December 1 to January 5, 2027"
                start = start.replace(year=start.year - 1)
            return start, end
    m = re.search(r"(\d{4}-\d{1,2}-\d{1,2})\s*(?:to|through|until|-|–|—)\s*(\d{4}-\d{1,2}-\d{1,2})", text)
    if m:
        start, end = parse_date(m.group(1)), parse_date(m.group(2))
        if start and end:
            return start, end
    return None


def month_key(date: dt.date) -> str:
    """2026-09-14 -> '2026-09'. The key a month's memory is filed under."""
    return f"{date.year:04d}-{date.month:02d}"


def month_label(date: dt.date) -> str:
    """2026-09-14 -> 'September 2026'."""
    return f"{calendar.month_name[date.month]} {date.year}"


def month_bounds(date: dt.date) -> tuple[dt.date, dt.date]:
    last = calendar.monthrange(date.year, date.month)[1]
    return date.replace(day=1), date.replace(day=last)


def key_label(key: str) -> str:
    """'2026-09' -> 'September 2026'. Raises ValueError when ``key`` is not a month's key."""
    return month_label(dt.date.fromisoformat(key + "-01"))


def next_month_key(key: str) -> str:
    """The month after a month: "2026-12" -> "2027-01"."""
    year, number = int(key[:4]), int(key[5:7])
    return f"{year + number // 12:04d}-{number % 12 + 1:02d}"


def day_text(date: dt.date) -> str:
    """2026-09-01 -> 'Sep 1, 2026'."""
    return f"{date:%b} {date.day}, {date.year}"


def in_month_of(text: str) -> dt.date | None:
    """Find a month named in free text ('..., September 2026') and return its first day."""
    m = re.search(rf"\b({_MONTH_WORD})\.?,?\s+(\d{{4}})\b", text or "", re.IGNORECASE)
    if not m:
        return None
    return _safe(int(m.group(2)), _MONTHS[m.group(1).lower()], 1)


_PADDED_DAY = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)([a-z]*) 0(\d)\b")


def tidy(text: str) -> str:
    """'Sep 01, 2026' -> 'Sep 1, 2026'. Dates are formatted with a padded day everywhere (the only
    form that works the same on Windows and macOS) and tidied here before a person reads them."""
    return _PADDED_DAY.sub(r"\1\2 \3", text) if text else text
