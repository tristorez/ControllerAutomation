"""Shared test fixtures.

The September files are the golden month: we know their right answers, so every change to
the tool is re-run against them. Readings are cached in a temporary workspace for the test
session, so the files are read once however many tests use them.
"""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest

from monthend.engine import run_month
from monthend.settings import get_settings

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER = REPO / "September_2026_Lakeshore"
SAVED_READINGS = Path(__file__).resolve().parent / "fixtures" / "readings"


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
