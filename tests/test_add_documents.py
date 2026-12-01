"""A file added to a month after it was processed, or put in place of one, clears what it should and nothing else.

Each test works on its own copy of a processed September, with Dana's two notes recorded. The
files the month was first processed from are never changed: every test checks that.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import io
import shutil
import zipfile
from decimal import Decimal
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from monthend import service
from monthend.settings import get_settings

SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"
UI = Path(__file__).resolve().parent.parent / "app" / "ui.py"


def _settings(workspace: Path):
    return dataclasses.replace(get_settings(workspace=workspace, use_ai=False), model="claude-opus-5-5")


def _tree(path: Path) -> dict[str, str]:
    """Every file under a folder (or a zip), with its hash: to show nothing in it changed."""
    if path.is_file():
        return {"": hashlib.sha256(path.read_bytes()).hexdigest()}
    return {p.relative_to(path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(path.rglob("*")) if p.is_file()}


def _process(workspace: Path, source: Path):
    """Process September from ``source`` and record Dana's two notes from her Oct 1 email."""
    settings = _settings(workspace)
    result, _ = service.run_now(settings, source)
    medwaste = next(f for f in result.findings if f.rule == "above_contract")
    plumbing = next(f for f in result.findings if f.rule == "no_invoice_on_file")
    service.save_review(settings, result, medwaste.identity, "Open", "Rep said prices went up. No amendment yet.", "test")
    service.save_review(settings, result, plumbing.identity, "Open", "Invoice to follow.", "test")
    service.rerun(settings, result)            # as the app does after a decision, so the month shows it
    return service.load_result(settings, result.clinic_key, result.month)


@pytest.fixture(scope="module")
def processed(rehearsal, tmp_path_factory):
    """September processed once from a copy of its folder; each test copies this workspace."""
    folder = tmp_path_factory.mktemp("added-later")
    shutil.copytree(rehearsal.settings.workspace / "readings", folder / "memory" / "readings")    # already read
    source = folder / "September_2026_Lakeshore"
    shutil.copytree(SEPTEMBER, source)
    _process(folder / "memory", source)
    return SimpleNamespace(memory=folder / "memory", source=source, files=_tree(source))


@pytest.fixture()
def month(processed, tmp_path):
    memory = tmp_path / "memory"
    shutil.copytree(processed.memory, memory)
    settings = _settings(memory)
    return SimpleNamespace(settings=settings, result=service.load_result(settings, "lakeshore-clinic", "2026-09"))


def _added(month, chosen, replaces=""):
    run_id, source = service.add_files(month.settings, month.result, chosen, replaces=replaces, user="test")
    service.run_now(month.settings, source, run_id=run_id)
    return service.load_result(month.settings, "lakeshore-clinic", "2026-09")


def _qf_invoice(folder: Path) -> bytes:
    from make_october import Bill, write_bill

    path = folder / "QF-2291.pdf"
    write_bill(path, Bill(vendor="QF Plumbing", number="QF-2291", date=dt.date(2026, 9, 9), account="6300",
                          lines=[("Emergency drain repair, treatment room 2", 1, "1275.00", "1275.00")], tax="165.75"))
    return path.read_bytes()


def _kept(before, after) -> list[tuple]:
    """Each exception's identity with what Dana decided and the figures it was decided on."""
    now = {f.identity: f for f in after.findings}
    return [(f.identity, f.status, f.note, f.first_seen, f.facts_hash, now[f.identity].status, now[f.identity].note,
             now[f.identity].first_seen, now[f.identity].facts_hash)
            for f in before.findings if f.identity in now]


def test_the_missing_invoice_added_clears_its_exception_and_keeps_every_decision(processed, month, tmp_path):
    before = month.result
    plumbing = next(f for f in before.findings if f.rule == "no_invoice_on_file")
    after = _added(month, [("QF-2291.pdf", _qf_invoice(tmp_path))])

    assert plumbing.identity not in {f.identity for f in after.findings}
    assert any(doc.number == "QF-2291" for doc in after.documents)
    for kept in _kept(before, after):
        assert kept[1:5] == kept[5:9], kept[0]          # status, note, first seen and figures as they were
    medwaste = next(f for f in after.findings if f.rule == "above_contract")
    assert (medwaste.status, medwaste.note) == ("Waiting", "Rep said prices went up. No amendment yet.")
    assert [(c.added, c.replaced, c.by) for c in after.changes] == [(["Added later/QF-2291.pdf"], "", "test")]
    assert _tree(processed.source) == processed.files      # the files it was first processed from: untouched


def test_the_ledger_exported_again_after_booking_the_bank_items_replaces_the_old_one(processed, month):
    import openpyxl

    before = month.result
    unbooked = [f for f in before.findings if f.rule == "bank_only"]
    assert len(unbooked) == 3
    book = openpyxl.load_workbook(processed.source / before.ledger_file)
    sheet = book["General ledger"]
    when = dt.datetime(2026, 9, 29)
    accounts = {"merchant": ("6720", "Merchant fees"), "fee": ("6710", "Bank charges"), "interest": ("4900", "Interest income")}
    for entry, finding in enumerate(sorted(unbooked, key=lambda f: f.identity), start=4210):    # the entries the tool suggested
        amount = float(finding.facts["amount"])
        account, name = next(pair for word, pair in accounts.items() if word in finding.identity)
        other, bank = (abs(amount), None), (None, abs(amount))
        if amount > 0:
            other, bank = bank, other
        sheet.append([when, f"JE-{entry}", "GJ", account, name, "Kestrel Bank", finding.title[:40], *other])
        sheet.append([when, f"JE-{entry}", "GJ", "1000", "Operating bank account", "Kestrel Bank", finding.title[:40], *bank])
    buffer = io.BytesIO()
    book.save(buffer)

    after = _added(month, [("GL_Export_Sep2026_booked.xlsx", buffer.getvalue())], replaces=before.ledger_file)

    assert after.ledger_file == "Added later/GL_Export_Sep2026_booked.xlsx"
    now = {f.identity for f in after.findings}
    assert now == {f.identity for f in before.findings} - {f.identity for f in unbooked}    # those three, and only those
    assert [a.reconciled for a in after.accounts] == [a.reconciled for a in before.accounts]
    assert [(c.added, c.replaced) for c in after.changes] == [(["Added later/GL_Export_Sep2026_booked.xlsx"],
                                                               "GL_Export_Sep2026.xlsx")]
    for kept in _kept(before, after):
        assert kept[1:3] == kept[5:7], kept[0]          # status and note as they were
    # The replaced export is recorded where it prints: the workbook's Run notes tab.
    notes = openpyxl.load_workbook(month.settings.workspace / "clinics" / "lakeshore-clinic" / "months" / "2026-09"
                                   / "workbook.xlsx")["Run notes"]
    said = [row for row in notes.iter_rows(values_only=True) if row[0] == "File replaced"]
    assert said and said[0][1].startswith("GL_Export_Sep2026.xlsx was replaced by Added later/GL_Export_Sep2026_booked.xlsx")
    assert _tree(processed.source) == processed.files



def test_a_document_left_out_stays_out_with_its_reason(processed, month, tmp_path):
    service.exclude_document(month.settings, month.result, "invoices/scan0013.pdf", "Same linen invoice as FLS-03567.",
                             user="test")
    service.rerun(month.settings, month.result)
    month.result = service.load_result(month.settings, "lakeshore-clinic", "2026-09")
    after = _added(month, [("QF-2291.pdf", _qf_invoice(tmp_path))])
    assert service.excluded_files(month.settings, after) == {"invoices/scan0013.pdf": "Same linen invoice as FLS-03567."}
    assert any(f.rule == "document_excluded" for f in after.findings) == \
        any(f.rule == "document_excluded" for f in month.result.findings)

def test_a_file_already_in_the_month_is_refused_and_nothing_is_made(processed, month):
    runs = set((month.settings.workspace / "runs").iterdir())
    again = (processed.source / "invoices" / "Invoice_AAH-04963.pdf").read_bytes()
    with pytest.raises(ValueError, match="already in September 2026's files, as invoices/Invoice_AAH-04963.pdf"):
        service.add_files(month.settings, month.result, [("AAH copy.pdf", again)], user="test")
    assert set((month.settings.workspace / "runs").iterdir()) == runs
    with pytest.raises(ValueError, match="not one of September 2026's files"):
        service.add_files(month.settings, month.result, [("x.pdf", b"%PDF-1.4 new")], replaces="nowhere.pdf")



def test_a_name_that_climbs_out_of_the_month_is_never_replaced(processed, tmp_path):
    """A zip can hold a name like ../../x that unpacking skips: it is not one of the month's files, and nothing goes."""
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    memory = tmp_path / "memory"
    shutil.copytree(processed.memory / "readings", memory / "readings")      # September's readings, already saved
    archive = tmp_path / "September.zip"
    climbing = "../../../../clinics/lakeshore-clinic/months/2026-09/result.json"
    with zipfile.ZipFile(archive, "w") as bundle:
        for path in sorted(SEPTEMBER.rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(SEPTEMBER).as_posix())
        bundle.writestr(climbing, b"{}")
    result = _process(memory, archive)
    settings = _settings(memory)
    remembered = memory / "clinics" / "lakeshore-clinic" / "months" / "2026-09" / "result.json"
    runs = set((memory / "runs").iterdir())
    assert climbing not in service._month_hashes(archive).values()
    for name in (climbing, "../September.zip", "/etc/hosts"):
        with pytest.raises(ValueError, match="not one of September 2026's files"):
            service.add_files(settings, result, [("x.pdf", b"%PDF-1.4 new")], replaces=name)
    assert remembered.exists() and set((memory / "runs").iterdir()) == runs

    # A month kept as a folder: a name that leads out of it is refused the same way.
    folder = tmp_path / "September_2026_Lakeshore"
    shutil.copytree(SEPTEMBER, folder)
    (tmp_path / "outside.txt").write_text("not the month's")
    result = _process(memory, folder)
    with pytest.raises(ValueError, match="not one of September 2026's files"):
        service.add_files(settings, result, [("x.pdf", b"%PDF-1.4 new")], replaces="../outside.txt")
    assert (tmp_path / "outside.txt").exists()

def test_the_same_invoice_saved_again_under_another_name_is_counted_once(processed, month):
    before = month.result
    resaved = (processed.source / "invoices" / "Invoice_AAH-04963.pdf").read_bytes() + b"\n% saved again\n"
    after = _added(month, [("Atlas invoice.pdf", resaved)])
    assert len(after.payables.records) == len(before.payables.records)
    assert after.report.report_spend == before.report.report_spend
    assert any(f.rule == "same_invoice_twice" and "AAH-04963" in f.title for f in after.findings)


def test_the_month_can_go_back_to_its_files_before_the_last_change(processed, month, tmp_path):
    before = month.result
    after = _added(month, [("QF-2291.pdf", _qf_invoice(tmp_path))])
    earlier = service.earlier_files(month.settings, after)
    assert earlier == processed.source
    service.run_now(month.settings, earlier)
    back = service.load_result(month.settings, "lakeshore-clinic", "2026-09")
    assert back.changes == []
    assert {f.identity for f in back.findings} == {f.identity for f in before.findings}
    assert service.earlier_files(month.settings, back) is None


def test_a_month_that_came_as_a_zip_takes_a_second_change_on_top_of_the_first(processed, tmp_path):
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    memory = tmp_path / "memory"
    shutil.copytree(processed.memory / "readings", memory / "readings")      # September's readings, already saved
    archive = tmp_path / "September.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        for path in sorted(SEPTEMBER.rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(SEPTEMBER).as_posix())
    as_given = _tree(archive)
    first = _process(memory, archive)
    month = SimpleNamespace(settings=_settings(memory), result=first)
    second = _added(month, [("QF-2291.pdf", _qf_invoice(tmp_path))])
    month.result = second
    third = _added(month, [("statement.pdf", (SEPTEMBER / "bank_statements" /
                                              "Kestrel_Operating_100-4471-882_Sep2026.pdf").read_bytes() + b"\n%\n")],
                   replaces="bank_statements/Kestrel_Operating_100-4471-882_Sep2026.pdf")
    assert [(c.added, c.replaced) for c in third.changes] == [
        (["Added later/QF-2291.pdf"], ""),
        (["Added later/statement.pdf"], "bank_statements/Kestrel_Operating_100-4471-882_Sep2026.pdf")]
    assert "bank_statements/Kestrel_Operating_100-4471-882_Sep2026.pdf" not in {row.name for row in third.inventory}
    assert {f.identity for f in third.findings if f.rule != "no_invoice_on_file"} == \
        {f.identity for f in first.findings if f.rule != "no_invoice_on_file"}
    assert _tree(archive) == as_given


def _exceptions(ui: str, focus: str) -> None:
    """Runs inside the test browser: September's exceptions, with one of them on show."""
    import importlib.util

    import streamlit as st

    spec = importlib.util.spec_from_file_location("monthend_ui", ui)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    st.session_state.setdefault("month_choice", ("lakeshore-clinic", "2026-09"))
    st.session_state.setdefault("exceptions-focus", focus)
    module.exceptions_page()


def _add_files(ui: str) -> None:
    import importlib.util

    import streamlit as st

    spec = importlib.util.spec_from_file_location("monthend_ui", ui)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    st.session_state.setdefault("month_choice", ("lakeshore-clinic", "2026-09"))
    module.run_page()


@pytest.mark.parametrize("rule, label", [("no_invoice_on_file", "Add the invoice"),
                                         ("bank_only", "Add the updated ledger export"),
                                         ("statement_incomplete", "Replace with the full statement")])
def test_an_exception_a_file_can_clear_offers_that_file(month, monkeypatch, rule, label):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("MONTHEND_WORKSPACE", str(month.settings.workspace))
    finding = next(f for f in month.result.findings if f.rule == rule)
    at = AppTest.from_function(_exceptions, kwargs={"ui": str(UI), "focus": finding.identity}, default_timeout=60).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    # A file is what clears it, so the page opens on Fix it, with the file to add and an explanation to give; unless
    # the controller has already said she is waiting for it, when it opens on that, with Fix it a click away.
    choice = next(group for group in at.button_group if group.label == "What happens next?")
    assert choice.value == ("Waiting on someone" if finding.status == "Waiting" else "Fix it")
    if choice.value != "Fix it":
        choice.set_value("Fix it").run()
    assert label in [button.label for button in at.button]
    assert "Explanation *" in [box.label for box in at.text_area]
    captions = " ".join(str(caption.value) for caption in at.caption)
    if rule == "bank_only":
        assert "It takes the place of GL\\_Export\\_Sep2026.xlsx" in captions or "GL_Export_Sep2026.xlsx" in captions


def test_the_add_files_page_offers_to_add_or_replace_a_file_in_the_month_in_hand(month, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("MONTHEND_WORKSPACE", str(month.settings.workspace))
    at = AppTest.from_function(_add_files, kwargs={"ui": str(UI)}, default_timeout=60).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert "Add or replace a file in September 2026" in [expander.label for expander in at.expander]
    which = next(box for box in at.selectbox if box.label == "Does it take the place of a file already here?")
    assert which.options[:2] == ["No: it is a new document", "GL_Export_Sep2026.xlsx (Ledger export)"]


class _Chosen:
    """A file as the browser hands it over: the test browser cannot choose files, so the chooser is stood in for."""

    def __init__(self, name: str, data: bytes):
        self.name, self._data = name, data

    def getvalue(self) -> bytes:
        return self._data


def test_the_invoice_added_on_its_exception_runs_the_month_and_says_what_it_cleared(month, monkeypatch, tmp_path):
    pytest.importorskip("streamlit")
    import streamlit
    from streamlit.testing.v1 import AppTest

    from monthend.names import slug

    monkeypatch.setenv("MONTHEND_WORKSPACE", str(month.settings.workspace))
    invoice = _qf_invoice(tmp_path)
    monkeypatch.setattr(streamlit, "file_uploader", lambda *args, accept_multiple_files=False, **kwargs:
                        [_Chosen("QF-2291.pdf", invoice)] if accept_multiple_files else _Chosen("QF-2291.pdf", invoice))
    started, switched = [], []
    monkeypatch.setattr(service, "start_run", lambda settings, source, run_id=None, refresh=False:
                        started.append((Path(source), run_id)) or run_id)
    monkeypatch.setattr(streamlit, "switch_page", lambda page: switched.append(page))
    plumbing = next(f for f in month.result.findings if f.rule == "no_invoice_on_file")
    at = AppTest.from_function(_exceptions, kwargs={"ui": str(UI), "focus": plumbing.identity}, default_timeout=60).run()
    next(group for group in at.button_group if group.label == "What happens next?").set_value("Fix it").run()
    at.button(key=f"fix-{slug(plumbing.identity)}-go").click().run()
    assert any("Write an explanation first" in str(error.value) for error in at.error)     # it needs one
    assert not started
    next(box for box in at.text_area if box.label == "Explanation *").input("The invoice came by email on Oct 3.")
    at.button(key=f"fix-{slug(plumbing.identity)}-go").click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    [(source, run_id)] = started
    assert source.is_relative_to(month.settings.workspace / "runs" / run_id / "inputs")
    assert (source / "Added later" / "QF-2291.pdf").read_bytes() == invoice
    assert at.session_state["run"] == run_id and switched          # on to the Add files page, to follow the run
    change = at.session_state["file_change"]
    assert change["what"] == "Added QF-2291.pdf" and plumbing.identity in change["before"]

    # The run itself, then the exceptions as they are after it.
    service.run_now(month.settings, source, run_id=run_id)
    at = AppTest.from_function(_exceptions, kwargs={"ui": str(UI), "focus": ""}, default_timeout=60)
    at.session_state["fresh_run"] = True
    at.session_state["file_change"] = change
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    said = " ".join(str(element.value) for element in at.info)
    assert "Added QF-2291.pdf" in said and "1 exception cleared: QF Plumbing" in said


def test_the_ledger_replaced_from_the_add_files_page_leaves_the_old_one_out(month, monkeypatch, processed):
    pytest.importorskip("streamlit")
    import streamlit
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("MONTHEND_WORKSPACE", str(month.settings.workspace))
    ledger = (processed.source / "GL_Export_Sep2026.xlsx").read_bytes() + b"\0"    # stands in for a new export
    monkeypatch.setattr(streamlit, "file_uploader", lambda *args, accept_multiple_files=False, **kwargs:
                        [_Chosen("GL new.xlsx", ledger)] if accept_multiple_files else _Chosen("GL new.xlsx", ledger))
    started = []
    monkeypatch.setattr(service, "start_run", lambda settings, source, run_id=None, refresh=False:
                        started.append(Path(source)) or run_id)
    monkeypatch.setattr(streamlit, "switch_page", lambda page: None)
    at = AppTest.from_function(_add_files, kwargs={"ui": str(UI)}, default_timeout=60).run()
    next(box for box in at.selectbox if box.label == "Does it take the place of a file already here?").set_value(
        "GL_Export_Sep2026.xlsx").run()
    button = at.button(key="month-files-replace-go")
    assert button.label == "Replace it and process the month"
    button.click().run()
    assert not at.exception, [str(e.value) for e in at.exception]
    [source] = started
    assert not (source / "GL_Export_Sep2026.xlsx").exists() and (source / "Added later" / "GL new.xlsx").exists()
    assert (processed.source / "GL_Export_Sep2026.xlsx").exists()         # the kept files are as they were
    assert at.session_state["file_change"]["what"] == "GL new.xlsx in place of GL_Export_Sep2026.xlsx"


# --------------------------------------------------------------------------- every fix in the table clears its exception
#
# monthend/fixes.py promises the controller that a file clears an exception. Each promise is shown
# here: the exception is raised on September or the rehearsal October (as they come, or with a file
# taken out, spoiled or altered), then the file the table names is added, and the exception is gone.


@pytest.fixture(scope="module")
def rehearsed(rehearsal, figures, tmp_path_factory):
    """The memory before September (readings only) and before the rehearsal October (September processed).

    The session's rehearsal has read every document of both months already, so its saved readings
    make each run here a matter of a second.
    """
    folder = tmp_path_factory.mktemp("every-fix")
    for name in ("empty", "after-september"):
        shutil.copytree(rehearsal.settings.workspace / "readings", folder / name / "readings")
    service.run_now(_settings(folder / "after-september"), SEPTEMBER)
    october, _ = figures
    return SimpleNamespace(folder=folder, sources={"2026-09": SEPTEMBER, "2026-10": october},
                           before={"2026-09": folder / "empty", "2026-10": folder / "after-september"})


def _sheet(book):
    return book.worksheets[0]


def _ledger_bytes(source: Path, name: str, edit) -> bytes:
    import openpyxl

    book = openpyxl.load_workbook(source / name)
    edit(_sheet(book))
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _book(entry, payee: str):
    """An edit that books a suggested entry at the end of the ledger, as the controller would, with the next number."""
    import re

    def edit(sheet) -> None:
        rows = list(sheet.iter_rows(values_only=True))
        names = {row[4]: row[3] for row in rows if row and isinstance(row[3], str) and row[3].isdigit()}
        number = max(int(row[1][3:]) for row in rows if row and isinstance(row[1], str) and row[1].startswith("JE-")) + 1
        for label, debit, credit in entry.lines:
            found = re.match(r"(\d{3,6})\s+(.+)", label)
            code, name = (found.group(1), found.group(2)) if found else (names[label], label)
            sheet.append([dt.datetime.combine(entry.date, dt.time()), f"JE-{number}", "GJ", code, name, payee, entry.memo,
                          float(debit) or None, float(credit) or None])
    return edit


def _without_memo(words: str):
    def edit(sheet) -> None:
        for row in range(sheet.max_row, 0, -1):
            if words in str(sheet.cell(row, 7).value or ""):
                sheet.delete_rows(row)
    return edit


def _without_entry(number: str):
    def edit(sheet) -> None:
        for row in range(sheet.max_row, 0, -1):
            if sheet.cell(row, 2).value == number:
                sheet.delete_rows(row)
    return edit


def _bill_bytes(tmp_path: Path, number: str, like: dict | None = None, **changes) -> bytes:
    """A rehearsal bill as made for October, with ``changes``; or, with ``like``, a new bill made on its pattern."""
    from make_october import bill, write_bill

    made = dataclasses.replace(bill(number), **(like or changes))
    path = tmp_path / "made" / f"{made.number}.pdf"
    write_bill(path, made)
    return path.read_bytes()


def _without_pages(path: Path, drop: int) -> None:
    import pypdfium2

    whole = pypdfium2.PdfDocument(path.read_bytes())
    kept = pypdfium2.PdfDocument.new()
    kept.import_pages(whole, [index for index in range(len(whole)) if index != drop])
    buffer = io.BytesIO()
    kept.save(buffer)
    path.write_bytes(buffer.getvalue())


def _signed_amendment(tmp_path: Path) -> bytes:
    from make_october import write_document

    path = tmp_path / "made" / "MedWaste_Amendment_No1_countersigned.pdf"
    write_document(
        path, ["MedWaste Solutions Canada"], "AMENDMENT No. 1 TO WASTE SERVICES AGREEMENT", [], [], None,
        ["Between MedWaste Solutions Canada (the Contractor) and Harbourline Veterinary Group Inc. (the Client),",
         "amending their agreement dated June 1, 2024.",
         "",
         "1. Section 2 (Price) is amended by replacing $385.00 with $410.00 per month plus HST.",
         "2. This amendment takes effect on August 1, 2026.",
         "3. All other terms of the agreement remain in effect."],
        ["For the Contractor:", "/s/ R. Delgado, Account Manager        Date: October 16, 2026", "",
         "For the Client:", "/s/ Dana Whitfield, Controller        Date: October 20, 2026"])
    return path.read_bytes()


def _original(name: str):
    """The fix that puts back the file a case took out or spoiled: added if it was taken out, replaced if spoiled."""
    def fix(source, kept, result, finding, tmp_path):
        return [(PurePosixPath(name).name, (kept / name).read_bytes())], (name if (source / name).exists() else "")
    return fix


def _remove(name: str):
    def mutate(source: Path) -> None:
        (source / name).unlink()
    return mutate


def _spoil(name: str):
    def mutate(source: Path) -> None:
        (source / name).write_bytes(b"%PDF-1.4\n% the download stopped here\n" if name.endswith(".pdf") else b"PK\x03\x04broken")
    return mutate


def _ledger_fix(edit_for):
    """The fix for a ledger item: the entry booked, the ledger exported again, the new export in place of the old."""
    def fix(source, kept, result, finding, tmp_path):
        return [("Ledger exported again.xlsx", _ledger_bytes(source, result.ledger_file, edit_for(finding)))], \
            result.ledger_file
    return fix


def _replace_with(make):
    def fix(source, kept, result, finding, tmp_path):
        name = next(ref.file for ref in finding.sources if ref.file)
        return [(f"corrected {PurePosixPath(name).name}", make(tmp_path))], name
    return fix


def _add(name, make):
    def fix(source, kept, result, finding, tmp_path):
        return [(name, make(tmp_path))], ""
    return fix


_NO_CHANGE = None
_SEP_PAYROLL = "bank_statements/Kestrel_Payroll_100-4471-890_Sep2026_scanned.pdf"
CASES = {
    # rule: (month, a change to the month's files that raises it, words in its title, the fix)
    "no_invoice_on_file": ("2026-09", _NO_CHANGE, "QF Plumbing", _add("QF-2291.pdf", _qf_invoice)),
    "contract_no_invoice": ("2026-09", lambda source: (_remove("invoices/CleanSlate_CS-05290.pdf")(source), (
        source / "GL_Export_Sep2026.xlsx").write_bytes(_ledger_bytes(source, "GL_Export_Sep2026.xlsx",
                                                                     _without_memo("CS-05290")))), "CleanSlate",
                            _original("invoices/CleanSlate_CS-05290.pdf")),
    "ledger_account_without_statement": ("2026-09", _remove(_SEP_PAYROLL), "", _original(_SEP_PAYROLL)),
    "contract_not_on_file": ("2026-09", _remove("contracts/Contract_CleanSlate_Janitorial_Services.pdf"), "CleanSlate",
                             _original("contracts/Contract_CleanSlate_Janitorial_Services.pdf")),
    "statement_shows_unknown_invoice": ("2026-10", _NO_CHANGE, "NPW-07662", _add("NPW-07662.pdf", lambda tmp: _bill_bytes(
        tmp, "NPW-07650", like=dict(number="NPW-07662", lines=[("Pharmaceuticals", 1, "1313.20", "1313.20")],
                                    tax="170.72", file="NPW-07662.pdf")))),
    "payables_reduced_without_document": ("2026-10", _remove("bills/FreshLinen_credit_note.pdf"), "",
                                          _original("bills/FreshLinen_credit_note.pdf")),
    "amendment_not_signed": ("2026-10", _NO_CHANGE, "MedWaste", _replace_with(_signed_amendment)),
    "above_contract": ("2026-09", _NO_CHANGE, "MedWaste", _add("MedWaste amendment.pdf", _signed_amendment)),
    "statement_incomplete": ("2026-10", lambda source: _without_pages(source / "bank" / "Kestrel_Operating_Oct2026.pdf", 2),
                             "Operating", _original("bank/Kestrel_Operating_Oct2026.pdf")),
    "document_unreadable": ("2026-10", _NO_CHANGE, "AAH-05023", _replace_with(lambda tmp: _bill_bytes(tmp, "AAH-05023"))),
    "contract_unreadable": ("2026-09", _spoil("contracts/Contract_CleanSlate_Janitorial_Services.pdf"), "",
                            _original("contracts/Contract_CleanSlate_Janitorial_Services.pdf")),
    "statement_wrong_month": ("2026-10", lambda source: shutil.copy(SEPTEMBER / "bank_statements" /
                              "Kestrel_Operating_100-4471-882_Sep2026.pdf", source / "bank" / "Kestrel_Operating_Oct2026.pdf"),
                              "", _original("bank/Kestrel_Operating_Oct2026.pdf")),
    "billed_to_other_name": ("2026-10", _NO_CHANGE, "DS-08771", _replace_with(lambda tmp: _bill_bytes(
        tmp, "DS-08771", bill_to=["Harbourline Veterinary Group Inc.", "Harbourline Veterinary, Lakeshore Clinic",
                                  "Unit 3, 400 Quayside Row, Port Ashby, ON L9Z 4T2"]))),
    "quebec_tax_charged": ("2026-10", _NO_CHANGE, "FVL-2210", _replace_with(lambda tmp: _bill_bytes(
        tmp, "FVL-2210", layout="invoice", tax_lines=[], tax_label="HST 13%"))),
    "tax_overcharged": ("2026-10", _NO_CHANGE, "PPM-08667", _replace_with(lambda tmp: _bill_bytes(tmp, "PPM-08667",
                                                                                                  tax="58.50"))),
    "bank_only": ("2026-10", _NO_CHANGE, "OUTGOING WIRE FEE", _ledger_fix(lambda f: _book(f.entry, "Kestrel Commercial Bank"))),
    "bank_item_still_unbooked": ("2026-10", lambda source: (source / "GL_Oct2026.xlsx").write_bytes(_ledger_bytes(
        source, "GL_Oct2026.xlsx", _without_entry("JE-4220"))), "MONTHLY ACCOUNT FEE",
        lambda source, kept, result, finding, tmp: ([("GL_Oct2026 again.xlsx", (kept / "GL_Oct2026.xlsx").read_bytes())],
                                                    result.ledger_file)),
    "ledger_amount_differs": ("2026-09", _NO_CHANGE, "CDL-06120", _ledger_fix(lambda f: _book(
        f.entry, "Clearwater Diagnostics Lab"))),
    "entered_twice": ("2026-10", _NO_CHANGE, "QS-09010", _ledger_fix(lambda f: _book(f.entry, "QuickShip Courier"))),
    "invoice_not_in_ledger": ("2026-10", _NO_CHANGE, "AAH-05019", _ledger_fix(lambda f: _book(
        f.entry, "Atlas Animal Health Distribution"))),
    "booked_to_other_account": ("2026-10", _NO_CHANGE, "WSIB", _ledger_fix(lambda f: _book(f.entry, "WSIB"))),
}


@pytest.mark.parametrize("rule", sorted(CASES))
def test_the_file_the_table_names_clears_the_exception(rehearsed, tmp_path, rule):
    from monthend.fixes import FIXES, file_to_replace

    month, mutate, words, fix = CASES[rule]
    memory = tmp_path / "memory"
    shutil.copytree(rehearsed.before[month], memory)
    kept = rehearsed.sources[month]
    source = tmp_path / kept.name
    shutil.copytree(kept, source)
    if mutate is not None:
        mutate(source)
    settings = _settings(memory)
    result, _ = service.run_now(settings, source)
    raised = [f for f in result.findings if f.rule == rule and words in f.title]
    assert raised, f"{rule} is not raised: {sorted({f.rule for f in result.findings})}"
    chosen, replaces = fix(source, kept, result, raised[0], tmp_path)
    # The screen offers the same: to add, or to put the file in place of the one this case replaces.
    assert file_to_replace(raised[0], FIXES[rule], result.ledger_file, {row.name for row in result.inventory}) == replaces
    run_id, copy = service.add_files(settings, result, chosen, replaces=replaces, user="test")
    service.run_now(settings, copy, run_id=run_id)
    after = service.load_result(settings, result.clinic_key, result.month)
    assert raised[0].identity not in {f.identity for f in after.findings}, \
        [f.title for f in after.findings if f.rule == rule]


def test_every_fix_in_the_table_is_shown_to_clear_its_exception():
    from monthend.fixes import FIXES

    assert set(FIXES) == set(CASES)



def _correction(finding, memo: str = "", sign: int = 1, share: Decimal = Decimal(1)):
    """The suggested correcting entry, or a variant of it: another invoice's number, the other way round, a part."""
    lines = [(label, (credit if sign < 0 else debit) * share, (debit if sign < 0 else credit) * share)
             for label, debit, credit in finding.entry.lines]
    return finding.entry.model_copy(update={"memo": memo or finding.entry.memo, "lines": lines})


@pytest.mark.parametrize("case, clears", [
    ("the suggested entry", True),
    ("the suggested entry booked twice", True),
    ("an entry naming another of the vendor's invoices", False),
    ("an entry the wrong way round", False),
    ("the difference in two halves", False),
])
def test_a_keying_error_clears_in_its_own_month_only_on_one_exact_correction(processed, month, case, clears):
    before = month.result
    keyed = next(f for f in before.findings if f.rule == "ledger_amount_differs")
    payee = "Clearwater Diagnostics Lab"
    entries = {
        "the suggested entry": [keyed.entry],
        "the suggested entry booked twice": [keyed.entry, keyed.entry],
        "an entry naming another of the vendor's invoices": [_correction(keyed, memo="Correct CDL-06999 to the invoice amount")],
        "an entry the wrong way round": [_correction(keyed, sign=-1)],
        "the difference in two halves": [_correction(keyed, share=Decimal("0.5"))] * 2,
    }[case]

    def edit(sheet) -> None:
        for entry in entries:
            _book(entry, payee)(sheet)

    after = _added(month, [("Ledger exported again.xlsx", _ledger_bytes(processed.source, before.ledger_file, edit))],
                   replaces=before.ledger_file)
    rules = [f.rule for f in after.findings]
    assert (keyed.identity in {f.identity for f in after.findings}) is not clears
    assert "bridge_does_not_tie" not in rules
    booked = [f for f in after.findings if f.rule == "correction_booked"]
    if clears:
        [said] = booked
        assert "CDL-06120" in said.title and "into line with the invoice this month" in said.detail
        record = next(r for r in after.payables.records if r.number == "CDL-06120")
        assert any(note.startswith("Corrected to the invoice amount by ledger entry") for note in record.notes)
    else:
        assert not booked
    # Any entry that settles nothing is an exception of its own, so nothing booked goes unseen.
    unsettled = len(entries) - len(booked)
    assert rules.count("payables_reduced_without_document") == (unsettled if case != "an entry the wrong way round" else 0)
