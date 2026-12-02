"""Comparing names: vendors on invoices, payees in the ledger, descriptions on bank statements.

Bank statements shorten and upper-case payee names ("EFT PAYMENT NORTHLINE PHARMA WHOLESA"),
so comparison works on words, lets a bank word be the start of a ledger word, and recognises
initials ("KMS" for Kestrel Merchant Services).
"""

from __future__ import annotations

import re
import unicodedata

# Company-form and joining words that carry no identity ("&" is dropped with the punctuation).
_LEGAL = {"INC", "LTD", "LIMITED", "CORP", "CORPORATION", "CO", "COMPANY", "LLC", "LLP", "LP", "THE", "AND"}

# Words banks add around the payee name. They say how money moved, not who it went to.
_BANK_NOISE = {
    "EFT", "PAYMENT", "PMT", "PYMT", "DEPOSIT", "DEP", "TRANSFER", "TRF", "TFR", "REFUND",
    "PREAUTHORIZED", "PRE", "AUTHORIZED", "DEBIT", "CREDIT", "PAD", "TO", "FROM", "BILL",
    "ONLINE", "INTERAC", "WIRE", "ACH", "POS", "PURCHASE", "WITHDRAWAL", "CHEQUE", "CHQ",
    "MISC",
}


def plain(text: str | None) -> str:
    """Upper-case, accents removed, punctuation turned into spaces."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^A-Za-z0-9]+", " ", text).upper()
    return re.sub(r"\s+", " ", text).strip()


def words(text: str | None, drop: set[str] = frozenset()) -> list[str]:
    return [w for w in plain(text).split() if w not in drop]


def vendor_key(name: str | None) -> str:
    """A stable key for a vendor name: 'PawPrint Practice Software Ltd.' -> 'pawprint-practice-software'."""
    return "-".join(w.lower() for w in words(name, drop=_LEGAL))


def slug(text: str | None) -> str:
    """Lower-case words joined by hyphens, for folder names and identities."""
    return "-".join(w.lower() for w in plain(text).split())


def _initials(name_words: list[str]) -> str:
    return "".join(w[0] for w in name_words if w)


def _is_vowelless_short_form(short: str, full: str) -> bool:
    """GRP for GROUP, MGMT for MANAGEMENT: same first letter, no vowels, letters in order."""
    if len(short) < 3 or short[0] != full[0] or any(ch in "AEIOU" for ch in short):
        return False
    position = 0
    for ch in short:
        position = full.find(ch, position)
        if position < 0:
            return False
        position += 1
    return True


def _word_matches(bank_word: str, candidates: list[str], initials: str) -> bool:
    """A bank word matches when it equals, starts, abbreviates, or is the initials of a ledger name."""
    if len(bank_word) >= 2 and bank_word == initials:
        return True
    for candidate in candidates:
        if candidate == bank_word:
            return True
        # Truncation at the bank: WHOLESA for WHOLESALE, INS for INSURANCE, L for LAB.
        if candidate.startswith(bank_word):
            return True
        # Truncation in the ledger is rarer but harmless to allow for longer words.
        if len(candidate) >= 4 and bank_word.startswith(candidate):
            return True
        if _is_vowelless_short_form(bank_word, candidate):
            return True
    return False


def payee_score(bank_description: str, payee: str, memo: str = "") -> float:
    """How well a bank description names a ledger payee, from 0.0 to 1.0.

    The score is the share of the bank's meaningful words found in the payee name (full
    weight) or the memo (half weight). Single letters count for little.
    """
    bank_words = words(bank_description, drop=_BANK_NOISE | _LEGAL)
    if not bank_words:
        return 0.0
    payee_words = words(payee, drop=_LEGAL)
    memo_words = words(memo, drop=_LEGAL)
    initials = _initials(payee_words) if len(payee_words) >= 2 else ""

    earned = 0.0
    possible = 0.0
    for word in bank_words:
        if word.isdigit():
            continue  # account and reference numbers are compared elsewhere
        weight = 0.25 if len(word) == 1 else 1.0
        possible += weight
        if _word_matches(word, payee_words, initials):
            earned += weight
        elif _word_matches(word, memo_words, ""):
            earned += weight * 0.5
    return round(earned / possible, 3) if possible else 0.0


def same_payee(text: str | None, name: str | None, at: float = 0.5) -> bool:
    """True when ``text`` (a payee, a description) names the vendor ``name``: the same company, or
    a payee score of at least ``at``. The score is one-sided, so the order of the two matters."""
    return same_vendor(text, name) or payee_score(text, name) >= at


def _singular(word: str) -> str:
    """'services' -> 'service', 'labs' -> 'lab': one paper may print a name in the plural, another in the singular."""
    return word[:-1] if len(word) >= 4 and word.endswith("s") and not word.endswith("ss") else word


def same_vendor(a: str | None, b: str | None) -> bool:
    """True when two vendor names are the same company, ignoring form words, punctuation and a plural."""
    key_a, key_b = vendor_key(a), vendor_key(b)
    if not key_a or not key_b:
        return False
    if key_a == key_b:
        return True
    words_a, words_b = [_singular(w) for w in key_a.split("-")], [_singular(w) for w in key_b.split("-")]
    if words_a == words_b:
        return True
    # One name may be a shortened form of the other ("Atlas Animal Health" / "... Distribution").
    shorter, longer = sorted((words_a, words_b), key=len)
    if len(shorter) >= 2 and longer[: len(shorter)] == shorter:
        return True
    # Text recognition can lose the space between two words ("MedWasteSolutions Canada"). The
    # same letters broken into words differently are the same name, and so is a shortened form
    # that runs at least two of the fuller name's words together.
    for one, other in ((words_a, words_b), (words_b, words_a)):
        letters = "".join(one)
        if any("".join(other[:count]) == letters for count in range(2, len(other) + 1)):
            return True
    return False            # the same letters in words of any split are caught above, or by key_a == key_b
