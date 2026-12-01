"""The AI reader under a busy or slow service, and what the report says about paperwork.

No real AI calls: a fake client stands in for the service.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

import monthend.readers.ai as ai_module
from monthend.cache import ReadingCache
from monthend.intake import Inventory, Item
from monthend.readers.ai import BUSY_RETRIES, AIReader
from monthend.readers.ladder import read_documents
from monthend.settings import get_settings

_REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def _busy(status: int = 429, retry_after: str | None = None):
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    response = httpx2.Response(status, headers=headers, request=_REQUEST)
    kind = anthropic.RateLimitError if status == 429 else anthropic.OverloadedError
    return kind("busy", response=response, body=None)


def _timeout():
    return anthropic.APITimeoutError(request=_REQUEST)


class _Answer(BaseModel):
    text: str


class _FakeClient:
    """Raises the given errors in turn, then answers."""

    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0
        self.messages = SimpleNamespace(parse=self._parse)

    def _parse(self, **_):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return SimpleNamespace(usage=SimpleNamespace(input_tokens=10, output_tokens=5), stop_reason="end_turn",
                               parsed_output=_Answer(text="read"))


@pytest.fixture
def ai_settings(tmp_path):
    return dataclasses.replace(get_settings(workspace=tmp_path, use_ai=False), use_ai=True)


@pytest.fixture
def quick_retries(monkeypatch):
    monkeypatch.setattr(ai_module, "FIRST_PAUSE_SECONDS", 0.01)


def _reader(settings, errors) -> tuple[AIReader, _FakeClient]:
    reader = AIReader(settings)
    client = _FakeClient(errors)
    reader._client = client
    return reader, client


def test_a_busy_service_is_asked_again_and_the_answer_used(ai_settings, quick_retries):
    reader, client = _reader(ai_settings, [_busy(429), _busy(529)])
    answer = reader._ask([{"type": "text", "text": "x"}], _Answer, "doc")
    assert answer is not None and answer.text == "read"
    assert client.calls == 3 and reader.failures == []


def test_a_busy_service_is_given_up_on_after_four_retries(ai_settings, quick_retries):
    reader, client = _reader(ai_settings, [_busy(529)] * (BUSY_RETRIES + 1))
    assert reader._ask([{"type": "text", "text": "x"}], _Answer, "doc") is None
    assert client.calls == BUSY_RETRIES + 1
    assert "still busy" in reader.failures[0]


def test_a_timeout_is_tried_once_more_only(ai_settings, quick_retries):
    reader, client = _reader(ai_settings, [_timeout(), _timeout(), _timeout()])
    assert reader._ask([{"type": "text", "text": "x"}], _Answer, "doc") is None
    assert client.calls == 2
    assert "could not be reached" in reader.failures[0]


def test_waiting_to_retry_stops_when_the_stage_time_is_up(ai_settings):
    # The service asks for a 10-second wait; the stage ends after 0.2 seconds.
    reader, client = _reader(ai_settings, [_busy(429, retry_after="10")] * 3)
    threading.Timer(0.2, reader.cancel).start()
    started = time.time()
    assert reader._ask([{"type": "text", "text": "x"}], _Answer, "doc") is None
    assert time.time() - started < 2.0 and client.calls == 1


def test_slow_ai_calls_do_not_hold_up_the_month(ai_settings, tmp_path, monkeypatch):
    settings = dataclasses.replace(ai_settings, ai_stage_seconds=0.3)
    monkeypatch.setattr(AIReader, "read_invoice", lambda self, *args, **kwargs: time.sleep(5))
    photo = Item(path=tmp_path / "photo.jpg", name="photo.jpg", sha="", kind="invoice", read_by="ocr:rapidocr")
    inventory = Inventory(source=tmp_path, items=[photo])
    started = time.time()
    readings = read_documents(inventory, settings, ReadingCache(tmp_path / "cache"))
    assert time.time() - started < 2.5
    assert any("within the time limit" in failure for failure in readings.ai_failures)
    # The abandoned call runs on a daemon thread, so it cannot keep the program from exiting.
    stragglers = [t for t in threading.enumerate() if t.name.startswith("ai-reading:")]
    assert stragglers and all(t.daemon for t in stragglers)


def test_report_says_what_part_of_the_spend_has_no_invoice(september):
    from monthend.outputs.report_pdf import _headline

    end = next(line for line in september.report.bridge if line.kind == "end")
    assert end.label == "Vendor spend on this report" and end.amount == Decimal("42240.34")
    assert "From 32 invoices on file: 40,965.34." in end.note
    assert "no invoice on file yet: 1,275.00 (QF Plumbing, ledger entry JE-4136)" in end.note
    headline = _headline(september)
    # The total is split, not added to: 40,965.34 + 1,275.00 = 42,240.34.
    assert ("42,240.34 before HST</b>: 40,965.34 from 32 invoices on file, and 1,275.00 booked in the ledger "
            "with no invoice yet (QF Plumbing)") in headline
