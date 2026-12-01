"""Where the tool keeps things does not depend on where its folder is.

Its memory is a "Month-end close" folder in Documents and the AI key is in this computer's
settings folder, whichever copy of the tool is started. Earlier versions kept both inside the
tool's folder; the first start copies them across, once, and leaves the originals.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
from pathlib import Path

import pytest

from monthend import service, settings
from monthend.settings import get_settings

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER = REPO / "September_2026_Lakeshore"


@pytest.fixture()
def computer(tmp_path, monkeypatch):
    """A computer with nothing named: the tool's folder, Documents and the settings folder are all under tmp_path."""
    tool = tmp_path / "Downloads" / "ControllerAutomation"
    tool.mkdir(parents=True)
    monkeypatch.delenv("MONTHEND_WORKSPACE", raising=False)
    monkeypatch.delenv("MONTHEND_SETTINGS_FOLDER", raising=False)
    monkeypatch.setattr(settings, "documents_folder", lambda: tmp_path / "Documents")
    monkeypatch.setattr(settings, "settings_folder", lambda: tmp_path / "Settings" / "MonthEndTool")
    monkeypatch.setattr(settings, "OLD_MEMORY", tool / "workspace")
    monkeypatch.setattr(settings, "OLD_SETTINGS", tool / ".env")
    monkeypatch.chdir(tool)
    for name in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "MONTHEND_USE_AI"):
        monkeypatch.setenv(name, "")          # so that whatever a test loads is undone after it
        monkeypatch.delenv(name)
    return tool


def _old_memory(tool: Path) -> None:
    (tool / "workspace" / "clinics" / "lakeshore-clinic").mkdir(parents=True)
    (tool / "workspace" / "clinics" / "lakeshore-clinic" / "profile.json").write_text("{}", encoding="utf-8")
    (tool / "workspace" / "readings").mkdir()
    (tool / "workspace" / "readings" / "abc.ai-claude.json").write_text("{}", encoding="utf-8")


def test_the_tests_never_see_a_real_key_or_the_shells_reading_switches(tmp_path, monkeypatch):
    """Set up for the whole run in conftest.py: a key in a .env never reaches a test."""
    assert os.environ["ANTHROPIC_API_KEY"] == ""
    assert "MONTHEND_USE_AI" not in os.environ and "MONTHEND_USE_OCR" not in os.environ
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-looks-real\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    settings.load_env()
    assert os.environ["ANTHROPIC_API_KEY"] == ""
    found = get_settings()
    assert not found.api_key_present and not found.use_ai
    assert found.ai_enabled and found.ocr_enabled             # saved AI readings are still used


def test_the_memory_is_in_documents_whatever_folder_the_tool_is_in(computer, tmp_path):
    assert get_settings().workspace == tmp_path / "Documents" / "Month-end close"
    assert settings.settings_file() == tmp_path / "Settings" / "MonthEndTool" / ".env"


def test_an_earlier_versions_memory_is_copied_across_once(computer, tmp_path):
    _old_memory(computer)
    new = tmp_path / "Documents" / "Month-end close"
    assert get_settings().workspace == new
    assert (new / "clinics" / "lakeshore-clinic" / "profile.json").exists()
    assert (new / "readings" / "abc.ai-claude.json").exists()
    # The original stays, with a note saying where the memory went...
    assert (computer / "workspace" / "clinics" / "lakeshore-clinic" / "profile.json").exists()
    assert str(new) in (computer / "workspace" / settings.MOVED_NOTE).read_text(encoding="utf-8")
    assert not list(new.parent.glob("* (being copied*"))
    # ...so it is never copied again, not even into an emptied memory.
    shutil.rmtree(new)
    assert get_settings().workspace == new
    assert not new.exists() or not any(new.iterdir())


def test_a_memory_already_in_documents_is_never_overwritten(computer, tmp_path):
    _old_memory(computer)
    new = tmp_path / "Documents" / "Month-end close"
    (new / "clinics").mkdir(parents=True)
    (new / "clinics" / "note.txt").write_text("already here", encoding="utf-8")
    assert not settings.carry_over_memory(computer / "workspace", new)
    assert get_settings().workspace == new
    assert sorted(path.name for path in new.rglob("*")) == ["clinics", "note.txt"]


def test_if_the_memory_cannot_be_copied_the_earlier_one_stays_in_use(computer, monkeypatch, tmp_path):
    _old_memory(computer)

    def full_disk(*args, **kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(shutil, "copytree", full_disk)
    assert get_settings().workspace == computer / "workspace"
    assert not (computer / "workspace" / settings.MOVED_NOTE).exists()
    assert not list((tmp_path / "Documents").glob("*"))


def test_the_settings_file_is_carried_across_whole_and_the_old_one_kept(computer, tmp_path):
    old = "# saved by the Set up page\nANTHROPIC_API_KEY=sk-ant-old\nGEMINI_API_KEY=gm-test\n"
    (computer / ".env").write_text(old, encoding="utf-8")
    found = get_settings()
    new = tmp_path / "Settings" / "MonthEndTool" / ".env"
    assert new.read_text(encoding="utf-8") == old
    assert (computer / ".env").read_text(encoding="utf-8") == old
    assert found.api_key_present and os.environ["GEMINI_API_KEY"] == "gm-test"
    if os.name == "posix":
        assert new.stat().st_mode & 0o077 == 0              # only its owner can read it


def test_saving_the_key_keeps_every_other_line(computer, tmp_path):
    (computer / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-old\nGEMINI_API_KEY=gm-test\n", encoding="utf-8")
    path = service.save_api_key("sk-ant-new")
    assert path == tmp_path / "Settings" / "MonthEndTool" / ".env"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines == ["GEMINI_API_KEY=gm-test", "ANTHROPIC_API_KEY=sk-ant-new"]
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-new"
    service.save_api_key("sk-ant-newer")                    # saving again changes only the key's line
    assert path.read_text(encoding="utf-8").splitlines() == ["GEMINI_API_KEY=gm-test", "ANTHROPIC_API_KEY=sk-ant-newer"]
    assert "sk-ant-old" in (computer / ".env").read_text(encoding="utf-8")       # the old file is left alone
    service.save_setting("MONTHEND_USE_AI", "0")             # any other setting is kept the same way
    assert path.read_text(encoding="utf-8").splitlines() == [
        "GEMINI_API_KEY=gm-test", "ANTHROPIC_API_KEY=sk-ant-newer", "MONTHEND_USE_AI=0"]


def test_a_months_own_copy_is_found_after_the_memory_moves(tmp_path):
    first = tmp_path / "tool" / "workspace"
    copy = first / "runs" / "20261130-194529-91a340" / "inputs" / "September_2026_Lakeshore"
    copy.mkdir(parents=True)
    (copy / "GL.xlsx").write_bytes(b"ledger")
    moved = tmp_path / "Documents" / "Month-end close"
    shutil.copytree(first, moved)
    shutil.rmtree(first)
    now = get_settings(workspace=moved)
    expected = moved / "runs" / "20261130-194529-91a340" / "inputs" / "September_2026_Lakeshore"
    assert service.where_now(now, copy) == expected
    assert service.where_now(now, copy / "GL.xlsx") == expected / "GL.xlsx"
    # Saved on a Windows computer, opened on this one.
    saved_on_windows = r"C:\Users\dana\Downloads\tool\workspace\runs\20261130-194529-91a340\inputs\September_2026_Lakeshore"
    assert service.where_now(now, saved_on_windows) == expected
    # Files outside the memory are where they were saved, found or not.
    elsewhere = tmp_path / "Desktop" / "October"
    assert service.where_now(now, elsewhere) == elsewhere


def test_a_month_processed_from_a_folder_reads_the_tools_own_copy_and_survives_a_move(tmp_path, september, workspace):
    first = tmp_path / "tool" / "workspace"
    shutil.copytree(workspace / "readings", first / "readings")         # September's readings, so no file is read again
    before = dataclasses.replace(get_settings(workspace=first, use_ai=False), model="claude-opus-5-5")
    run_id, source = service.stash_folder(before, SEPTEMBER)
    assert source == first / "runs" / run_id / "inputs" / SEPTEMBER.name
    assert (source / "GL_Export_Sep2026.xlsx").read_bytes() == (SEPTEMBER / "GL_Export_Sep2026.xlsx").read_bytes()
    result, _ = service.run_now(before, source, run_id=run_id)
    assert result.month == "2026-09"

    moved = tmp_path / "Documents" / "Month-end close"
    shutil.move(str(first), str(moved))
    after = dataclasses.replace(before, workspace=moved)
    remembered = service.load_result(after, result.clinic_key, result.month)
    assert not Path(remembered.source).exists()               # the location saved with it is gone...
    assert service.source_path(after, remembered, "GL_Export_Sep2026.xlsx").is_relative_to(moved)
    again, _ = service.rerun(after, remembered)                # ...and the month can still be run again
    assert again.month == "2026-09" and Path(again.source).is_relative_to(moved)


def test_a_zip_given_by_its_location_is_copied_too(tmp_path):
    zipped = tmp_path / "October.zip"
    zipped.write_bytes(b"PK\x05\x06" + b"\x00" * 18)          # an empty zip
    workspace = tmp_path / "memory"
    run_id, source = service.stash_folder(get_settings(workspace=workspace), zipped)
    assert source == workspace / "runs" / run_id / "inputs" / "October.zip"
    assert source.read_bytes() == zipped.read_bytes()
