"""Starting the tool, from a controller's side: a newer copy while a month runs, a start closed part
way, a lock left behind; and the client's PDFs, which must stop the build at a line they cannot show.

As in ``test_launcher.py``, the settings folder, the memory and the home folder are temporary ones,
and nothing that would make a shortcut, an app, a browser tab or a real install is run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from monthend import launcher

REPO = Path(launcher.__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import mdpdf  # noqa: E402


@pytest.fixture
def state(tmp_path, monkeypatch) -> Path:
    """A fresh settings folder, memory and home folder for one test; no shortcut or app is ever made."""
    folder = tmp_path / "settings"
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(folder))
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "memory"))
    monkeypatch.setenv("MONTHEND_NO_BROWSER", "1")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setattr(launcher, "make_shortcuts", lambda stub, out: [])
    folder.mkdir()
    return folder


def a_tool(folder: Path, version: str = "1") -> Path:
    """A small stand-in for the tool's folder."""
    (folder / "monthend").mkdir(parents=True)
    (folder / "monthend" / "engine.py").write_text(f"VERSION = {version!r}\n")
    (folder / "uv.lock").write_text(f"lock {version}\n")
    (folder / "pyproject.toml").write_text("[project]\nname = 'monthend'\n")
    (folder / launcher.START_NAME).write_text("start\n")
    return folder


class Said:
    """What a start said."""

    def __init__(self):
        self.lines: list[str] = []
        self.out = launcher.Output(quiet=True)
        self.out.say = self.lines.append
        self.out.detail = self.lines.append
        self.out.note = lambda text: None

    def text(self) -> str:
        return "\n".join(self.lines)


def stand_in(monkeypatch) -> dict:
    """Stand in for the packages, the browser, starting and closing the tool; record what a start did."""
    did: dict = {"launched": 0, "stopped": [], "opened": []}
    monkeypatch.setattr(launcher, "carry_over_earlier_version", lambda download, out: None)
    monkeypatch.setattr(launcher, "open_browser", lambda url, out: did["opened"].append(url))
    monkeypatch.setattr(launcher, "ensure_packages", lambda uv, root, out: {"ocr": True})
    monkeypatch.setattr(launcher, "stop_tool", lambda info=None: did["stopped"].append(dict(info or {})) or True)

    def launch(uv, root, out, record):
        did["launched"] += 1
        return {"pid": 1, "port": 8501, "url": "http://127.0.0.1:8501"}

    monkeypatch.setattr(launcher, "launch", launch)
    return did


@pytest.fixture
def bystander():
    """A program that is running; it stands in for the tool's own process."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    yield process
    process.kill()
    process.wait()


# --------------------------------------------------------------------------- a newer copy while a month runs


def test_a_newer_copy_started_while_a_month_runs_is_what_the_icon_starts_next(state, tmp_path, monkeypatch):
    stand_in(monkeypatch)
    older = launcher.install(a_tool(tmp_path / "old" / "Tool files", "1"), Said().out)
    launcher.write_stub(older)
    download = a_tool(tmp_path / "new" / "Tool files", "2")
    monkeypatch.setattr(launcher, "TOOL_ROOT", download)
    monkeypatch.setattr(launcher, "running_tool", lambda: {"fingerprint": launcher.fingerprint(older), "pid": 1,
                                                           "url": "http://127.0.0.1:8501", "root": str(older)})
    monkeypatch.setattr(launcher, "month_in_progress", lambda memory: True)
    said = Said()
    assert launcher._start("uv", True, said.out) == launcher.EXIT_OK
    assert "used the next time the tool starts" in said.text()
    newer = launcher.installs_folder() / launcher.fingerprint(download)
    stub =(state / launcher.START_NAME).read_bytes().decode("utf-8", errors="replace")
    assert newer.name in stub and older.name not in stub, "the icon still starts the older copy"


def test_starting_an_older_copy_does_not_delete_the_newer_one_the_icon_starts(state, tmp_path, monkeypatch):
    stand_in(monkeypatch)
    monkeypatch.setattr(launcher, "refresh_shortcuts", lambda root, out: None)
    older = launcher.install(a_tool(tmp_path / "old" / "Tool files", "1"), Said().out)
    newer = launcher.install(a_tool(tmp_path / "new" / "Tool files", "2"), Said().out)
    launcher.write_stub(newer)
    monkeypatch.setattr(launcher, "TOOL_ROOT", older)
    monkeypatch.setattr(launcher, "running_tool", lambda: None)
    launcher._start("uv", False, Said().out)
    assert newer.is_dir(), "the copy the icon starts was deleted"


def test_an_earlier_copy_is_still_tidied_away_once_the_icon_starts_the_newer_one(state, tmp_path, monkeypatch):
    stand_in(monkeypatch)
    older = launcher.install(a_tool(tmp_path / "old" / "Tool files", "1"), Said().out)
    newer = launcher.install(a_tool(tmp_path / "new" / "Tool files", "2"), Said().out)
    launcher.write_stub(newer)
    monkeypatch.setattr(launcher, "TOOL_ROOT", newer)
    monkeypatch.setattr(launcher, "running_tool", lambda: None)
    launcher._start("uv", False, Said().out)
    assert newer.is_dir() and not older.exists()


# --------------------------------------------------------------------------- a tool that does not answer yet


def a_note_naming(process, root: Path) -> None:
    """running.json as ``serve`` writes it, about this process: it is the tool (number and start time)."""
    launcher.write_json(launcher.running_file(), {
        "pid": process.pid, "process_started": launcher.process_started(process.pid), "port": 1,
        "url": "http://127.0.0.1:1", "root": str(root), "fingerprint": launcher.fingerprint(root)})


def test_a_tool_still_starting_is_waited_for_not_started_a_second_time(state, tmp_path, bystander, monkeypatch):
    """Dana closed the start window while the tool was starting, and double-clicked again."""
    did = stand_in(monkeypatch)
    root = a_tool(tmp_path / "tool")
    monkeypatch.setattr(launcher, "TOOL_ROOT", root)
    a_note_naming(bystander, root)
    assert launcher.is_the_tool(launcher.read_json(launcher.running_file()))
    calls = []
    monkeypatch.setattr(launcher, "answers", lambda port: calls.append(port) or len(calls) > 2)
    assert launcher._start("uv", False, Said().out) == launcher.EXIT_OK
    assert did["launched"] == 0 and not did["stopped"], "a second tool was started beside the first"
    assert did["opened"] == ["http://127.0.0.1:1"]
    assert launcher.running_file().exists(), "the running tool's note was forgotten"


def test_a_tool_that_never_answers_is_closed_before_another_is_started(state, tmp_path, bystander, monkeypatch):
    did = stand_in(monkeypatch)
    root = a_tool(tmp_path / "tool")
    monkeypatch.setattr(launcher, "TOOL_ROOT", root)
    monkeypatch.setattr(launcher, "SERVER_WAIT_SECONDS", 1)
    monkeypatch.setattr(launcher, "answers", lambda port: False)
    a_note_naming(bystander, root)
    order = []
    monkeypatch.setattr(launcher, "stop_tool", lambda info=None: order.append("stopped") or True)
    monkeypatch.setattr(launcher, "launch", lambda uv, root, out, record: order.append("launched") or
                        {"pid": 2, "port": 8502, "url": "http://127.0.0.1:8502"})
    launcher._start("uv", False, Said().out)
    assert order == ["stopped", "launched"], "the silent tool was left running beside a new one"


# --------------------------------------------------------------------------- one start at a time


def test_a_start_closed_part_way_does_not_hold_up_the_next_one(state, bystander):
    """Its lock names a process number that, since, another program has (Windows reuses them quickly)."""
    launcher.lock_file().write_text(json.dumps({"pid": bystander.pid, "at": time.time() - 60}))
    with launcher.StartLock() as mine:
        assert mine, "every start would wait, then say the tool did not start, for half an hour"


def test_a_second_start_waits_while_the_first_runs_and_not_after_its_window_is_closed(state):
    holder = subprocess.Popen(
        [sys.executable, "-c", "import sys, time\nfrom monthend import launcher\n"
         "with launcher.StartLock() as mine:\n    print(mine, flush=True)\n    time.sleep(60)\n"],
        stdout=subprocess.PIPE, text=True, env=dict(os.environ, PYTHONPATH=str(REPO)))
    try:
        assert holder.stdout.readline().strip() == "True"
        with launcher.StartLock() as mine:
            assert not mine, "two starts at once"
    finally:
        holder.kill()                      # as when the start window is closed: no clean exit
        holder.wait()
    deadline = time.time() + 10            # Windows lets go of a dead process's locks soon, not at once
    while True:
        with launcher.StartLock() as mine:
            if mine or time.time() > deadline:
                break
        time.sleep(0.2)
    assert mine, "the lock of a start that was closed holds up the next one"


# --------------------------------------------------------------------------- the client's PDFs


@pytest.mark.parametrize("markdown,line", [
    ("# Title\n\nText with ***both*** here.\n", 3),
    ("# Title\n\nA **bold *and** italic* mix.\n", 3),
    ("# Title\n\n| Vendor | Note |\n|---|---|\n| MedWaste | **over *the** price* |\n", 5),
    ("# Title\n\nSigned: ______\n", 3),
])
def test_a_document_the_pdf_cannot_show_stops_the_build_naming_its_line(markdown, line, tmp_path):
    with pytest.raises(mdpdf.CannotRender, match=rf"^docs/ASSUMPTIONS\.md line {line}: "):
        mdpdf.make_pdf(markdown, "docs/ASSUMPTIONS.md", tmp_path / "out.pdf")
