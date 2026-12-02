"""The screens, group 3 (approved by the user): nothing processes a month again while a month is being processed;
dates read the same on every screen; and a corrected invoice from a scan of several takes the place of that one
invoice only.

Each test works on its own copy of a processed September.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
import shutil
import threading
from pathlib import Path

import pytest

from monthend import service
from monthend.names import slug
from monthend.settings import get_settings

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"
UI = Path(service.__file__).resolve().parent.parent / "app" / "ui.py"      # the app beside the code under test
MONTH = ("lakeshore-clinic", "2026-09")
WAIT = "Wait until the month has finished processing."
PADDED = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) 0\d\b")


def _settings(memory: Path):
    return dataclasses.replace(get_settings(workspace=memory, use_ai=False), model="claude-opus-5-5")


@pytest.fixture(scope="module")
def processed(workspace, tmp_path_factory):
    """September processed once, from the tool's own copy of its files, as the app does."""
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    memory = tmp_path_factory.mktemp("screens-g3") / "memory"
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


class _Chosen:
    """A file as the browser hands it over: the test browser cannot choose files, so the chooser is stood in for."""

    def __init__(self, name: str, data: bytes):
        self.name, self._data = name, data

    def getvalue(self) -> bytes:
        return self._data


def _choose(monkeypatch, name: str, data: bytes) -> None:
    import streamlit

    monkeypatch.setattr(streamlit, "file_uploader", lambda *args, accept_multiple_files=False, **kwargs:
                        [_Chosen(name, data)] if accept_multiple_files else _Chosen(name, data))


# --------------------------------------------------------------------------- one run at a time


def test_while_a_month_is_processing_nothing_processes_a_month_again(own, monkeypatch):
    """Two runs at once each wrote the month, and the one that finished last undid the other's change."""
    _choose(monkeypatch, "late.pdf", b"%PDF-1.4 a late file")
    result = service.load_result(own, *MONTH)
    first = result.report.exceptions[0]                  # MedWaste above its contract: a file and the contract's controls

    def controls() -> tuple[list[bool], str]:
        exceptions = _open("exceptions_page", month_choice=MONTH, **{"exceptions-focus": first.identity})
        next(g for g in exceptions.button_group if g.label == "What happens next?").set_value("Fix it").run()
        fix = [b.disabled for b in exceptions.button if b.key == f"fix-{slug(first.identity)}-go"]
        forms = [b.disabled for b in exceptions.button if b.label in {"Leave it out and update the month",
                                                                     "Record this price and update the month"}]
        said = " ".join(str(c.value) for c in exceptions.caption)
        next(g for g in exceptions.button_group if g.label == "What happens next?").set_value("Accept as is").run()
        save = [exceptions.button(key="save-accepted").disabled]
        said += " ".join(str(c.value) for c in exceptions.caption)
        added = _open("run_page", month_choice=MONTH)
        add = [b.disabled for b in added.button if b.key == "month-files-add-go"]
        said += " ".join(str(c.value) for c in added.caption)
        assert not exceptions.exception and not added.exception
        assert fix and len(forms) >= 2 and add
        return fix + forms + save + add, said

    release = threading.Event()
    run = threading.Thread(target=release.wait, name="month-end-run:test", daemon=True)   # as service.start_run names it
    run.start()
    try:
        disabled, said = controls()
    finally:
        release.set()
        run.join()
    assert all(disabled) and WAIT in said
    disabled, said = controls()                          # once it has finished, each is there to use
    assert not any(disabled) and WAIT not in said


# --------------------------------------------------------------------------- dates


def _text(at: AppTest) -> str:
    """What the screen itself words (a contract row's note is worded where the report is made, not here)."""
    parts = [str(e.value) for e in list(at.markdown) + list(at.caption) + list(at.info) + list(at.warning)]
    parts += [line for frame in at.dataframe if "Line" in frame.value for line in frame.value["Line"].astype(str)]   # proof
    return "\n".join(parts)


@pytest.mark.parametrize("page", ["contracts_page", "bank_page", "invoices_page", "review_page", "exceptions_page"])
def test_dates_read_as_sep_1_2026_on_every_screen(own, page):
    """The Review page printed Sep 1, 2026; the other screens Sep 01, 2026 (a contract's terms, for one)."""
    from monthend.results import MonthResult

    # Early-month days wherever the month has none of its own: when it was processed, a bank line, a suggested entry.
    path = own.workspace / "clinics" / "lakeshore-clinic" / "months" / "2026-09" / "result.json"
    result = MonthResult.model_validate_json(path.read_text(encoding="utf-8"))
    result.run_at = dt.datetime(2026, 10, 5, 9, 30)
    account = next(account for account in result.accounts if account.open_bank)
    account.open_bank[0].date = dt.date(2026, 9, 5)
    entry = next(f for f in result.report.exceptions if f.entry is not None)
    entry.entry.date = dt.date(2026, 9, 5)
    path.write_text(result.model_dump_json(), encoding="utf-8")
    at = _open(page, month_choice=MONTH, **{"exceptions-focus": entry.identity})
    assert not at.exception, [str(e.value) for e in at.exception]
    assert not PADDED.findall(_text(at)), PADDED.findall(_text(at))


# --------------------------------------------------------------------------- one invoice of a scan of several


def _scan_with_two_invoices(own, tmp_path):
    """September with a scan holding QF-2291 (page 1) and NC-5512 (page 2, 25% HST), and a corrected NC-5512."""
    from make_october import Bill, scan, write_bill

    first, second, corrected = tmp_path / "qf.pdf", tmp_path / "nc.pdf", tmp_path / "NC-5512 corrected.pdf"
    write_bill(first, Bill(vendor="QF Plumbing", number="QF-2291", date=dt.date(2026, 9, 9), account="6300",
                           lines=[("Emergency drain repair", 1, "1275.00", "1275.00")], tax="165.75"))
    write_bill(second, Bill(vendor="Northshore Courier", number="NC-5512", date=dt.date(2026, 9, 12), account="6300",
                            lines=[("Same-day courier", 1, "80.00", "80.00")], tax="20.00"))
    write_bill(corrected, Bill(vendor="Northshore Courier", number="NC-5512", date=dt.date(2026, 9, 12), account="6300",
                               lines=[("Same-day courier", 1, "80.00", "80.00")], tax="10.40"))
    scan([first, second], tmp_path / "scan0042.pdf")       # the office scanner: both bills in one file
    result = service.load_result(own, *MONTH)
    run_id, source = service.add_files(own, result, [("scan0042.pdf", (tmp_path / "scan0042.pdf").read_bytes())])
    result, _ = service.run_now(own, source, run_id=run_id)
    finding = next(f for f in result.report.exceptions if f.rule == "tax_overcharged")
    assert finding.sources[0].page == 2
    return result, finding, corrected


def _fix_with_the_corrected_invoice(own, tmp_path, monkeypatch):
    """Fix it on the tax overcharged on page 2, with the corrected invoice: (the run started, its source, the month)."""
    import streamlit

    result, finding, corrected = _scan_with_two_invoices(own, tmp_path)
    _choose(monkeypatch, corrected.name, corrected.read_bytes())
    started = []
    monkeypatch.setattr(service, "start_run", lambda settings, source, run_id=None, refresh=False:
                        started.append((Path(source), run_id)) or run_id)
    monkeypatch.setattr(streamlit, "switch_page", lambda page: None)
    at = _open("exceptions_page", month_choice=MONTH, **{"exceptions-focus": finding.identity})
    next(group for group in at.button_group if group.label == "What happens next?").set_value("Fix it").run()
    next(box for box in at.text_area if box.label == "Explanation *").input("The corrected invoice, from the courier.")
    at.button(key=f"fix-{slug(finding.identity)}-go").click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    [(source, run_id)] = started
    return source, run_id, result


def test_a_corrected_invoice_takes_the_place_of_one_invoice_in_a_scan_and_the_scan_stays(own, tmp_path, monkeypatch):
    """Replace with the corrected invoice took the whole scan out of the month, and the other invoice in it with it."""
    source, _, result = _fix_with_the_corrected_invoice(own, tmp_path, monkeypatch)
    assert (source / "Added later" / "scan0042.pdf").exists()                     # the scan stays, QF-2291 with it
    assert (source / "Added later" / "NC-5512 corrected.pdf").exists()
    second = next(d for d in result.documents if d.file == "Added later/scan0042.pdf#p2")
    left_out = service.memory_of(own, result).exclusions()
    assert set(left_out) == {second.sha} and left_out[second.sha].note == "The corrected invoice, from the courier."


def test_after_the_corrected_invoice_the_month_counts_it_once_and_keeps_the_others(own, tmp_path, monkeypatch):
    """DEPENDS ON THE CORE FIXER'S CHANGE to engine.split_duplicates (a document left out is kept out of duplicate
    detection). Without it the old page-2 reading still meets the corrected copy as a duplicate: it raises
    'two documents carry this number with different totals', and in one sort order NC-5512 is not counted at all."""
    source, run_id, _ = _fix_with_the_corrected_invoice(own, tmp_path, monkeypatch)
    after, _ = service.run_now(own, source, run_id=run_id)
    assert any(d.number == "QF-2291" for d in after.documents)
    counted = [r for r in after.payables.records if r.number == "NC-5512" and r.counts_this_month and not r.set_aside]
    assert [r.doc_file for r in counted] == ["Added later/NC-5512 corrected.pdf"]
    assert service.excluded_files(own, after).get("Added later/scan0042.pdf#p2") == "The corrected invoice, from the courier."
    rules = {f.rule for f in after.report.exceptions if "NC-5512" in f.title or "Northshore" in f.title}
    assert not rules & {"same_number_different_amount", "tax_overcharged"}, rules


# --------------------------------------------------------------------------- no new run while a month is processing


def test_while_a_month_is_processing_no_other_run_can_be_started(own, tmp_path, monkeypatch):
    """Process, and Process <month> for a month folder already in the tool's folder, started a second run at once."""
    folder = tmp_path / "September_2026_Lakeshore"
    shutil.copytree(SEPTEMBER, folder)

    def buttons() -> tuple[list[bool], str]:
        typed = _open("run_page", how="path")
        typed.text_input(key="folder-path").input(str(folder)).run()
        with monkeypatch.context() as empty:              # the first time on a computer: the months already here
            empty.setenv("MONTHEND_WORKSPACE", str(tmp_path / "empty"))
            first = _open("run_page")
        assert not typed.exception and not first.exception
        found = [b.disabled for b in typed.button if b.key == "run-month"]
        found += [b.disabled for b in first.button if b.key == "starter-September_2026_Lakeshore"]
        assert len(found) == 2
        return found, " ".join(str(c.value) for c in list(typed.caption) + list(first.caption))

    release = threading.Event()
    run = threading.Thread(target=release.wait, name="month-end-run:test", daemon=True)   # as service.start_run names it
    run.start()
    try:
        disabled, said = buttons()
    finally:
        release.set()
        run.join()
    assert all(disabled) and WAIT in said
    disabled, said = buttons()
    assert not any(disabled) and WAIT not in said


# --------------------------------------------------------------------------- a month given as a zip, with a file added


def _september_zip(path: Path, locked: str) -> None:
    """September's folder as a zip, with one more file in it, ``locked``, marked as protected with a password."""
    import zipfile

    with zipfile.ZipFile(path, "w") as bundle:
        for file in sorted(SEPTEMBER.rglob("*")):
            if file.is_file():
                bundle.write(file, file.relative_to(SEPTEMBER.parent).as_posix())
        bundle.writestr(zipfile.ZipInfo(locked), b"%PDF-1.4 locked")
    raw, name = bytearray(path.read_bytes()), locked.encode()
    for signature, flag_at, name_at in ((b"PK\x03\x04", 6, 30), (b"PK\x01\x02", 8, 46)):
        start = 0
        while (start := raw.find(signature, start)) >= 0:
            if raw[start + name_at:start + name_at + len(name)] == name:
                raw[start + flag_at] |= 0x1
            start += 4
    path.write_bytes(bytes(raw))


LOCKED = "September_2026_Lakeshore/invoices/locked.pdf"


def _not_used(result) -> dict[str, str]:
    return {row.name: row.note for row in result.inventory if row.note.startswith("Not used")}


def test_a_month_given_as_a_zip_still_says_what_it_could_not_use_after_a_file_is_added(own, tmp_path):
    _september_zip(tmp_path / "September.zip", LOCKED)
    run_id, source = service.stash_uploads(own, [("September.zip", (tmp_path / "September.zip").read_bytes())])
    first, _ = service.run_now(own, source, run_id=run_id)
    said = _not_used(first)
    assert "protected with a password" in said[LOCKED]
    run_id, source = service.add_files(own, first, [("late.txt", b"A late note from the vendor.")], user="test")
    after, _ = service.run_now(own, source, run_id=run_id)
    assert _not_used(after) == said                     # named as the zip's own first run names it, word for word
    assert not any(".not-taken-out" in name for name in after.skipped_files)


def test_a_file_in_a_zip_month_that_cannot_be_written_when_a_file_is_added_is_said(own, tmp_path, monkeypatch):
    """A file of the month's zip that could not be written into the new copy (a full disk, say) was left out unsaid."""
    import builtins
    import errno

    from monthend import intake

    _september_zip(tmp_path / "September.zip", LOCKED)
    run_id, source = service.stash_uploads(own, [("September.zip", (tmp_path / "September.zip").read_bytes())])
    first, _ = service.run_now(own, source, run_id=run_id)

    def full(path, *args, **kwargs):
        if str(path).endswith("scan0013.pdf") and "w" in (args[0] if args else kwargs.get("mode", "r")):
            raise OSError(errno.ENOSPC, "No space left on device")
        return builtins.open(path, *args, **kwargs)

    with monkeypatch.context() as disk:
        disk.setattr(intake, "open", full, raising=False)
        disk.setattr(service, "open", full, raising=False)
        run_id, source = service.add_files(own, first, [("late.txt", b"A late note from the vendor.")], user="test")
    after, _ = service.run_now(own, source, run_id=run_id)
    said = _not_used(after)
    assert "No space left on device" in said["September_2026_Lakeshore/invoices/scan0013.pdf"]
    assert "protected with a password" in said[LOCKED]
