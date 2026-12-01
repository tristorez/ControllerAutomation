"""Every reading done by a machine-learning model can be switched off in settings.

Two switches: the AI reader (MONTHEND_USE_AI) and local OCR (MONTHEND_USE_OCR). Switched off,
each is not used at all: no document is sent to the AI service and no AI reading saved on an
earlier run is used; no scan or photo is read on this computer and no saved OCR reading is used.
"""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest

from monthend.cache import ReadingCache, file_hash
from monthend.engine import _SecondReader
from monthend.intake import Item, read_words, take_inventory
from monthend.readers import ocr
from monthend.readers.ai import AIReader
from monthend.readers.ladder import read_documents
from monthend.settings import get_settings

SEPTEMBER = Path(__file__).resolve().parent.parent / "September_2026_Lakeshore"
needs_ocr = pytest.mark.skipif(ocr.default_engine() is None, reason="no local OCR engine is installed")


@pytest.mark.parametrize("value", ["0", "off", "false", "No"])
def test_the_settings_switch_each_reader_off(monkeypatch, tmp_path, value):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("MONTHEND_USE_AI", value)
    monkeypatch.setenv("MONTHEND_USE_OCR", value)
    settings = get_settings(workspace=tmp_path)
    assert settings.api_key_present and not settings.ai_enabled and not settings.use_ai and not settings.ocr_enabled
    assert not AIReader(settings).enabled
    # Asking for AI calls in code does not override the setting.
    assert not get_settings(workspace=tmp_path, use_ai=True).use_ai


def test_both_readers_are_on_unless_switched_off(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.delenv("MONTHEND_USE_AI", raising=False)
    monkeypatch.delenv("MONTHEND_USE_OCR", raising=False)
    settings = get_settings(workspace=tmp_path)
    assert settings.ai_enabled and settings.use_ai and settings.ocr_enabled
    # The narrower switch the tests use: no calls, but saved AI readings still count.
    narrow = get_settings(workspace=tmp_path, use_ai=False)
    assert narrow.ai_enabled and not narrow.use_ai


def test_with_ocr_switched_off_no_scan_is_read_on_this_computer(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("OCR ran although it is switched off")

    monkeypatch.setattr(ocr, "ocr_file", refuse)
    monkeypatch.setattr(ocr, "ocr_pdf_pages", refuse)
    path = SEPTEMBER / "invoices" / "scan0017.pdf"
    how, pages, problem = read_words(path, file_hash(path), ReadingCache(tmp_path / "cache"), use_ocr=False)
    assert (how, pages) == ("", []) and "switched off in settings" in problem

    month = tmp_path / "month" / "invoices"
    month.mkdir(parents=True)
    for name in ("IMG_2387.jpg", "CleanSlate_CS-05290.pdf"):
        shutil.copy(SEPTEMBER / "invoices" / name, month / name)
    items = {item.name: item for item in take_inventory(month.parent, ReadingCache(tmp_path / "cache"), use_ocr=False).items}
    assert items["invoices/CleanSlate_CS-05290.pdf"].read_by == "text"         # typed text is still read exactly
    photo = items["invoices/IMG_2387.jpg"]
    assert photo.read_by == "" and photo.kind == "invoice" and "switched off in settings" in photo.note


@needs_ocr
def test_a_saved_ocr_reading_is_not_used_when_ocr_is_switched_off(tmp_path):
    path = SEPTEMBER / "invoices" / "scan0013.pdf"
    cache = ReadingCache(tmp_path / "cache")
    assert read_words(path, file_hash(path), cache)[0].startswith("ocr:")       # read and saved once
    assert read_words(path, file_hash(path), cache, use_ocr=False)[:2] == ("", [])


@needs_ocr
def test_with_the_ai_reader_switched_off_a_saved_ai_reading_is_not_used(settings, tmp_path):
    """The sticky-note invoice has an AI reading saved with the tests. Switched off, it is left out, and the note says why."""
    month = tmp_path / "month" / "invoices"
    month.mkdir(parents=True)
    shutil.copy(SEPTEMBER / "invoices" / "IMG_2387.jpg", month / "IMG_2387.jpg")
    cache = ReadingCache(settings.workspace / "readings")
    inventory = take_inventory(month.parent, cache)

    on = read_documents(inventory, settings, cache)
    assert on.ai_from_cache == 1 and on.documents[0].reader.endswith("+ai") and not on.single_readings

    off = read_documents(inventory, dataclasses.replace(settings, ai_enabled=False), cache)
    assert off.ai_from_cache == 0 and off.ai_calls == 0 and off.single_readings == ["invoices/IMG_2387.jpg"]
    document = off.documents[0]
    assert not document.reader.endswith("+ai") and "switched off in settings" in document.reading_note


def test_with_the_ai_reader_switched_off_a_statement_gets_no_ai_reading(settings, tmp_path):
    path = SEPTEMBER / "bank_statements" / "Kestrel_Payroll_100-4471-890_Sep2026_scanned.pdf"
    cache = ReadingCache(tmp_path / "cache")
    item = Item(path=path, name=path.name, sha=file_hash(path), kind="statement", read_by="ocr:rapidocr")
    cache.put(item.sha, f"ai-statement-{settings.model}", "3", {"file": path.name, "reader": "ai"})
    reader = _SecondReader(dataclasses.replace(settings, ai_enabled=False), cache)
    assert reader.read(item, 2026) is None and reader.from_saved == 0


# --------------------------------------------------------------------------- the switches on the Set up page


def _set_up(ui: str) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("monthend_ui", ui)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.setup_page()


@pytest.mark.parametrize("box, name, field", [("ai-switch", "MONTHEND_USE_AI", "ai_enabled"),
                                              ("ocr-switch", "MONTHEND_USE_OCR", "ocr_enabled")])
def test_a_switch_on_set_up_is_kept_for_every_run(tmp_path, monkeypatch, box, name, field):
    """Switched off on the Set up page, a reader stays off for every run until switched on again there."""
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    from monthend import service
    from monthend.settings import settings_file

    # A settings file of this test's own: what the switch writes must not reach any other test.
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path / "settings"))
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "memory"))
    monkeypatch.setenv(name, "1")
    ui = Path(__file__).resolve().parent.parent / "app" / "ui.py"
    at = AppTest.from_function(_set_up, kwargs={"ui": str(ui)}, default_timeout=60).run()
    assert at.toggle(key=box).value is True

    at.toggle(key=box).set_value(False).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert f"{name}=0" in settings_file().read_text(encoding="utf-8").splitlines()
    assert getattr(get_settings(), field) is False
    off = next(check for check in service.environment(get_settings())
               if check.label == ("AI reader" if field == "ai_enabled" else "Local OCR in use"))
    assert "switched off in settings" in off.value and not off.needed

    # A fresh page (a new session, or the next day) shows it still off.
    again = AppTest.from_function(_set_up, kwargs={"ui": str(ui)}, default_timeout=60).run()
    assert again.toggle(key=box).value is False
    again.toggle(key=box).set_value(True).run()
    assert getattr(get_settings(), field) is True


def test_with_both_switched_off_set_up_says_scans_are_not_read(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(tmp_path / "settings"))
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "memory"))
    monkeypatch.setenv("MONTHEND_USE_AI", "0")
    monkeypatch.setenv("MONTHEND_USE_OCR", "0")
    ui = Path(__file__).resolve().parent.parent / "app" / "ui.py"
    at = AppTest.from_function(_set_up, kwargs={"ui": str(ui)}, default_timeout=60).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("not read at all" in warning.value for warning in at.warning)

