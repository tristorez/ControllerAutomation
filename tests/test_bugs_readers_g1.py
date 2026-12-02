"""Group 1 reader bugs: the user's own rules. Each test failed on 93fe8d4."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

from monthend.readers.words import Page, Word


def _page(*lines: str) -> Page:
    words = []
    for row, line in enumerate(lines):
        x = 50.0
        for text in line.split():
            words.append(Word(text=text, x0=x, x1=x + 6 * len(text), top=100 + 18 * row, bottom=110 + 18 * row))
            x += 6 * len(text) + 5
    return Page(number=1, width=600, height=800, words=words)


_AMENDMENT = ("MedWaste Solutions Canada", "AMENDMENT No. 1 TO WASTE SERVICES AGREEMENT",
              "Between MedWaste Solutions Canada (the Contractor) and Harbourline Veterinary Group Inc. (the Client),",
              "amending their agreement dated June 1, 2024.",
              "1. Section 2 (Price) is amended by replacing $385.00 with $410.00 per month plus HST.",
              "2. This amendment takes effect on August 1, 2026.")
_VENDOR_SIGNED = ("For the Contractor:", "/s/ R. Delgado, Account Manager Date: October 16, 2026")
_CLIENT_BLANK = ("For the Client:", "______________ Date: ______")


def _amendment(*lines: str):
    from monthend.readers.contract_text import read_contract_text

    return read_contract_text([_page(*_AMENDMENT, *lines)], "a.pdf").terms[0]


def test_a_signing_deadline_does_not_make_an_amendment_the_clinic_has_not_signed_count():
    """Repro: MedWaste's amendment No. 1 ($385 -> $410 a month), signed by the contractor, the
    client's line blank, with the sentence "Please return this amendment signed on or before
    October 31, 2026." On 93fe8d4 the deadline was read as the signing date (signed_on 2026-10-31,
    no note), so the $410 price was applied although the clinic had not signed."""
    term = _amendment("3. Please return this amendment signed on or before October 31, 2026.",
                      *_VENDOR_SIGNED, *_CLIENT_BLANK)
    assert (term.amount, term.effective) == (D("410.00"), dt.date(2026, 8, 1))
    assert term.signed_on is None and "client" in term.note and "blank" in term.note


def test_signed_by_both_parties_typed_above_a_blank_signature_line_does_not_count():
    """A template that says "Signed by both parties on October 16, 2026." with the client's line
    left blank: on 93fe8d4 the sentence won and the blank line was never looked at."""
    term = _amendment("Signed by both parties on October 16, 2026.", *_VENDOR_SIGNED, *_CLIENT_BLANK)
    assert term.signed_on is None and "client" in term.note and "blank" in term.note


def test_a_signing_deadline_alone_is_not_a_signing_date():
    """No 'For the ...:' blocks to judge by, only the deadline: no signing date can be read."""
    term = _amendment("3. Please return this amendment signed on or before October 31, 2026.",
                      "Contractor signature ______________", "Client signature ______________")
    assert term.signed_on is None


def test_the_engine_holds_back_an_amendment_with_a_signing_deadline():
    """Through the same step the month runs: the $410 change goes to the unsigned list, not the prices."""
    from monthend.engine import _hold_unsigned_amendments
    from monthend.readers.contract_text import read_contract_text

    original = ("MEDWASTE WASTE SERVICES AGREEMENT",
                "Between MedWaste Solutions Canada (the Contractor) and Harbourline Veterinary Group Inc. (the Client).",
                "Effective date: June 1, 2024.", "The Client pays $385.00 per month plus HST.",
                "The price may be changed only by a written amendment signed by both parties.")
    amendment = _page(*_AMENDMENT, "3. Please return this amendment signed on or before October 31, 2026.",
                      *_VENDOR_SIGNED, *_CLIENT_BLANK)
    amendment.number = 2
    contract = read_contract_text([_page(*original), amendment], "c.pdf")
    _hold_unsigned_amendments(contract)
    assert [term.amount for term in contract.terms] == [D("385.00")]
    assert [term.amount for term in contract.unsigned] == [D("410.00")]
