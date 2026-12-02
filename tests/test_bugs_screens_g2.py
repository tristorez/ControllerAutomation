"""The screens, group 2: saving a decision brings the month up to date and nothing more (no AI call, no second
unpacked copy of a month given as a zip); and two exceptions that share an identity can each be opened.

Each test works on its own copy of a processed September.
"""

from __future__ import annotations

import dataclasses
import io
import shutil
import zipfile
from pathlib import Path

import pytest

from monthend import service
from monthend.results import MonthResult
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
    memory = tmp_path_factory.mktemp("screens-g2") / "memory"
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


def test_saving_decisions_on_a_month_given_as_a_zip_keeps_one_unpacked_copy(own):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for path in sorted(SEPTEMBER.rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(SEPTEMBER.parent).as_posix())
    run_id, source = service.stash_uploads(own, [("September.zip", buffer.getvalue())])
    result, _ = service.run_now(own, source, run_id=run_id)
    for finding in result.report.exceptions[:2]:
        service.save_review(own, result, finding.identity, "Waiting", "Asked the vendor.", user="test")
        result, _ = service.rerun(own, result)          # as the app does after each decision
    unpacked = [folder for folder in (own.workspace / "runs").glob("*/unpacked") if any(folder.iterdir())]
    assert len(unpacked) == 1
    shown = service.source_path(own, result, result.report.exceptions[0].sources[0].file)
    assert shown is not None and shown.exists()          # the month's documents still show beside its exceptions


def test_saving_a_decision_never_calls_the_ai_service(own, tmp_path, monkeypatch):
    """With a key and the AI reader on, a document with no saved AI reading was sent to the AI on every save."""
    import datetime as dt

    from make_october import Bill, scan, write_bill

    from monthend.readers import ai

    bill = tmp_path / "bill.pdf"
    write_bill(bill, Bill(vendor="QF Plumbing", number="QF-2291", date=dt.date(2026, 9, 9), account="6300",
                          lines=[("Emergency drain repair", 1, "1275.00", "1275.00")], tax="165.75"))
    scan([bill], tmp_path / "scan0042.pdf")              # a scan nobody has read by AI yet
    result = service.load_result(own, *MONTH)
    run_id, source = service.add_files(own, result, [("scan0042.pdf", (tmp_path / "scan0042.pdf").read_bytes())])
    result, _ = service.run_now(own, source, run_id=run_id)
    asked = []
    monkeypatch.setattr(ai.AIReader, "_ask", lambda self, *args, **kwargs: asked.append(args[2:3]) if self.enabled else None)
    with_key = dataclasses.replace(own, api_key_present=True, use_ai=True, ai_enabled=True)
    finding = result.report.exceptions[0]
    service.save_review(with_key, result, finding.identity, "Waiting", "Asked the vendor.", user="test")
    service.rerun(with_key, result)
    assert asked == []


def test_two_exceptions_with_one_identity_can_each_be_opened_and_next_moves_on(own):
    """Two identical bank fees on one day are two exceptions with one identity: Next stayed on the first."""
    path = own.workspace / "clinics" / "lakeshore-clinic" / "months" / "2026-09" / "result.json"
    result = MonthResult.model_validate_json(path.read_text(encoding="utf-8"))
    first = next(n for n, f in enumerate(result.report.exceptions) if f.rule == "bank_only")
    twin = result.report.exceptions[first].model_copy(deep=True)
    result.report.exceptions.insert(first + 1, twin)
    result.findings.append(twin)
    path.write_text(result.model_dump_json(), encoding="utf-8")

    def number(at: AppTest) -> str:
        return next(str(m.value) for m in at.markdown if str(m.value).startswith("**No. "))

    at = _open("exceptions_page", month_choice=MONTH, **{"exceptions-focus": twin.identity})
    assert number(at).startswith(f"**No. {first + 1}**")
    at.button(key="next").click().run()
    assert number(at).startswith(f"**No. {first + 2}**")          # the twin
    at.button(key="next").click().run()
    assert number(at).startswith(f"**No. {first + 3}**")          # and on past it
    at.button(key="previous").click().run()
    assert number(at).startswith(f"**No. {first + 2}**")
