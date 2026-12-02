"""Which currency an invoice is billed in, and the clinic's own currency.

The clinic's own currency is a setting, "Default currency" (CAD unless changed). It is the
currency the ledger is kept in, and the one an invoice is taken to be in when it does not
say. An invoice billed in any other currency is read as printed and flagged: what it cost
the clinic is what the ledger paid, in the clinic's own currency.

How an invoice says its currency, strongest first: a code or sign printed with its amounts
or its total ("Total due USD 1,234.56", "€1.234,56", "Amount (EUR)"); a line saying what
the amounts are in ("All amounts in US dollars", "Currency: GBP"). A currency only named
somewhere else on the page ("We also accept payment in USD") does not decide it, and
neither does a bare "$", which is the clinic's own dollar; the invoice is then taken to be
in the default currency, with a note when something suggests otherwise, such as a vendor's
address in the United States on a bill whose amounts carry only "$".

Standard library only: monthend.settings imports this before the tool's packages are installed.
"""

from __future__ import annotations

import re
from collections import Counter

DEFAULT = "CAD"

# The currencies offered in settings, and the names used in sentences.
NAMES = {
    "CAD": "Canadian dollars", "USD": "US dollars", "EUR": "euros", "GBP": "pounds sterling",
    "AUD": "Australian dollars", "NZD": "New Zealand dollars", "CHF": "Swiss francs", "JPY": "Japanese yen",
    "CNY": "Chinese yuan", "HKD": "Hong Kong dollars", "SGD": "Singapore dollars", "MXN": "Mexican pesos",
    "INR": "Indian rupees", "SEK": "Swedish kronor", "NOK": "Norwegian kroner", "DKK": "Danish kroner",
    "ZAR": "South African rand", "BRL": "Brazilian reais", "KRW": "South Korean won", "PLN": "Polish zloty",
    "ILS": "Israeli shekels", "AED": "UAE dirhams", "PHP": "Philippine pesos",
}
# Currencies whose own sign is a bare "$": in a clinic that keeps its books in one of them, "$" is that one.
DOLLAR_SIGN = {"CAD", "USD", "AUD", "NZD", "HKD", "SGD", "MXN"}

# A code as printed: capitals on their own, never inside a word ("CADENCE", "USDA"). PHP is left to
# its sign: on a web developer's bill it is a programming language.
_CODES = "|".join(sorted(set(NAMES) - {"PHP"}))
_CODE = re.compile(rf"(?<![A-Za-z])({_CODES}|CDN|RMB)(?![A-Za-z])")
_ALIAS = {"CDN": "CAD", "RMB": "CNY"}
# Signs that name their currency, longest first so "US$" is not read as "$". A single letter names one only
# printed against the sign ("A$", "S$"): in "Plan A $250.00" or "size S $45.00" it is a letter of the line.
_SIGNS = [
    (re.compile(r"(?<![A-Za-z])(?:U\.?S\.?D?|USA)\s?\$"), "USD"),
    (re.compile(r"(?<![A-Za-z])(?:C\$|(?:CA|CAN|CDN|CAD)\s?\$)"), "CAD"),
    (re.compile(r"(?<![A-Za-z])(?:A\$|(?:AU|AUD)\s?\$)"), "AUD"),
    (re.compile(r"(?<![A-Za-z])(?:NZ|NZD)\s?\$"), "NZD"),
    (re.compile(r"(?<![A-Za-z])(?:HK|HKD)\s?\$"), "HKD"),
    (re.compile(r"(?<![A-Za-z])(?:S\$|(?:SG|SGD)\s?\$)"), "SGD"),
    (re.compile(r"(?<![A-Za-z])(?:MX|Mex|MXN)\s?\$"), "MXN"),
    (re.compile(r"(?<![A-Za-z])R\$"), "BRL"),
    (re.compile(r"CN¥|(?<![A-Za-z])RMB¥?|元"), "CNY"),
    (re.compile("€"), "EUR"),
    (re.compile("£"), "GBP"),
    (re.compile("[¥円]"), "JPY"),
    (re.compile("₹"), "INR"),
    (re.compile("₩"), "KRW"),
    (re.compile("₪"), "ILS"),
    (re.compile("₱"), "PHP"),
    (re.compile(r"(?<![A-Za-z])zł"), "PLN"),
]
_WORDS = [
    (re.compile(r"\b(?:u\.?s\.?|united states|american) dollars?\b|\bdollars? (?:am[ée]ricains?|us)\b", re.I), "USD"),
    (re.compile(r"\bcanadian dollars?\b|\bdollars? canadiens?\b", re.I), "CAD"),
    (re.compile(r"\baustralian dollars?\b", re.I), "AUD"),
    (re.compile(r"\bnew zealand dollars?\b", re.I), "NZD"),
    (re.compile(r"\beuros?\b", re.I), "EUR"),
    (re.compile(r"\bpounds? sterling\b|\bbritish pounds?\b", re.I), "GBP"),
    (re.compile(r"\bswiss francs?\b", re.I), "CHF"),
    (re.compile(r"\bjapanese yen\b", re.I), "JPY"),
    (re.compile(r"\bmexican pesos?\b", re.I), "MXN"),
]
_BARE_DOLLAR = re.compile(r"(?<![A-Za-z$])\$")
_AMOUNT = re.compile(r"\d[.,]\d{2}(?!\d)")
# A code printed against an amount, after it ("USD 1,234.56", "(CAD) $1,039.60") or before it ("1.234,56 EUR").
_AMOUNT_AFTER = re.compile(r"\)?\s*[:=]?\s*[-(]?\s*[$€£]?\s*(?:\d{1,3}(?:[,.'\u00a0\u202f ]\d{3})+|\d+)[.,]\d{2}(?!\d)")
_AMOUNT_BEFORE = re.compile(r"\d[.,]\d{2}\s*\)?\s*\(?$")
# A line that says what the amounts are in.
_SAYS_CURRENCY = re.compile(r"\bcurrency\b|\bdevise\b|\b(?:all )?(?:amounts?|prices?|figures?|fees?|charges?)\s+(?:are\s+)?"
                            r"(?:(?:stated|shown|quoted|expressed|billed)\s+)?in\b|\bbilled in\b|\bpayable in\b|"
                            r"\bmontants?\s+en\b|\bin\s+\w+\s+dollars\b", re.I)
_TOTAL = re.compile(r"\btotal\b|\bamount due\b|\bbalance due\b|\bmontant d[uû]\b|\b[àa] payer\b|\bsolde\b", re.I)
# A vendor's address in the United States ("Austin, TX 78701") or in Canada ("Toronto, ON M5V 2T6").
_US_ADDRESS = re.compile(r"\b(?:A[KLRZ]|C[AOT]|D[CE]|FL|GA|HI|I[ADLN]|K[SY]|LA|M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|"
                         r"S[CD]|T[NX]|UT|V[AT]|W[AIVY])\s+\d{5}(?:-\d{4})?\b")
_CA_ADDRESS = re.compile(r"\b(?:AB|BC|MB|NB|NL|NS|NT|NU|ON|PE|QC|SK|YT)\s+[A-Z]\d[A-Z]\s?\d[A-Z]\d\b")


def clean(code: str | None, fallback: str = DEFAULT) -> str:
    """A setting's value as a currency code: "usd " is USD; anything that is not three letters is the fallback."""
    code = (code or "").strip().upper()
    return code if re.fullmatch(r"[A-Z]{3}", code) else fallback


def name(code: str) -> str:
    """"US dollars" for USD; the code itself for one with no name here."""
    return NAMES.get(code, code)


def _free(match: re.Match, taken: list[tuple[int, int]]) -> bool:
    """The match overlaps none of the spans already taken."""
    return not any(start < match.end() and match.start() < end for start, end in taken)


def _mentions(text: str) -> list[tuple[int, int, str, bool]]:
    """Where a piece of text names a currency, by sign, code or words: (start, end, code, a bare code), in order."""
    found: list[tuple[int, int, str, bool]] = []
    taken: list[tuple[int, int]] = []
    for pattern, code in _SIGNS:
        for match in pattern.finditer(text):
            if _free(match, taken):
                found.append((match.start(), match.end(), code, False))
                taken.append(match.span())
    for match in _CODE.finditer(text):
        if _free(match, taken):
            code = match.group(1)
            found.append((match.start(), match.end(), _ALIAS.get(code, code), True))
    for pattern, code in _WORDS:
        for match in pattern.finditer(text):
            found.append((match.start(), match.end(), code, False))
    return sorted(found)


def _named_in(text: str) -> list[str]:
    """The currencies a piece of text names by code, sign or words, in the order they appear."""
    return [code for _, _, code, _ in _mentions(text)]


def _against_an_amount(text: str, start: int, end: int) -> bool:
    """The code at ``text[start:end]`` is printed against an amount, before or after it."""
    return bool(_AMOUNT_AFTER.match(text, end) or _AMOUNT_BEFORE.search(text[:start]))


def from_text(rows: list[str], home: str = DEFAULT) -> tuple[str, str]:
    """The currency an invoice is billed in, from its printed rows, and a note when that is in doubt.

    Returns (code, note). The note is empty when the invoice says its currency, or says
    nothing that suggests it is not in ``home``.
    """
    home = clean(home)
    strong: list[str] = []          # printed with amounts, or on a line that says what the amounts are in
    on_total: list[str] = []
    elsewhere: list[str] = []
    bare_dollar = False
    for row in rows:
        with_amount = bool(_AMOUNT.search(row))
        if with_amount and _BARE_DOLLAR.search(row):
            bare_dollar = True
        says = bool(_SAYS_CURRENCY.search(row))
        # On a line with amounts, a bare code names the currency only printed against one of them (or on a line
        # that says what the amounts are in). Otherwise it is a word of the line: a lab test ("PT/INR"), a
        # defibrillator ("AED"), a diagnosis ("CHF").
        named = [code for start, end, code, bare in _mentions(row)
                 if not (bare and with_amount and not says and not _against_an_amount(row, start, end))]
        if not named:
            continue
        if with_amount and _TOTAL.search(row):
            on_total += named
        if with_amount or says:
            strong += named
        else:
            elsewhere += named

    def several(codes: list[str], chosen: str) -> str:
        others = sorted(set(codes) - {chosen})
        if not others:
            return ""
        return (f"It shows amounts in {chosen} and in {', '.join(others)}; it is read as billed in {chosen}, "
                f"the currency of its total.")

    if on_total:
        chosen = on_total[0]
        return chosen, several(strong, chosen)
    if strong:
        counts = Counter(strong)
        chosen = max(counts, key=lambda code: (counts[code], code == home))
        return chosen, several(strong, chosen)

    if bare_dollar and home not in DOLLAR_SIGN:
        return "USD", (f"Its amounts carry a bare \"$\", and the default currency is {home}; it is read as US dollars. "
                       "Check which dollar it is billed in.")
    foreign = sorted(set(elsewhere) - {home})
    if foreign:
        return home, (f"It names {', '.join(foreign)}, but not beside its amounts; it is read as billed in {home}, "
                      "the default currency. Check which currency it is billed in.")
    # A bill with two addresses, the vendor's and the clinic's: a vendor in another country is a reason to check.
    everything = "\n".join(rows)
    in_us, in_canada = len(_US_ADDRESS.findall(everything)), len(_CA_ADDRESS.findall(everything))
    if home == "CAD" and in_us and in_canada <= 1:
        return home, ("The vendor's address is in the United States and its amounts name no currency; it is read as "
                      "billed in CAD, the default currency. Check whether it was billed in US dollars.")
    if home == "USD" and in_canada and in_us <= 1:
        return home, ("The vendor's address is in Canada and its amounts name no currency; it is read as billed in USD, "
                      "the default currency. Check whether it was billed in Canadian dollars.")
    return home, ""


def from_answer(answer: str | None, home: str = DEFAULT) -> str:
    """The AI reader's answer for the currency ("USD", "US$", "€", "$", "Canadian dollars" or nothing) as a code."""
    home = clean(home)
    text = (answer or "").strip()
    if not text:
        return home
    named = _named_in(text) or _named_in(text.upper())
    if named:
        return named[0]
    if "$" in text or text.lower() in {"dollar", "dollars"}:
        return home if home in DOLLAR_SIGN else "USD"
    return clean(text[:3], home)
