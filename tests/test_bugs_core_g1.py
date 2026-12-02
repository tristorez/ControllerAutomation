"""Group 1 fixes in the core: a price set by a paper one side signed, a clinic filed under another's memory, memory
or saved readings that stop the run, a backup folder taken for a month, a decision lost after a line cut short, and
the command line answering with Python's own text.

Each test failed on 93fe8d4.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import shutil
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest

from monthend import engine, service
from monthend.cache import ReadingCache, file_hash
from monthend.engine import clinic_memory, run_month
from monthend.intake import _OCR_VERSION, take_inventory
from monthend.readers import ocr
from monthend.settings import get_settings

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER = REPO / "September_2026_Lakeshore"


def _settings(tmp_path: Path, **switches):
    return dataclasses.replace(get_settings(workspace=tmp_path / "memory", use_ai=False, **switches),
                               model="claude-opus-5-5")


def _month(folder: Path, name: str = "October", number: int = 10, last: int = 31, amount: str = "10.00",
           clinic: str = "Harbourline Veterinary Group Inc., Lakeshore Clinic") -> Path:
    """A month's files at their smallest: a CSV ledger export with one rent invoice entered."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "GL_Export.csv").write_text("\n".join([
        f'"{clinic}"',
        f'"Activity for {name} 1 to {name} {last}, 2026"',
        f'"Opening balances at {name} 1: account 1000 Operating bank account 10,000.00."',
        "Date,Entry,Source,Account,Account name,Payee / payer,Memo,Debit,Credit",
        f"2026-{number:02d}-05,JE-1,AP,6100,Rent,Lakeshore Property Holdings,Rent,{amount},",
        f"2026-{number:02d}-05,JE-1,AP,2000,Accounts payable,Lakeshore Property Holdings,Rent,,{amount}",
    ]) + "\n", encoding="utf-8")
    return folder


# --------------------------------------------------------------------------- R3: a paper one side signed


def test_an_amendment_signed_by_one_side_never_sets_the_price():
    """From the reconcile review (R3). Repro: scratchpad/agent-bugs-reconcile/repro_one_side_signed.py.

    The reader found no "written amendment" clause in the contract, so the amendment the vendor alone had signed
    (no signing date) was applied: the 410.00 invoice read as in line with the contract, and no exception was raised.
    Only a paper signed by both parties changes a price, whatever the contract's own wording.
    """
    from monthend.models import Contract, ContractTerm
    from monthend.reconcile.contracts import check_contracts
    from monthend.reconcile.payables import InvoiceRecord

    contract = Contract(file="c.pdf", vendor="PawPrint Practice Software", needs_written_amendment=False, terms=[
        ContractTerm(amount=Decimal("385.00"), effective=dt.date(2025, 1, 1)),
        ContractTerm(amount=Decimal("410.00"), effective=dt.date(2026, 10, 1), label="Amendment No. 1", signed_on=None,
                     note="Signed by the vendor only; the client's signature line is blank."),
    ])
    engine._hold_unsigned_amendments(contract)
    assert [term.label for term in contract.terms] == ["Original agreement"]
    assert [term.label for term in contract.unsigned] == ["Amendment No. 1"]
    record = InvoiceRecord(key="pawprint-practice-software:PP-1", vendor="PawPrint Practice Software", number="PP-1",
                           date=dt.date(2026, 10, 1), subtotal=Decimal("410.00"), total=Decimal("463.30"),
                           spend=Decimal("410.00"))
    rows, findings, _ = check_contracts([contract], [record], None, dt.date(2026, 10, 1), dt.date(2026, 10, 31))
    assert rows[0].contract_amount == Decimal("385.00")
    assert [finding.rule for finding in findings] == ["above_contract"]


# --------------------------------------------------------------------------- 1: whose memory a month is filed under


def test_a_new_clinic_whose_statement_mentions_another_clinics_account_gets_its_own_memory(tmp_path, monkeypatch):
    import make_october

    monkeypatch.setitem(make_october.BANK_OPENING, "100-4471-882", Decimal("10000.00"))
    monkeypatch.setitem(make_october.BANK_OPENING, "200-5555-111", Decimal("10000.00"))
    settings = _settings(tmp_path)
    lakeshore = _month(tmp_path / "Lakeshore")
    make_october.write_statement(lakeshore / "bank" / "operating.pdf", "Operating", "100-4471-882", [(5, "Rent", "-10.00")])
    first = run_month(lakeshore, settings)
    bayview = _month(tmp_path / "Bayview", clinic="Harbourline Veterinary Group Inc., Bayview Clinic")
    make_october.write_statement(bayview / "bank" / "operating.pdf", "Operating", "200-5555-111",
                                 [(5, "Transfer to Lakeshore 100-4471-882", "-10.00")])
    second = run_month(bayview, settings)
    assert second.clinic_key == "bayview-clinic"
    assert not any(f.rule == "clinic_matched_by_bank_account" for f in second.findings)
    kept = service.load_result(settings, first.clinic_key, first.month)
    assert kept.clinic == "Lakeshore Clinic"                     # Lakeshore's October is still Lakeshore's


# --------------------------------------------------------------------------- 2: a damaged file never stops the run


@pytest.mark.parametrize("damaged", ["profile.json", "contracts.json", "months/2026-09/snapshot.json"])
def test_a_memory_file_that_is_not_text_is_set_aside_and_the_month_is_made(tmp_path, damaged):
    settings = _settings(tmp_path)
    september = run_month(_month(tmp_path / "September", "September", 9, 30), settings)
    base = settings.workspace / "clinics" / september.clinic_key
    path = base / damaged
    if not path.exists():
        path.write_text("[]", encoding="utf-8")
    held = b"\xff\xfe" + path.read_bytes()                      # bytes that are not text: a damaged sync copy
    path.write_bytes(held)

    assert [m.month for m in service.list_months(settings)] == ["2026-09"]
    october = run_month(_month(tmp_path / "October"), settings)
    lost = next(f for f in october.findings if f.rule == "memory_unreadable")
    assert Path(damaged).name in lost.detail and "not text" in lost.detail
    assert path.read_bytes() == held                            # never saved over
    assert path.with_name(path.name + ".damaged").read_bytes() == held


def test_a_damaged_character_in_the_decisions_log_does_not_lose_the_other_decisions(tmp_path):
    settings = _settings(tmp_path)
    folder = _month(tmp_path / "October")
    first = run_month(folder, settings)
    finding = next(f for f in first.findings if f.severity == "action")
    service.save_review(settings, first, finding.identity, "Waiting", "Invoice to follow.")
    log = settings.workspace / "clinics" / first.clinic_key / "decisions.jsonl"
    log.write_bytes(b'{"kind": "decision", "identity": "x\xff"}\n' + log.read_bytes())
    again = run_month(folder, settings)
    assert next(f for f in again.findings if f.identity == finding.identity).note == "Invoice to follow."


@pytest.mark.parametrize("damage", [b"\xff[", b'[{"number": 1}]'], ids=["not text", "another shape"])
def test_a_damaged_saved_ocr_reading_is_read_again(tmp_path, damage):
    if ocr.default_engine() is None:
        pytest.skip("no local OCR on this computer")
    folder = _month(tmp_path / "October")
    (folder / "invoices").mkdir()
    photo = Path(shutil.copy(SEPTEMBER / "invoices" / "IMG_2202.jpg", folder / "invoices"))
    cache = ReadingCache(tmp_path / "readings")
    cache._path(file_hash(photo), f"ocr-{ocr.default_engine()}", _OCR_VERSION).write_bytes(damage)
    item = next(item for item in take_inventory(folder, cache).items if item.name.endswith("IMG_2202.jpg"))
    assert item.kind == "invoice" and item.read_by.startswith("ocr")


@pytest.mark.parametrize("damage", [b"\xff{", b"[]"], ids=["not text", "another shape"])
def test_a_damaged_saved_ai_reading_is_not_used_and_the_month_is_made(tmp_path, damage):
    settings = _settings(tmp_path, ai_enabled=True)             # switched on, with no key: saved readings only
    folder = _month(tmp_path / "October")
    (folder / "contracts").mkdir()
    contract = Path(shutil.copy(SEPTEMBER / "contracts" / "Contract_Lakeshore_Property_Holdings.pdf", folder / "contracts"))
    cache = ReadingCache(settings.workspace / "readings")
    cache._path(file_hash(contract), f"ai-contract-{settings.model}", engine.PROMPT_VERSION).write_bytes(damage)
    result = run_month(folder, settings)
    assert [c.vendor for c in result.contracts] and result.ai_from_saved == 0


# --------------------------------------------------------------------------- 6c: a backup folder is not a month


def test_a_copy_of_a_months_folder_in_the_memory_is_not_taken_for_the_month(tmp_path):
    settings = _settings(tmp_path)
    september = run_month(_month(tmp_path / "September", "September", 9, 30), settings)
    months = settings.workspace / "clinics" / september.clinic_key / "months"
    shutil.copytree(months / "2026-09", months / "2026-09 copy")       # Finder's name for a duplicate
    run_month(_month(tmp_path / "September", "September", 9, 30, amount="99.00"), settings)
    assert [m.month for m in service.list_months(settings)] == ["2026-09"]
    october = run_month(_month(tmp_path / "October"), settings)
    assert october.previous_month == "2026-09"
    built_on = clinic_memory(settings, september.clinic_key).previous_snapshot("2026-10")
    assert [str(waiting.total) for waiting in built_on.awaiting] == ["99.00"]     # the re-run, not the old copy


# --------------------------------------------------------------------------- 9: the decisions log


def test_a_decision_recorded_after_a_line_cut_short_is_kept(tmp_path):
    settings = _settings(tmp_path)
    first = run_month(_month(tmp_path / "October"), settings)
    log = settings.workspace / "clinics" / first.clinic_key / "decisions.jsonl"
    log.write_text('{"kind": "decision", "identity": "x", "status": "Wait', encoding="utf-8")   # the computer stopped
    finding = next(f for f in first.findings if f.severity == "action")
    service.save_review(settings, first, finding.identity, "Accepted", "Agreed with the landlord.")
    assert clinic_memory(settings, first.clinic_key).decisions()[finding.identity].note == "Agreed with the landlord."


# --------------------------------------------------------------------------- 10: the command line


@pytest.mark.parametrize("command, what", [("run", "no such folder"), ("preflight", "no such folder"),
                                           ("run", "a single file"), ("preflight", "a single file"),
                                           ("preflight", "a damaged zip")])     # (run said a damaged zip plainly already)
def test_the_command_line_says_in_a_sentence_why_it_cannot_start(tmp_path, capsys, command, what):
    from monthend.cli import main

    target = {"no such folder": tmp_path / "nowhere", "a damaged zip": tmp_path / "September.zip",
              "a single file": tmp_path / "GL_Export.csv"}[what]
    if what != "no such folder":
        target.write_bytes(b"PK\x03\x04 not really a zip")
    assert main([command, str(target), "--workspace", str(tmp_path / "memory")]) == 1
    said = capsys.readouterr().err
    assert said.strip().startswith("Cannot") and "Traceback" not in said and "Error" not in said


def test_the_command_line_reports_failure_when_an_output_could_not_be_written(tmp_path, monkeypatch):
    from monthend.cli import main
    from monthend.outputs import workbook

    def locked(*args, **kwargs):
        raise PermissionError(13, "The workbook is open in Excel")
    monkeypatch.setattr(workbook, "write_workbook", locked)
    assert main(["run", str(_month(tmp_path / "October")), "--workspace", str(tmp_path / "memory")]) == 1
