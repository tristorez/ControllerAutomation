"""Shared test fixtures.

The September files are the golden month: we know their right answers, so every change to
the tool is re-run against them. Readings are cached in a temporary workspace for the test
session, so the files are read once however many tests use them.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from monthend.engine import run_month
from monthend.settings import get_settings

REPO = Path(__file__).resolve().parent.parent
SEPTEMBER = REPO / "September_2026_Lakeshore"


@pytest.fixture(scope="session")
def workspace(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("workspace")


@pytest.fixture(scope="session")
def settings(workspace):
    # Tests never call the AI service: they must pass with no key and no network.
    return get_settings(workspace=workspace, use_ai=False)


@pytest.fixture(scope="session")
def september(settings):
    if not SEPTEMBER.exists():
        pytest.skip("September files are not in this checkout")
    return run_month(SEPTEMBER, settings)
