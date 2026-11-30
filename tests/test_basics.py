"""Small building blocks: money, dates and name matching."""

import datetime as dt
from decimal import Decimal

from monthend.dates import parse_date, parse_period
from monthend.money import fmt, is_printed_amount, money, parse_money, percent_of
from monthend.names import payee_score, same_vendor, vendor_key


def test_tax_rounds_half_up_like_an_invoice():
    # 2,110.50 x 13% = 274.365. Half-even rounding would give 274.36 and miss the payment by a cent.
    assert percent_of(Decimal("2110.50"), 13) == Decimal("274.37")
    assert Decimal("2110.50") + percent_of(Decimal("2110.50"), 13) == Decimal("2384.87")


def test_money_from_spreadsheet_floats_is_exact():
    assert money(1408.04) == Decimal("1408.04")
    assert money(6200) == Decimal("6200.00")
    assert money(None) == Decimal("0.00")


def test_parse_money_understands_how_negatives_are_written():
    assert parse_money("$1,234.56") == Decimal("1234.56")
    assert parse_money("(1,234.56)") == Decimal("-1234.56")
    assert parse_money("1,234.56-") == Decimal("-1234.56")
    assert parse_money("1,234.56 CR") == Decimal("-1234.56")
    assert parse_money("100-4471-882") is None


def test_only_real_amounts_look_like_amounts():
    assert is_printed_amount("61,842.17") and is_printed_amount("$21,950.00")
    assert not is_printed_amount("100-4471-882") and not is_printed_amount("13%") and not is_printed_amount("2026")


def test_fmt_uses_brackets_for_negatives():
    assert fmt(Decimal("-170")) == "(170.00)" and fmt(Decimal("1620")) == "1,620.00"


def test_dates_and_periods():
    assert parse_date("September 1, 2026") == dt.date(2026, 9, 1)
    assert parse_date("Sep 01", default_year=2026) == dt.date(2026, 9, 1)
    assert parse_date("2026-09-14") == dt.date(2026, 9, 14)
    # 03/10/2026 is March 10 or October 3: the reading nearer the month in hand wins.
    assert parse_date("03/10/2026", near=dt.date(2026, 10, 31)) == dt.date(2026, 10, 3)
    assert parse_period("activity for September 1 to September 30, 2026.") == (dt.date(2026, 9, 1), dt.date(2026, 9, 30))


def test_bank_descriptions_name_their_payee():
    assert payee_score("EFT PAYMENT NORTHLINE PHARMA WHOLESA", "Northline Pharma Wholesale") == 1.0
    assert payee_score("EFT PAYMENT CLEARWATER DIAGNOSTICS L", "Clearwater Diagnostics Lab") == 1.0
    assert payee_score("MERCHANT SETTLEMENT KMS", "Kestrel Merchant Services", "Card settlement") >= 0.6
    assert payee_score("EFT REFUND MARCHETTI J", "J. Marchetti (client)") == 1.0
    assert payee_score("TRANSFER TO 100-4471-801 HARBOURLINE GRP", "Harbourline Veterinary Group, head office") == 1.0
    # Two vendors that share one word are not the same payee.
    assert payee_score("EFT PAYMENT LAKESHORE HYDRO", "Lakeshore Property Holdings") < 0.6
    assert payee_score("EFT PAYMENT ATLAS ANIMAL HEALTH DIST", "Northline Pharma Wholesale") == 0.0


def test_vendor_names_compare_without_company_words():
    assert vendor_key("PawPrint Practice Software Ltd.") == "pawprint-practice-software"
    assert same_vendor("Desk & Supply Co.", "DESK AND SUPPLY")
    assert same_vendor("Desk & Supply Co.", "Desk & Supply")
    assert same_vendor("Atlas Animal Health", "Atlas Animal Health Distribution")
    assert not same_vendor("Paws & Print Marketing", "PawPrint Practice Software Ltd.")
