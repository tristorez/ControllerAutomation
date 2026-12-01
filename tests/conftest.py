"""Shared test fixtures.

The September files are the golden month: we know their right answers, so every change to
the tool is re-run against them. Readings are cached in a temporary workspace for the test
session, so the files are read once however many tests use them.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_october import build_october  # noqa: E402

from monthend import service  # noqa: E402
from monthend.engine import remember_outputs, run_month  # noqa: E402
from monthend.outputs import write_outputs  # noqa: E402
from monthend.settings import get_settings  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER = REPO / "September_2026_Lakeshore"
SAVED_READINGS = Path(__file__).resolve().parent / "fixtures" / "readings"


def pytest_configure(config):
    """The tests never use, or copy into, the memory and settings of the computer they run on.

    Nor do they depend on the shell: no real AI key reaches them (a ``.env`` never overrides a
    value already set, even an empty one), so no test can call the AI service, and the
    reading switches are back at their defaults. A test that needs a key or a switch sets it.
    """
    hold = Path(tempfile.mkdtemp(prefix="monthend-tests-"))
    config._monthend_hold = hold
    os.environ["MONTHEND_WORKSPACE"] = str(hold / "memory")
    os.environ["MONTHEND_SETTINGS_FOLDER"] = str(hold / "settings")
    os.environ["ANTHROPIC_API_KEY"] = ""
    for switch in ("MONTHEND_USE_AI", "MONTHEND_USE_OCR", "MONTHEND_CURRENCY"):
        os.environ.pop(switch, None)


def pytest_unconfigure(config):
    shutil.rmtree(getattr(config, "_monthend_hold", ""), ignore_errors=True)


@pytest.fixture(scope="session")
def workspace(tmp_path_factory) -> Path:
    """A fresh workspace holding the AI reader's saved answers for September's scans, photos and contracts."""
    folder = tmp_path_factory.mktemp("workspace")
    shutil.copytree(SAVED_READINGS, folder / "readings")
    return folder


@pytest.fixture(scope="session")
def settings(workspace):
    # Tests never call the AI service: they must pass with no key and no network. The saved
    # readings are filed under this model's name, so the model is fixed here too.
    return dataclasses.replace(get_settings(workspace=workspace, use_ai=False), model="claude-opus-5-5")


@pytest.fixture(scope="session")
def september(settings):
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    return run_month(SEPTEMBER, settings)


@pytest.fixture(scope="session")
def figures(tmp_path_factory):
    """The made-up October's files, and the balances they were built to give."""
    folder = tmp_path_factory.mktemp("october")
    return folder, build_october(folder)


@pytest.fixture(scope="session")
def rehearsal(september, workspace, figures, tmp_path_factory):
    """September then the made-up October, in a workspace of their own so nothing here changes what other tests see.

    The session's saved readings are copied in (``september`` has been built by now, so they
    include the OCR of the scans), which makes this second September a matter of a second.
    """
    own = tmp_path_factory.mktemp("two-months")
    shutil.copytree(workspace / "readings", own / "readings")
    settings = dataclasses.replace(get_settings(workspace=own, use_ai=False), model="claude-opus-5-5")
    first = run_month(SEPTEMBER, settings)
    # Dana's two notes from her Oct 1 email, recorded against September's exceptions.
    medwaste = next(f for f in first.findings if f.rule == "above_contract")
    plumbing = next(f for f in first.findings if f.rule == "no_invoice_on_file")
    service.save_review(settings, first, medwaste.identity, "Open",
                        "Dana (Oct 1 email): the rep said prices went up and she agreed. No signed amendment yet.", user="test")
    service.save_review(settings, first, plumbing.identity, "Open", "Dana (Oct 1 email): invoice to follow.", user="test")
    # September's completed workbook and report are kept, as they are after any real run.
    remember_outputs(settings, first, write_outputs(first, own / "september-outputs"))
    folder, _ = figures
    second = run_month(folder, settings)
    remember_outputs(settings, second, write_outputs(second, own / "october-outputs"))
    return SimpleNamespace(settings=settings, september=first, october=second)
