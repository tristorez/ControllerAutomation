"""An exception is To look at, Waiting or Accepted, and every decision needs an explanation.

The user's decision (2026-12-01): four statuses that changed no figure made the Exceptions page
confusing. Most exceptions are fixed by a file, so the choices are: fix it (a file), waiting on
someone, or accept as is, each with an explanation. The words earlier versions saved read as
today's, and the decisions log is only ever added to.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import shutil

import pytest

from monthend import service
from monthend.cli import main
from monthend.memory import Decision, FindingMemo, Snapshot, apply_decisions
from monthend.models import ACCEPTED, TO_LOOK_AT, WAITING, Finding
from monthend.outputs import write_outputs
from monthend.results import FileChange

EXPLAINED = "Asked the vendor on Oct 2."


def _finding(total: str = "122.04") -> Finding:
    return Finding(rule="likely_duplicate", family="invoices", identity="likely_duplicate:fresh-linen:FLS03561:FLS03567",
                   title="Fresh Linen Service: two identical invoices", facts={"total": total})


def _september(finding: Finding) -> Snapshot:
    memo = FindingMemo(identity=finding.identity, rule=finding.rule, title=finding.title, facts_hash=finding.facts_hash,
                       first_seen="2026-09", last_seen="2026-09")
    return Snapshot(clinic="Lakeshore Clinic", month="2026-09", made_at=dt.datetime(2026, 10, 5), findings=[memo])


def _decided(status: str, finding: Finding | None = None, **extra) -> dict[str, Decision]:
    finding = finding or _finding()
    decision = Decision(identity=finding.identity, status=status, note=EXPLAINED, facts_hash=finding.facts_hash,
                        at=dt.datetime(2026, 10, 5), month="2026-09", **extra)
    return {finding.identity: decision}


@pytest.fixture()
def own(rehearsal, tmp_path):
    """A copy of the two-month rehearsal, so what is saved here changes nothing for other tests."""
    copy = tmp_path / "workspace"
    shutil.copytree(rehearsal.settings.workspace, copy)
    return dataclasses.replace(rehearsal.settings, workspace=copy)


def test_an_exception_nobody_has_dealt_with_is_still_to_look_at_next_month():
    """Being on last month's list is not being dealt with. It used to come back as Open, off the list to look at."""
    october = _finding()
    apply_decisions([october], {}, _september(_finding()), "2026-10")
    assert (october.status, october.first_seen) == (TO_LOOK_AT, "2026-09")


def test_the_words_earlier_versions_saved_read_as_todays():
    for saved, now in [("Open", WAITING), ("Disputed", WAITING), ("Resolved", ACCEPTED), ("Accepted", ACCEPTED),
                       ("Waiting", WAITING)]:
        october = _finding()
        apply_decisions([october], _decided(saved), _september(_finding()), "2026-10")
        assert (october.status, october.note, october.back_because) == (now, EXPLAINED, ""), saved
    # A month's results saved by an earlier version read in today's words too.
    saved = {"New": TO_LOOK_AT, "Changed": TO_LOOK_AT, "Review due": TO_LOOK_AT, "Open": WAITING, "Disputed": WAITING,
             "Resolved": ACCEPTED}
    for word, now in saved.items():
        assert Finding.model_validate({**_finding().model_dump(), "status": word}).status == now


def test_a_decision_holds_until_its_figures_change():
    october = _finding(total="150.00")
    apply_decisions([october], _decided("Accepted"), _september(_finding()), "2026-10")
    assert october.status == TO_LOOK_AT
    assert october.back_because == "Accepted as is in September 2026; its figures have changed since."
    assert october.note == EXPLAINED                    # kept, to start the fresh look from


def test_an_accepted_item_is_not_asked_about_again_on_a_timer():
    october = _finding()
    apply_decisions([october], _decided("Accepted", review_by=dt.date(2026, 3, 31)), _september(_finding()), "2026-10")
    assert october.status == ACCEPTED


def test_in_october_only_what_was_decided_is_off_the_list_to_look_at(rehearsal):
    """Dana's two September notes come forward as Waiting, with their first month; everything else is to look at."""
    october = rehearsal.october
    decisions = service.memory_of(rehearsal.settings, october).decisions()
    for finding in october.report.exceptions:
        if finding.identity in decisions:
            assert finding.status == WAITING and finding.first_seen == "2026-09", finding.title
        else:
            assert finding.status == TO_LOOK_AT, finding.title
    assert any(f.identity in decisions for f in october.report.exceptions)
    assert any(f.first_seen == "2026-09" and f.identity not in decisions for f in october.report.exceptions)


def test_saving_needs_an_explanation_and_only_adds_to_the_log(own):
    result = service.load_result(own, "lakeshore-clinic", "2026-10")
    finding = next(f for f in result.report.exceptions if f.status == TO_LOOK_AT)
    log = own.workspace / "clinics" / "lakeshore-clinic" / "decisions.jsonl"
    before = log.read_bytes()
    with pytest.raises(ValueError, match="Write an explanation first"):
        service.save_review(own, result, finding.identity, WAITING, "  \n ")
    with pytest.raises(ValueError, match="Choose Waiting or Accepted"):
        service.save_review(own, result, finding.identity, "Ignored", EXPLAINED)
    assert log.read_bytes() == before
    assert service.save_review(own, result, finding.identity, "Disputed", EXPLAINED).status == WAITING
    after = log.read_bytes()
    assert after.startswith(before) and len(after) > len(before)


def test_the_command_line_takes_the_earlier_words_and_says_what_they_are_now(own, capsys):
    assert main(["note", "1", "--status", "Open", "--note", EXPLAINED, "--workspace", str(own.workspace), "--by", "t"]) == 0
    said = capsys.readouterr()
    assert "Open is now called Waiting" in said.err
    assert "Status: Waiting on someone" in said.out and f"Explanation: {EXPLAINED}" in said.out
    with pytest.raises(SystemExit):
        main(["note", "1", "--status", "Accepted", "--workspace", str(own.workspace)])
    assert "--note" in capsys.readouterr().err


def test_the_workbook_says_where_each_exception_stands_in_the_same_words(rehearsal, tmp_path):
    import openpyxl

    october = rehearsal.october.model_copy(update={"changes": [FileChange(
        at="2026-12-01 10:00", by="test", added=["Added later/statement.pdf"], replaced="bank_statements/statement.pdf",
        note="The full statement, from the bank's website.")]})
    book = openpyxl.load_workbook(str(write_outputs(october, tmp_path)["workbook"]))
    rows = list(book["Exceptions"].iter_rows(values_only=True))
    assert rows[0][8:10] == ("Status", "Controller's explanation")
    count, notes = len(october.report.exceptions), len(october.report.notes)
    assert {row[8] for row in rows[1:count + 1]} <= {"To look at", "Waiting on someone", "Accepted as is"}
    assert all(row[8] is None for row in rows[count + 1:count + notes + 1])     # a note for information has no status
    run_notes = " ".join(str(cell) for row in book["Run notes"].iter_rows(values_only=True) for cell in row if cell)
    assert "Explanation: The full statement, from the bank's website." in run_notes


def test_a_file_added_to_fix_an_exception_keeps_its_explanation(own):
    result = service.load_result(own, "lakeshore-clinic", "2026-09")
    if not service.where_now(own, result.source).exists():
        pytest.skip("September's files are not in this checkout")
    _, root = service.add_files(own, result, [("late-note.txt", b"A late cover note.")], user="test",
                                note="It came by email on Oct 3.")
    assert service.file_changes(root)[-1].note == "It came by email on Oct 3."


def _screen(ui: str, focus: str) -> None:
    """Runs inside the test browser: September's exceptions, with one of them on show."""
    import importlib.util

    import streamlit as st

    spec = importlib.util.spec_from_file_location("monthend_ui", ui)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    st.session_state.setdefault("month_choice", ("lakeshore-clinic", "2026-09"))
    st.session_state.setdefault("exceptions-focus", focus)
    module.exceptions_page()


def test_each_copy_of_a_duplicate_can_be_left_out_by_name(own, monkeypatch):
    """Leaving out took the exception's first document, whichever was on screen: each copy now has its own, named."""
    pytest.importorskip("streamlit")
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("MONTHEND_WORKSPACE", str(own.workspace))
    result = service.load_result(own, "lakeshore-clinic", "2026-09")
    duplicate = next(f for f in result.report.exceptions if f.rule == "likely_duplicate")
    ui = Path(__file__).resolve().parent.parent / "app" / "ui.py"
    at = AppTest.from_function(_screen, kwargs={"ui": str(ui), "focus": duplicate.identity}, default_timeout=60).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    choice = next(group for group in at.button_group if group.label == "What happens next?")
    assert choice.value is None                         # no file is known to clear a duplicate: she chooses
    choice.set_value("Fix it").run()
    labels = [expander.label.replace("\\", "") for expander in at.expander]
    for ref in duplicate.sources:
        assert f"Leave {Path(ref.file).name} out of the month" in labels
