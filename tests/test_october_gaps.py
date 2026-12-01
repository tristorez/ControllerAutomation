"""The small pieces added for the gaps the harder October found, each checked on its own.

The October rehearsal shows them working together on a whole month; these say exactly what
each one accepts and refuses, so a later change cannot loosen them unnoticed.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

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
