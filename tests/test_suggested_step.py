"""A suggestion is labelled as one, and a status says what it does: never that the suggestion was carried out."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from monthend.outputs import write_outputs
from monthend.settings import get_settings

UI = Path(__file__).resolve().parent.parent / "app" / "ui.py"


def test_the_workbook_calls_it_a_suggested_step(september, tmp_path):
    import openpyxl

    book = openpyxl.load_workbook(str(write_outputs(september, tmp_path)["workbook"]))
    assert [cell.value for cell in book["Exceptions"][1]][5] == "Suggested step"
    notes = {row[6] for row in book["Vendor spend report"].iter_rows(values_only=True) if row[6]}
    new = [f for f in september.report.exceptions if f.status == "New" and f.suggestion]
    assert new
    # An item not yet looked at shows its suggestion on the report, marked as a suggestion.
    assert all(f"Suggested step: {f.suggestion}" in notes for f in new)
    assert ("Suggested step: If the contract price is in force, an accrual of 170.00 would bring the month to the "
            "contract cost. The difference may come on a later invoice.") in notes


def _screen(ui: str) -> None:
    """Runs inside the test browser: draw the exceptions screen for October."""
    import importlib.util

    import streamlit as st

    spec = importlib.util.spec_from_file_location("monthend_ui", ui)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    st.session_state.setdefault("month_choice", ("lakeshore-clinic", "2026-10"))
    module.exceptions_page()


def test_each_status_says_what_it_does(rehearsal, tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    copy = tmp_path / "workspace"
    shutil.copytree(rehearsal.settings.workspace, copy)
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(copy))
    at = AppTest.from_function(_screen, kwargs={"ui": str(UI)}, default_timeout=60).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    status = next(radio for radio in at.radio if radio.label == "Status")
    review = get_settings().review_months
    months = "1 month" if review == 1 else f"{review} months"
    assert list(status.proto.captions) == ["Still to fix: back every month",
                                           f"Leave as is: lower down, asked again in {months}",
                                           "With the vendor: back every month", "Dealt with: not carried forward"]
    limit = "A status changes no figure, books nothing, and does not carry out the suggested step."
    assert limit in status.help and f"asks to be confirmed again after {months}." in status.help
    assert any(limit in str(caption.value) for caption in at.caption)
    assert [alert.proto.title for alert in at.info] == ["Suggested step"]      # the exception on show
    shown = " ".join(str(element.value) for element in list(at.markdown) + list(at.caption) + list(at.info))
    assert "What to do" not in shown
