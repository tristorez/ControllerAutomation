"""Group 4: an amendment signed in ink, read from a scan or a photo with the AI reader off.

Text recognition cannot see handwriting, so on a scan a signed line looks blank. There, the amendment's own
"Signed by both parties on <date>" decides, and the reading says so. On a typed PDF, or a Word or Excel file, a
blank line still means unsigned, and a deadline ("return it signed on or before ...") never counts.

Pages are marked as text recognition marks them (its words carry line numbers), so most checks run on 93fe8d4 and B3
as they are; the ones that also pass ``reader=`` to ``read_contract_text`` use an argument those builds do not have.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal as D

from monthend.readers.words import Page, Word

_AMENDMENT = ("MedWaste Solutions Canada", "AMENDMENT No. 1 TO WASTE SERVICES AGREEMENT",
              "Between MedWaste Solutions Canada (the Contractor) and Harbourline Veterinary Group Inc. (the Client),",
              "amending their agreement dated June 1, 2024.",
              "1. Section 2 (Price) is amended by replacing $385.00 with $410.00 per month plus HST.",
              "2. This amendment takes effect on August 1, 2026.")
_SENTENCE = "Signed by both parties on October 16, 2026."
_DEADLINE = "3. Please return this amendment signed on or before October 31, 2026."
# How the blocks read on a scan of a paper signed in ink: the lines and dates are handwriting, so nothing is read.
_INK = ("For the Contractor:", "______________ Date: ______", "For the Client:", "______________ Date: ______")
_TAKEN = ("The signature lines can't be read on a scan; the amendment says it was signed by both parties on "
          "Oct 16, 2026, which is taken as its signing date.")


def _page(*lines: str, number: int = 1, ocr: bool = False) -> Page:
    """A page of lines. ``ocr``: its words come from text recognition, which numbers its lines (a text layer does not)."""
    words = []
    for row, line in enumerate(lines):
        x = 50.0
        for text in line.split():
            words.append(Word(text=text, x0=x, x1=x + 6 * len(text), top=100 + 18 * row, bottom=110 + 18 * row,
                              conf=93.0 if ocr else 100.0, line=row if ocr else -1))
            x += 6 * len(text) + 5
    return Page(number=number, width=600, height=800, words=words)


def _term(*lines: str, reader: str = "", ocr: bool):
    from monthend.readers.contract_text import read_contract_text

    extra = {"reader": reader} if reader else {}
    contract = read_contract_text([_page(*_AMENDMENT, *lines, ocr=ocr)], "amendment.pdf", **extra)
    [term] = contract.terms
    assert (term.amount, term.effective) == (D("410.00"), dt.date(2026, 8, 1))
    return term


def test_a_scanned_amendment_signed_in_ink_is_signed_on_the_date_it_states():
    """Repro (B3, AI off): a scan of MedWaste's amendment, signed in ink, with 'Signed by both parties on October 16,
    2026.' above its blocks. B3 held it for good with 'Neither party has signed: ... blank', which was untrue."""
    term = _term(_SENTENCE, *_INK, ocr=True)
    assert (term.signed_on, term.note) == (dt.date(2026, 10, 16), _TAKEN)
    # However the file was recognised: either engine, or the scanner's own text behind the scan (no line numbers).
    for reader in ("ocr:rapidocr", "ocr:tesseract", "ocr:scanner"):
        term = _term(_SENTENCE, *_INK, reader=reader, ocr=reader != "ocr:scanner")
        assert (term.signed_on, term.note) == (dt.date(2026, 10, 16), _TAKEN), reader


def test_a_scanned_amendment_page_in_a_typed_contract_is_judged_as_a_scan():
    """A typed agreement with the signed amendment scanned onto its end ("text+ocr"): only the scanned page is a scan."""
    from monthend.readers.contract_text import read_contract_text

    agreement = _page("MEDWASTE WASTE SERVICES AGREEMENT",
                      "Between MedWaste Solutions Canada (the Contractor) and Harbourline Veterinary Group Inc. (the Client).",
                      "Effective date: June 1, 2024.", "The Client pays $385.00 per month plus HST.",
                      "The price may be changed only by a written amendment signed by both parties.")
    scanned = _page(*_AMENDMENT[1:], _SENTENCE, *_INK, number=2, ocr=True)
    contract = read_contract_text([agreement, scanned], "contract.pdf", reader="text+ocr:rapidocr")
    assert [(term.amount, term.signed_on, term.note) for term in contract.terms] == [
        (D("385.00"), None, ""), (D("410.00"), dt.date(2026, 10, 16), _TAKEN)]
    # The same amendment typed into the file is a draft until its lines are signed.
    typed = _page(*_AMENDMENT[1:], _SENTENCE, *_INK, number=2)
    held = read_contract_text([agreement, typed], "contract.pdf", reader="text+ocr:rapidocr").terms[1]
    assert held.signed_on is None and held.note.startswith("Neither party has signed")


def test_a_typed_amendment_with_blank_signature_lines_is_still_held():
    """A typed PDF (or a Word or Excel file) with the same words is a draft: its blank lines mean unsigned.
    93fe8d4 took the sentence's date and applied the price."""
    for reader in ("", "text"):
        term = _term(_SENTENCE, *_INK, reader=reader, ocr=False)
        assert term.signed_on is None and term.note.startswith("Neither party has signed"), reader


def test_a_scanned_amendment_with_only_a_signing_deadline_is_held():
    """A deadline is never a signing, on a scan or not. 93fe8d4 took October 31 as the signing date."""
    term = _term(_DEADLINE, *_INK, ocr=True)
    assert term.signed_on is None and term.note.startswith("Neither party has signed")
    term = _term(_DEADLINE, "Contractor signature ______________", "Client signature ______________", ocr=True)
    assert term.signed_on is None
    assert _term(_DEADLINE, *_INK, reader="ocr:rapidocr", ocr=True).signed_on is None


def test_the_month_applies_a_scanned_ink_signed_amendment_with_the_ai_reader_off(tmp_path):
    """Through the reading step the month runs, AI off: the price change is in force from August 1, and the contract's
    reading note says why."""
    from monthend.cache import ReadingCache
    from monthend.engine import _hold_unsigned_amendments
    from monthend.intake import Inventory, Item
    from monthend.readers.ladder import read_documents
    from monthend.settings import get_settings

    page = _page(*_AMENDMENT, _SENTENCE, *_INK, "The price may be changed only by a written amendment signed by both parties.",
                 ocr=True)
    item = Item(path=tmp_path / "MedWaste_Amendment_No1.jpg", name="contracts/MedWaste_Amendment_No1.jpg", sha="",
                kind="contract", read_by="ocr:rapidocr", pages=[page])
    settings = dataclasses.replace(get_settings(workspace=tmp_path, use_ai=False), ai_enabled=False)
    readings = read_documents(Inventory(source=tmp_path, items=[item]), settings, ReadingCache(tmp_path / "cache"))
    [contract] = readings.contracts
    assert contract.reading_note == "Read by the pattern reader only; the AI reader is switched off in settings. " + _TAKEN
    _hold_unsigned_amendments(contract)
    assert [(term.amount, term.signed_on) for term in contract.terms] == [(D("410.00"), dt.date(2026, 10, 16))]
    assert contract.unsigned == []


def test_with_the_ai_reader_on_a_scanned_draft_the_ai_does_not_list_as_signed_is_a_disagreement(tmp_path, monkeypatch):
    """A scanned DRAFT: 'Signed by both parties on October 16, 2026.' typed above lines that really are blank. The text
    reader takes the sentence (it cannot tell ink from blank on a scan); the AI reader, which sees the page, lists only
    the original price. settle_contract finds the two readings disagree: the contract keeps the AI's terms (385.00, no
    price change), and Dana gets the disagreement as an exception to check the contract by eye."""
    from monthend.cache import ReadingCache
    from monthend.engine import _hold_unsigned_amendments
    from monthend.intake import Inventory, Item
    from monthend.readers.ai import AIReader, contract_from_ai
    from monthend.readers.ladder import read_documents
    from monthend.reconcile.contracts import check_contracts
    from monthend.settings import get_settings

    def read_contract(self, path, name, page_texts, sha="", turns=None):      # the AI's reading: no signed amendment
        return contract_from_ai({"vendor_name": "MedWaste Solutions Canada", "base_monthly_amount": "385.00",
                                 "base_effective_date": "2024-06-01", "amendments": [],
                                 "requires_written_amendment": True}, name, sha)

    monkeypatch.setattr(AIReader, "read_contract", read_contract)
    agreement = _page("MEDWASTE WASTE SERVICES AGREEMENT",
                      "Between MedWaste Solutions Canada (the Contractor) and Harbourline Veterinary Group Inc. (the Client).",
                      "Effective date: June 1, 2024.", "The Client pays $385.00 per month plus HST.",
                      "The price may be changed only by a written amendment signed by both parties.", ocr=True)
    draft = _page(*_AMENDMENT[1:], _SENTENCE, *_INK, number=2, ocr=True)
    item = Item(path=tmp_path / "MedWaste.pdf", name="contracts/MedWaste.pdf", sha="d" * 64, kind="contract",
                read_by="ocr:rapidocr", pages=[agreement, draft])
    settings = dataclasses.replace(get_settings(workspace=tmp_path, use_ai=False), use_ai=True)
    readings = read_documents(Inventory(source=tmp_path, items=[item]), settings, ReadingCache(tmp_path / "cache"))
    [contract] = readings.contracts
    assert contract.reading_note == "Two readings were taken and they differ; check this contract by eye."
    assert any("disagree on its price terms" in problem and "410.00 from 2026-08-01" in problem
               for problem in contract.problems)
    _hold_unsigned_amendments(contract)
    assert [term.amount for term in contract.terms] == [D("385.00")]       # no price change on the sentence alone
    _, findings, _ = check_contracts([contract], [], None, dt.date(2026, 10, 1), dt.date(2026, 10, 31))
    assert [finding.rule for finding in findings if "disagree" in finding.title] == ["contract_reading"]


# --------------------------------------------------------------------------- invoice numbers printed in groups


def test_a_customer_number_a_single_space_after_the_invoice_number_is_not_joined_to_it():
    """'Invoice No. 10234 4471': 4471 is the customer number, set one space after. Only a year opens a number printed
    in groups (2026 0042), so this reads 10234. B3 read '10234 4471'."""
    from monthend.readers.invoice_text import read_invoice

    def number(line):
        page = _page("Northshore Medical Supply Ltd.", "INVOICE", line, "Invoice Date: 2026-09-14",
                     "Bill To: Lakeshore Veterinary Clinic")
        return read_invoice([page], "invoice.pdf", "text").number

    assert number("Invoice No. 10234 4471") == "10234"
    assert number("Invoice No. 2026 0042") == "2026 0042"
    assert number("Invoice No. 2026 0042 7") == "2026 0042"       # a single digit after it is not a group of the number
