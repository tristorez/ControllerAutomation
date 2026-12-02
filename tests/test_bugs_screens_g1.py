"""The screens, group 1: a file the tool cannot write or read just now is a sentence, never a crash; a month is
never taken for one it is not; and a file added later never takes the place of more than it should.

Each test works on its own copy of a processed September.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import os
import shutil
import zipfile
from pathlib import Path

import pytest

from monthend import service
from monthend.models import InvoiceDoc
from monthend.names import slug
from monthend.results import InventoryRow, MonthResult
from monthend.settings import get_settings

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"
UI = Path(service.__file__).resolve().parent.parent / "app" / "ui.py"      # the app beside the code under test
MONTH = ("lakeshore-clinic", "2026-09")


def _settings(memory: Path):
    return dataclasses.replace(get_settings(workspace=memory, use_ai=False), model="claude-opus-5-5")


@pytest.fixture(scope="module")
def processed(workspace, tmp_path_factory):
    """September processed once, from the tool's own copy of its files, as the app does."""
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    memory = tmp_path_factory.mktemp("screens-g1") / "memory"
    shutil.copytree(workspace / "readings", memory / "readings")
    settings = _settings(memory)
    run_id, source = service.stash_folder(settings, SEPTEMBER)
    service.run_now(settings, source, run_id=run_id)
    return memory


@pytest.fixture()
def own(processed, tmp_path, monkeypatch):
    memory = tmp_path / "memory"
    shutil.copytree(processed, memory)
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(memory))
    return _settings(memory)


def _screen(name: str, ui: str, state: dict) -> None:
    """Runs inside the test browser: load the app's file and draw one screen."""
    import importlib.util

    import streamlit as st

    spec = importlib.util.spec_from_file_location("monthend_ui", ui)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for key, value in state.items():
        st.session_state.setdefault(key, tuple(value) if key == "month_choice" else value)
    getattr(module, name)()


def _open(name: str, **state) -> AppTest:
    return AppTest.from_function(_screen, kwargs={"name": name, "ui": str(UI), "state": state}, default_timeout=120).run()


def _said(at: AppTest) -> str:
    return " ".join(str(element.value) for element in list(at.error) + list(at.warning))


# --------------------------------------------------------------------------- a file that cannot be written or read now


def test_a_decision_that_cannot_be_saved_just_now_says_so_and_the_page_stays(own):
    log = own.workspace / "clinics" / "lakeshore-clinic" / "decisions.jsonl"
    log.write_text("", encoding="utf-8")
    os.chmod(log, 0o444)                  # held by a sync client, say
    try:
        at = _open("exceptions_page", month_choice=MONTH)
        next(group for group in at.button_group if group.label == "What happens next?").set_value("Accept as is").run()
        next(box for box in at.text_area if box.label == "Explanation *").input("Agreed with the vendor.")
        at.button(key="save-accepted").click().run()
    finally:
        os.chmod(log, 0o644)
    assert not at.exception, [str(e.value) for e in at.exception]
    assert "Your decision could not be saved: another program may be using the file" in _said(at)
    assert any(str(m.value).startswith("**All ") for m in at.markdown)        # the rest of the page is there


def test_a_month_folder_with_a_file_that_cannot_be_copied_says_which_and_keeps_nothing(own, tmp_path):
    folder = tmp_path / "September_2026_Lakeshore"
    shutil.copytree(SEPTEMBER, folder)
    locked = folder / "invoices" / "scan0017.pdf"
    os.chmod(locked, 0o000)               # another program has it, or it is not downloaded yet
    runs = set((own.workspace / "runs").iterdir())
    try:
        at = _open("run_page", how="path")
        at.text_input(key="folder-path").input(str(folder)).run()
        at.button(key="run-month").click().run()
    finally:
        os.chmod(locked, 0o644)
    assert not at.exception, [str(e.value) for e in at.exception]
    assert "scan0017.pdf could not be copied into the tool's own folder" in _said(at)
    assert set((own.workspace / "runs").iterdir()) == runs           # no half-made copy is left behind
    assert "run" not in at.session_state


def test_a_reading_switch_that_cannot_be_saved_says_so_and_shows_what_still_holds(own, tmp_path, monkeypatch):
    folder = tmp_path / "settings"
    folder.mkdir()
    (folder / ".env").write_text("MONTHEND_CURRENCY=CAD\n", encoding="utf-8")
    # The folder cannot be written to: a settings file is saved whole, by a new file taking the old one's place.
    os.chmod(folder, 0o555)
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(folder))
    for name in ("MONTHEND_USE_AI", "MONTHEND_CURRENCY"):    # put back as they were after the test, whatever the page did
        monkeypatch.setenv(name, "1")
        monkeypatch.delenv(name)
    try:
        at = _open("setup_page")
        next(t for t in at.toggle if t.label.startswith("AI reader")).set_value(False).run()
    finally:
        os.chmod(folder, 0o755)
    assert not at.exception, [str(e.value) for e in at.exception]
    assert "The switch could not be saved" in _said(at)
    assert next(t for t in at.toggle if t.label.startswith("AI reader")).value is True     # still on, as it is
    assert get_settings().ai_enabled


def test_a_month_that_could_not_be_opened_for_a_moment_opens_when_it_can(own):
    result = own.workspace / "clinics" / "lakeshore-clinic" / "months" / "2026-09" / "result.json"
    os.chmod(result, 0o000)               # held by another program for a moment
    try:
        at = _open("review_page", month_choice=MONTH)
    finally:
        os.chmod(result, 0o644)
    said = " ".join(str(element.value) for element in list(at.info) + list(at.warning))
    assert "could not be opened just now" in said and "No month has been processed" not in said
    at.run()                              # it reads again: nothing about the file has changed
    assert [header.value for header in at.subheader] == ["The report"]


# --------------------------------------------------------------------------- two files of one name


def _named_month(tmp_path: Path) -> MonthResult:
    """A flat month folder with invoices/scan0013.pdf and a.pdf, and later files of the same names in Added later."""
    names = ["Added later/a.pdf", "Added later/scan0013.pdf", "a.pdf", "invoices/scan0013.pdf"]
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(name.encode())
    return MonthResult(run_at=dt.datetime(2026, 10, 5), source=str(tmp_path), clinic_key="test-clinic", month="2026-09",
                       inventory=[InventoryRow(name=name, kind="invoice", path=str(tmp_path / name), sha=name)
                                  for name in names],
                       documents=[InvoiceDoc(file="Added later/a.pdf", sha="added", vendor="QF Plumbing"),
                                  InvoiceDoc(file="a.pdf", sha="own", vendor="Brightline Equipment Leasing")])


def test_the_document_shown_beside_an_exception_is_its_own_not_a_later_file_of_the_same_name(tmp_path):
    result = _named_month(tmp_path)
    settings = _settings(tmp_path / "memory")
    assert service.source_path(settings, result, "invoices/scan0013.pdf") == tmp_path / "invoices" / "scan0013.pdf"
    assert service.source_path(settings, result, "Added later/scan0013.pdf") == tmp_path / "Added later" / "scan0013.pdf"


def test_leaving_out_an_invoice_leaves_out_that_one_not_a_later_file_of_the_same_name(tmp_path):
    result = _named_month(tmp_path)
    decision = service.exclude_document(_settings(tmp_path / "memory"), result, "a.pdf", "Sent twice.", user="test")
    assert decision.identity == "own" and "Brightline" in decision.title


# --------------------------------------------------------------------------- one invoice of a file of several


def test_a_scan_of_several_invoices_is_never_replaced_whole_to_correct_one_of_them(own, tmp_path):
    """Replace with the corrected invoice took the whole scan out of the month, and the other invoices in it with it."""
    from make_october import Bill, scan, write_bill

    first, second = tmp_path / "qf.pdf", tmp_path / "nc.pdf"
    write_bill(first, Bill(vendor="QF Plumbing", number="QF-2291", date=dt.date(2026, 9, 9), account="6300",
                           lines=[("Emergency drain repair", 1, "1275.00", "1275.00")], tax="165.75"))
    write_bill(second, Bill(vendor="Northshore Courier", number="NC-5512", date=dt.date(2026, 9, 12), account="6300",
                            lines=[("Same-day courier", 1, "80.00", "80.00")], tax="20.00"))     # 25% HST
    scan([first, second], tmp_path / "scan0042.pdf")       # the office scanner: both bills in one file
    result = service.load_result(own, *MONTH)
    run_id, source = service.add_files(own, result, [("scan0042.pdf", (tmp_path / "scan0042.pdf").read_bytes())])
    result, _ = service.run_now(own, source, run_id=run_id)
    finding = next(f for f in result.report.exceptions if f.rule == "tax_overcharged")
    assert finding.sources[0].page == 2

    at = _open("exceptions_page", month_choice=MONTH, **{"exceptions-focus": finding.identity})
    next(group for group in at.button_group if group.label == "What happens next?").set_value("Fix it").run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert not [button for button in at.button if button.key == f"fix-{slug(finding.identity)}-go"]   # no whole-file swap
    said = " ".join(str(caption.value) for caption in at.caption)
    assert "scan0042.pdf holds other invoices too, so it is not replaced whole" in said
    assert "Correct the figures" in [expander.label for expander in at.expander]       # her figures, for this one


# --------------------------------------------------------------------------- a zip with a password-protected file in it


def _locked_zip(path: Path) -> None:
    """A zip holding open.pdf and locked.pdf, the second marked as protected with a password."""
    info = zipfile.ZipInfo("locked.pdf")
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("open.pdf", b"%PDF-1.4 open")
        bundle.writestr(info, b"%PDF-1.4 locked")
    raw = bytearray(path.read_bytes())
    for signature, flag_at, name_at in ((b"PK\x03\x04", 6, 30), (b"PK\x01\x02", 8, 46)):
        start = 0
        while (start := raw.find(signature, start)) >= 0:
            if raw[start + name_at:start + name_at + 10] == b"locked.pdf":
                raw[start + flag_at] |= 0x1
            start += 4
    path.write_bytes(bytes(raw))


@pytest.mark.parametrize("given_as", ["a folder holding the zip", "the zip itself"])
def test_a_file_added_to_a_month_with_a_password_protected_zip_is_added(tmp_path, given_as):
    month = tmp_path / "month"
    month.mkdir()
    (month / "GL.csv").write_text("Date,Account,Debit,Credit\n", encoding="utf-8")
    _locked_zip(month / "bills.zip")
    with zipfile.ZipFile(month / "bills.zip") as check:
        assert [info.flag_bits & 0x1 for info in check.infolist()] == [0, 1]
    source = month if given_as == "a folder holding the zip" else month / "bills.zip"
    result = MonthResult(run_at=dt.datetime(2026, 10, 5), source=str(source), month="2026-09", month_label="September 2026")
    _, root = service.add_files(_settings(tmp_path / "memory"), result, [("late.pdf", b"%PDF-1.4 late")], user="test")
    assert (root / "Added later" / "late.pdf").read_bytes() == b"%PDF-1.4 late"
