"""Invoices in another currency, and the Default currency setting, from a controller's side.

The clinic keeps its books in one currency (Canadian dollars unless the Default currency is
changed on the Set up page). An invoice billed in another currency is read as printed and
flagged, and what it cost is what the ledger paid. The tool must not call a Canadian bill
foreign because a footer mentions US dollars, nor miss a US bill because it prints "$".
"""

from __future__ import annotations

import dataclasses
import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from office_samples import Sample, word_invoice

from monthend import currency, service
from monthend.engine import run_month
from monthend.money import is_printed_amount, parse_money
from monthend.readers import office
from monthend.readers.ai import invoice_from_ai
from monthend.readers.invoice_text import read_invoice
from monthend.settings import get_settings, settings_file

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER = REPO / "September_2026_Lakeshore"


# --------------------------------------------------------------------------- which currency a bill is in


@pytest.mark.parametrize("rows, home, code, doubt", [
    (["Acme", "Total due USD 1,234.56"], "CAD", "USD", False),
    (["Amount (EUR)", "Widget 1.234,56 €", "Total 1.234,56 €"], "CAD", "EUR", False),
    (["All amounts in US dollars", "Total 100.00"], "CAD", "USD", False),
    (["Currency: GBP", "Total 100.00"], "CAD", "GBP", False),
    (["Subtotal US$90.00", "Total US$100.00 (CAD 137.00)"], "CAD", "USD", True),
    (["Balance due (CAD) $1,039.60"], "CAD", "CAD", False),
    (["Lakeshore Hydro", "Total $282.25"], "CAD", "CAD", False),
    # Named somewhere else on the page, not with the amounts: the default currency, with a note to check.
    (["Acme Supply", "We also accept payment in USD", "Total $1,234.56"], "CAD", "CAD", True),
    # A vendor in the United States, its amounts in "$" only.
    (["Acme Inc", "12 Main St, Austin, TX 78701", "Bill to", "Lakeshore Clinic, Toronto, ON M6K 3C1", "Total $1,234.56"],
     "CAD", "CAD", True),
    # Two Canadian addresses (the vendor's and the clinic's): nothing to check.
    (["Acme Ltd", "Mississauga, ON L5T 1A1", "Bill to", "Lakeshore Clinic, Toronto, ON M6K 3C1", "Total $1,234.56"],
     "CAD", "CAD", False),
    # Letters that are not a currency: a design service, a programming language.
    (["Drafting Co", "CAD drafting of the new surgery 1,200.00", "Total 1,356.00"], "CAD", "CAD", False),
    (["Web Co", "PHP development 800.00", "Total 904.00"], "CAD", "CAD", False),
    # A clinic that keeps its books in euros: "$" is not its own currency.
    (["Total $100.00"], "EUR", "USD", True),
    (["Total $100.00"], "USD", "USD", False),
])
def test_the_currency_an_invoice_is_billed_in(rows, home, code, doubt):
    found, note = currency.from_text(rows, home)
    assert found == code
    assert bool(note) is doubt, note


@pytest.mark.parametrize("answer, home, code", [
    ("USD", "CAD", "USD"), ("US$", "CAD", "USD"), ("$", "CAD", "CAD"), ("$", "USD", "USD"), ("€", "CAD", "EUR"),
    ("Canadian dollars", "CAD", "CAD"), (None, "CAD", "CAD"), ("", "EUR", "EUR"), ("CA$", "USD", "CAD"),
    ("A$", "CAD", "AUD"), ("chf", "CAD", "CHF"), ("$", "EUR", "USD"),
])
def test_the_ai_readers_answer_is_a_currency_code(answer, home, code):
    assert currency.from_answer(answer, home) == code


def test_an_ai_reading_of_a_us_bill_is_in_us_dollars():
    doc = invoice_from_ai({"document_type": "invoice", "vendor_name": "Acme Inc", "invoice_number": "A-1", "currency": "US$",
                           "line_items": [{"description": "Widgets", "quantity": "1", "unit_price": "100.00",
                                           "amount": "100.00"}], "subtotal": "100.00", "taxes": [], "total": "100.00"},
                          "a.pdf")
    assert doc.currency == "USD"


# --------------------------------------------------------------------------- amounts as other countries print them


@pytest.mark.parametrize("printed, amount", [
    ("€1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("1.234,56 €", "1234.56"), ("1.234,56€", "1234.56"),
    ("£45.00", "45.00"), ("US$1,234.56", "1234.56"), ("-€45.00", "-45.00"), ("€(45.00)", "-45.00"),
    ("1'234.56", "1234.56"), ("CHF 1'234.50", "1234.50"), ("1.234.567,89", "1234567.89"), ("C$99.00", "99.00"),
])
def test_amounts_printed_the_european_way_or_with_a_sign_against_them(printed, amount):
    assert is_printed_amount(printed) and parse_money(printed) == Decimal(amount)


@pytest.mark.parametrize("not_money", ["12.09.2026", "1,234,56", "100-4471-882", "13%", "€", "1.234"])
def test_what_is_not_an_amount_stays_not_an_amount(not_money):
    assert not is_printed_amount(not_money)


def test_a_euro_invoice_typed_in_word_is_read_in_euros(tmp_path):
    sample = Sample(vendor="Vetlab GmbH", address=["Hauptstrasse 5", "10115 Berlin, Germany"], sign="€", european=True,
                    code="EUR", taxes=[("VAT 0% (reverse charge)", "0.00")], total="1611.75")
    doc = read_invoice(office.read(word_invoice(tmp_path / "vetlab.docx", sample)).pages, "vetlab.docx", "text")
    assert doc.currency == "EUR" and doc.currency_note == ""
    assert doc.total == Decimal("1611.75") and [line.amount for line in doc.lines][-1] == Decimal("218.75")
    assert doc.recoverable_tax == Decimal("0.00")


# --------------------------------------------------------------------------- the setting


def test_the_default_currency_is_cad_unless_set(monkeypatch):
    monkeypatch.setenv("MONTHEND_CURRENCY", "")      # and back as it was after the test: saving sets it
    monkeypatch.delenv("MONTHEND_CURRENCY")
    assert get_settings().currency == "CAD"
    monkeypatch.setenv("MONTHEND_CURRENCY", " usd ")
    assert get_settings().currency == "USD"
    monkeypatch.setenv("MONTHEND_CURRENCY", "dollars")
    assert get_settings().currency == "CAD"
    assert get_settings(currency="eur").currency == "EUR"


def test_the_default_currency_is_kept_on_this_computer(tmp_path, monkeypatch):
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path / "settings"))
    monkeypatch.setenv("MONTHEND_CURRENCY", "")      # and back as it was after the test: saving sets it
    service.save_currency("usd")
    assert "MONTHEND_CURRENCY=USD" in settings_file().read_text(encoding="utf-8").splitlines()
    assert get_settings().currency == "USD"
    shown = next(check for check in service.environment(get_settings()) if check.label == "Default currency")
    assert shown.value.startswith("USD (US dollars)")
    with pytest.raises(ValueError):
        service.save_currency("US dollars")


def _set_up(ui: str) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("monthend_ui", ui)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.setup_page()


def test_the_default_currency_is_chosen_on_the_set_up_page(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path / "settings"))
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "memory"))
    monkeypatch.setenv("MONTHEND_CURRENCY", "")      # and back as it was after the test: saving sets it
    ui = REPO / "app" / "ui.py"
    at = AppTest.from_function(_set_up, kwargs={"ui": str(ui)}, default_timeout=60).run()
    assert at.selectbox(key="currency-box").value == "CAD"
    at.selectbox(key="currency-box").set_value("USD").run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert get_settings().currency == "USD"
    again = AppTest.from_function(_set_up, kwargs={"ui": str(ui)}, default_timeout=60).run()
    assert again.selectbox(key="currency-box").value == "USD"


# --------------------------------------------------------------------------- a month with a bill in US dollars


DESK = dict(vendor="Desk & Supply Co.", number="DS-08736", total="367.76", tax="42.31", subtotal="325.45")


def _month_with(tmp_path: Path, workspace: Path, sample: Sample, home: str = "CAD"):
    """September with Desk & Supply's DS-08736 sent as a Word file in place of its PDF."""
    folder = tmp_path / "September"
    shutil.copytree(SEPTEMBER, folder)
    (folder / "invoices" / "DeskSupply_DS-08736.pdf").unlink()
    word_invoice(folder / "invoices" / "DeskSupply_DS-08736.docx", sample)
    own = tmp_path / "memory"
    shutil.copytree(workspace / "readings", own / "readings")
    settings = dataclasses.replace(get_settings(workspace=own, use_ai=False, currency=home), model="claude-opus-5-5")
    return run_month(folder, settings)


def _desk(**changes) -> Sample:
    base = dict(vendor=DESK["vendor"], number=DESK["number"], lines=[("Office supplies", 1, DESK["subtotal"], DESK["subtotal"])],
                subtotal=DESK["subtotal"], taxes=[("HST 13%", DESK["tax"])], total=DESK["total"], tax_number="71302 5710 RT0001")
    base.update(changes)
    return Sample(**base)


def test_september_has_no_currency_flags(september):
    assert not [f for f in september.findings if f.rule in {"foreign_currency", "currency_unclear"}]


def test_a_us_dollar_bill_booked_at_its_own_figure_is_flagged_as_unconverted(september, workspace, tmp_path):
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    result = _month_with(tmp_path, workspace, _desk(sign="US$", code="USD"))
    flag = next(f for f in result.findings if f.rule == "foreign_currency")
    assert "DS-08736" in flag.title and "looks unconverted" in flag.title and flag.severity == "action"
    assert "367.76 US dollars is not 367.76 Canadian dollars" in flag.detail


def test_a_us_dollar_bill_converted_in_the_ledger_counts_at_what_the_ledger_paid(september, workspace, tmp_path):
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    usd = _desk(sign="US$", code="USD", lines=[("Office supplies", 1, "237.55", "237.55")], subtotal="237.55",
                taxes=[("HST 13%", "30.88")], total="268.43")
    result = _month_with(tmp_path, workspace, usd)
    flag = next(f for f in result.findings if f.rule == "foreign_currency")
    assert flag.severity == "info" and "the log uses the CAD 367.76" in flag.title
    record = next(r for r in result.payables.records if r.number == "DS-08736")
    assert record.total == Decimal("367.76") and record.amounts_from == "ledger"


def test_a_bill_from_a_us_address_in_plain_dollars_is_read_as_cad_with_a_note(september, workspace, tmp_path):
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    result = _month_with(tmp_path, workspace, _desk(address=["4100 Commerce Way", "Buffalo, NY 14203"]))
    assert not [f for f in result.findings if f.rule == "foreign_currency"]
    note = next(f for f in result.findings if f.rule == "currency_unclear")
    assert "DS-08736" in note.title and "United States" in note.detail and note.severity == "info"


def test_in_a_clinic_that_keeps_its_books_in_us_dollars_a_plain_dollar_bill_is_its_own(september, workspace, tmp_path):
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    result = _month_with(tmp_path, workspace, _desk(), home="USD")
    assert not [f for f in result.findings if f.rule == "foreign_currency" and "DS-08736" in f.title]
    assert result.profile.currency == "USD"
