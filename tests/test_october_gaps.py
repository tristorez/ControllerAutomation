"""The small pieces added for the gaps the harder October found, each checked on its own.

The October rehearsal shows them working together on a whole month; these say exactly what
each one accepts and refuses, so a later change cannot loosen them unnoticed.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from monthend.dates import parse_date
from monthend.money import is_printed_amount, parse_money
from monthend.readers.words import Page, Word, join_spaced_thousands, split_glued_amounts
from monthend.rules.invoices import _announces_bank_change, _months_covered

D = Decimal


def test_french_amounts_are_read_and_mixed_forms_are_refused():
    assert parse_money("420,00") == D("420.00") and is_printed_amount("420,00")
    assert parse_money("1 234,56") == parse_money("1 234,56") == parse_money("1 234,56") == D("1234.56")
    assert parse_money("482,90 $") == D("482.90")
    # An English thousands group has three digits, so these are misreads, not amounts: refuse, don't guess.
    assert parse_money("1,234,56") is None and parse_money("12,5") is None
    # English is as before.
    assert parse_money("$61,842.17") == D("61842.17") and parse_money("(1,234.56)") == D("-1234.56")
    assert parse_money("1,234") == D("1234.00") and not is_printed_amount("2026")


def test_french_dates():
    assert parse_date("20 octobre 2026") == dt.date(2026, 10, 20)
    assert parse_date("Échéance : 19 novembre 2026") == dt.date(2026, 11, 19)
    assert parse_date("Oct 13, 2026") == dt.date(2026, 10, 13)


def _word(text, x0, x1, top=100.0):
    return Word(text=text, x0=x0, x1=x1, top=top, bottom=top + 10)


def test_an_amount_split_at_its_thousands_space_is_joined_again():
    joined = join_spaced_thousands([_word("Total", 10, 40), _word("1", 300, 305), _word("234,56", 308, 340)])
    assert [w.text for w in joined] == ["Total", "1 234,56"] and parse_money(joined[1].text) == D("1234.56")
    # A quantity in its own column is not part of the amount beside it.
    apart = join_spaced_thousands([_word("1", 200, 205), _word("234,56", 300, 330)])
    assert [w.text for w in apart] == ["1", "234,56"]
    # A French amount glued to its label is split out like an English one.
    assert [w.text for w in split_glued_amounts([_word("Total:420,00", 10, 80)])] == ["Total:", "420,00"]


def test_a_period_on_an_invoice_line_is_counted_in_months():
    assert _months_covered("Annual subscription, Nov 1, 2026 to Oct 31, 2027") == 12
    assert _months_covered("Base rent, Unit 3, October 2026") == 1
    assert _months_covered("Support, January 1, 2027 to March 31, 2027") == 3


def test_a_change_of_banking_details_is_announced_not_denied():
    assert _announces_bank_change("Following a change of banking partner, please update your records.")
    assert not _announces_bank_change("Payments are made to our account at Kestrel. We have not changed our banking details.")


def test_a_scan_of_two_invoices_is_split_and_a_long_invoice_is_not():
    from monthend.readers.invoice_text import split_invoices

    def page(number, *lines):
        return Page(number=number, width=600, height=800,
                    words=[_word(text, 50, 50 + 8 * len(text), top=100 + 20 * i) for i, text in enumerate(lines)])

    two = [page(1, "Invoice # QS-09022", "Courier 45.75", "Total 51.70"), page(2, "Invoice # QS-09031", "Courier 76.25", "Total 86.16")]
    assert [len(group) for group in split_invoices(two)] == [1, 1]
    long_one = [page(1, "Invoice number: AAH-05015", "Gloves 179.00", "Continued on page 2"),
                page(2, "INVOICE AAH-05015 (continued)", "Gauze 45.00", "Total due 2,706.52")]
    assert [len(group) for group in split_invoices(long_one)] == [2]


def _contract_page(*lines):
    words = []
    for row, line in enumerate(lines):
        x = 50.0
        for text in line.split():
            words.append(_word(text, x, x + 6 * len(text), top=100 + 18 * row))
            x += 6 * len(text) + 5
    return Page(number=1, width=600, height=800, words=words)


_AMENDMENT = ("MedWaste Solutions Canada", "AMENDMENT No. 1 TO WASTE SERVICES AGREEMENT",
              "Between MedWaste Solutions Canada (the Contractor) and Harbourline Veterinary Group Inc. (the Client),",
              "amending their agreement dated June 1, 2024.",
              "1. Section 2 (Price) is amended by replacing $385.00 with $410.00 per month plus HST.",
              "2. This amendment takes effect on August 1, 2026.",
              "For the Contractor:", "/s/ R. Delgado, Account Manager Date: October 16, 2026")


def test_an_amendment_under_a_letterhead_is_read_and_held_back_until_both_sides_sign():
    from monthend.readers.contract_text import read_contract_text

    one_side = read_contract_text([_contract_page(*_AMENDMENT, "For the Client:", "______________ Date: ______")], "a.pdf")
    term = one_side.terms[0]
    assert (term.amount, term.effective) == (D("410.00"), dt.date(2026, 8, 1)) and term.label == "Amendment No. 1"
    assert term.signed_on is None and "client" in term.note and "blank" in term.note

    both = read_contract_text([_contract_page(*_AMENDMENT, "For the Client:",
                                              "/s/ D. Whitfield, Controller Date: October 20, 2026")], "b.pdf")
    assert both.terms[0].signed_on == dt.date(2026, 10, 20) and not both.terms[0].note


_HEAD = ("AMENDMENT No. 1 TO WASTE SERVICES AGREEMENT\n"
         "Between MedWaste Solutions Canada (the Contractor) and Harbourline Veterinary Group Inc. (the Client),\n"
         "1. Section 2 (Price) is amended by replacing $385.00 with $410.00 per month plus HST.\n"
         "2. This amendment takes effect on August 1, 2026.\n")
_VENDOR = "For the Contractor:\n/s/ R. Delgado, Account Manager Date: October 16, 2026\n"
_CLIENT_BLANK = "Signed by the contractor only; the client's signature line is blank."


@pytest.mark.parametrize("foot", [
    "For the Client:\n______________ Date: ______\n",
    # A date typed beside a blank line is not a signature.
    "For the Client:\n______________ Date: October 16, 2026\n",
    # A name printed under a blank line is not a signature either.
    "For the Client:\n______________\nDana Whitfield, Controller\nDate: ______\n",
    "For the Client:\n______________ Date: ______\nMedWaste Solutions Canada, 40 Dockside Rd, Page 1 of 1\n",
    # A covering letter's date further down is not the client's.
    "For the Client:\n______________ Date: ______\n\nMedWaste Solutions Canada\nDate: October 16, 2026\n"
    "Dear Dana, please countersign and return.\n",
    # Nor is 'dated' in a sentence.
    "For the Client:\n______________ Date: ______\nPlease return by the date below. Dated October 16, 2026.\n",
    # '/s/' with only a rule after it is a place to sign, not a signature.
    "For the Client:\n/s/ ______________ Date: October 16, 2026\n",
    # Nor is '/s/' followed by a label and a rule.
    "For the Client:\n/s/ Name: ____________ Date: October 16, 2026\n",
    "For the Client:\n/s/ Signature ____________ Date: October 16, 2026\n",
], ids=["blank", "date-typed-beside-blank", "name-under-blank", "footer", "covering-letter", "dated-in-text",
        "s-placeholder", "s-label-colon", "s-label-rule"])
def test_an_amendment_the_client_has_not_signed_is_never_taken_as_signed(foot):
    from monthend.readers.contract_text import _signature_blocks

    assert _signature_blocks(_HEAD + _VENDOR + foot) == (None, _CLIENT_BLANK)


def test_an_amendment_is_signed_only_when_every_party_has_signed_and_dated_it():
    from monthend.readers.contract_text import _signature_blocks

    both = _VENDOR + "For the Client:\n/s/ D. Whitfield, Controller Date: October 20, 2026\n"
    assert _signature_blocks(_HEAD + both) == (dt.date(2026, 10, 20), "")
    # The date may sit a line or two under the signature, as long as it is the block's own.
    below = _VENDOR + "For the Client:\n/s/ D. Whitfield\nController\nDate: October 20, 2026\n"
    assert _signature_blocks(_HEAD + below) == (dt.date(2026, 10, 20), "")
    undated = _VENDOR + "For the Client:\n/s/ D. Whitfield, Controller\n"
    assert _signature_blocks(_HEAD + undated) == (None, "Every party has signed, but not every signature is dated.")
    neither = "For the Contractor:\n______________ Date: ______\nFor the Client:\n______________ Date: ______\n"
    assert _signature_blocks(_HEAD + neither)[0] is None
    assert _signature_blocks(_HEAD + neither)[1].startswith("Neither party has signed")


def test_signatures_side_by_side_are_read_in_order():
    from monthend.readers.contract_text import _signature_blocks

    both = "For the Contractor: For the Client:\n/s/ R. Delgado /s/ D. Whitfield\nDate: October 16, 2026 Date: October 20, 2026\n"
    assert _signature_blocks(_HEAD + both) == (dt.date(2026, 10, 20), "")
    vendor_only = "For the Contractor: For the Client:\n/s/ R. Delgado ______________\nDate: October 16, 2026 Date: ______\n"
    assert _signature_blocks(_HEAD + vendor_only) == (None, _CLIENT_BLANK)
    stamps = ("For the Contractor:\nDocuSigned by: R. Delgado\nDate: 10/16/2026\n"
              "For the Client:\nDocuSigned by: D. Whitfield\nDate: 10/20/2026\n")
    assert _signature_blocks(_HEAD + stamps) == (dt.date(2026, 10, 20), "")
