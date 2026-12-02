"""Dana's workbook as she lays it out, a month run again, and this computer's settings file.

The tracking workbook is filled in from Dana's own: a title merged across the top of a tab, or a
merged total line under her table, must neither stop the workbook nor hide an invoice. A month run
again from its own completed workbook is written again. Saving a setting keeps the file whole and
readable by its owner only, even when the save fails.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import openpyxl
import pytest

from monthend import service
from monthend.outputs import write_outputs
from monthend.outputs.workbook import write_workbook
from monthend.settings import AI_SWITCH, settings_file

SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"
TEMPLATE = SEPTEMBER / "Tracking_Workbook_Lakeshore.xlsx"


def _danas(tmp_path: Path, change) -> Path:
    """Dana's September workbook with one change made to it, saved as a new file."""
    book = openpyxl.load_workbook(str(TEMPLATE))
    change(book)
    path = tmp_path / "Tracking_Workbook_Lakeshore.xlsx"
    book.save(str(path))
    return path


def test_a_title_merged_above_danas_headings_does_not_lose_the_workbook(september, tmp_path):
    def title(book):
        rec = book["Bank rec"]
        rec.insert_rows(1)
        rec["A1"] = "Lakeshore: bank reconciliation"
        rec.merge_cells("A1:I1")

    month = september.model_copy(deep=True)
    month.template_path = str(_danas(tmp_path, title))
    written = write_outputs(month, tmp_path / "out")
    assert "errors" not in written and "workbook" in written
    rec = openpyxl.load_workbook(str(written["workbook"]))["Bank rec"]
    assert rec["A1"].value == "Lakeshore: bank reconciliation"          # her title stays above her headings
    assert [cell.value for cell in rec[2]][:3] == ["Account", "Bank date", "Bank description"]
    assert rec["A3"].value == month.accounts[0].title


def test_a_merged_total_line_in_danas_invoice_log_does_not_hide_an_invoice(september, tmp_path):
    def total_line(book):
        log = book["Invoice log"]
        log["A19"] = "Total for the month"
        log.merge_cells("A19:D19")

    path = write_workbook(september, _danas(tmp_path, total_line), tmp_path / "out")
    log = openpyxl.load_workbook(str(path))["Invoice log"]
    rows = range(2, 2 + len(september.payables.records))
    assert [log.cell(row=row, column=2).value for row in rows] == [record.vendor for record in september.payables.records]


def test_a_month_run_again_from_its_own_completed_workbook_is_written_again(september, tmp_path):
    first = write_workbook(september, TEMPLATE, tmp_path / "first")
    month = september.model_copy(deep=True)
    month.template_path = str(first)
    written = write_outputs(month, tmp_path / "again")
    assert "errors" not in written and "workbook" in written
    book = openpyxl.load_workbook(str(written["workbook"]))
    assert [name for name in book.sheetnames if name.startswith("Open payables")] == ["Open payables Aug 31",
                                                                                       "Open payables Sep 30"]
    august = book["Open payables Aug 31"]
    headings = [cell.value for cell in august[1]]
    assert headings.count("Payment entry") == 1                           # marked once, not twice
    paid = headings.index("Amount paid") + 1
    assert sum(1 for row in range(2, august.max_row + 1) if august.cell(row=row, column=paid).value is not None) == len(
        september.payables.opening_paid)


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps the file in the user's own folder; it has no such modes")
def test_the_ai_key_is_kept_where_only_this_user_can_read_it(tmp_path, monkeypatch):
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")      # saving sets the key for this run too: put back after the test
    path = settings_file()
    path.write_text("MONTHEND_USE_OCR=0\n", encoding="utf-8")          # made by hand, readable by others
    path.chmod(0o644)
    service.save_api_key("sk-ant-test-not-a-real-key")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text(encoding="utf-8").splitlines() == ["MONTHEND_USE_OCR=0", "ANTHROPIC_API_KEY=sk-ant-test-not-a-real-key"]


def test_a_setting_that_cannot_be_saved_loses_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path))
    path = settings_file()
    path.write_text("ANTHROPIC_API_KEY=sk-ant-test-not-a-real-key\nMONTHEND_USE_OCR=0\n", encoding="utf-8")
    opened = os.fdopen

    def disk_full(handle, *args, **kwargs):
        file = opened(handle, *args, **kwargs)

        def write(text):
            raise OSError(28, "No space left on device")

        file.write = write
        return file

    with monkeypatch.context() as patch:
        patch.setattr(os, "fdopen", disk_full)
        with pytest.raises(OSError):
            service.save_switch(AI_SWITCH, False)
    monkeypatch.delenv(AI_SWITCH, raising=False)
    assert path.read_text(encoding="utf-8") == "ANTHROPIC_API_KEY=sk-ant-test-not-a-real-key\nMONTHEND_USE_OCR=0\n"
    assert [p.name for p in tmp_path.iterdir()] == [".env"]                # nothing half-written left beside it
