"""Starting the tool, as a controller does it: double-clicking, twice; closing the tab and coming
back; a newer copy while an older one is open; no internet, a company filter, a full disk, a
folder that cannot be written to; a broken install. And the handover zips that carry it.

Spawning the tool, its answers and the browser are stood in for, except in one test that starts
and stops the real tool. The settings folder is a temporary one (``conftest.py``).
"""

from __future__ import annotations

import io
import json
import os
import re
import socket
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from pathlib import Path

import pytest

from monthend import launcher

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import package  # noqa: E402


@pytest.fixture
def state(tmp_path, monkeypatch) -> Path:
    """A fresh settings folder for the tool, and a fresh memory, for one test."""
    folder = tmp_path / "settings"
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(folder))
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "memory"))
    monkeypatch.setenv("MONTHEND_NO_BROWSER", "1")
    folder.mkdir()
    return folder


def a_tool(folder: Path, version: str = "1") -> Path:
    """A small stand-in for the tool's folder."""
    (folder / "monthend").mkdir(parents=True)
    (folder / "monthend" / "engine.py").write_text(f"VERSION = {version!r}\n")
    (folder / "app").mkdir()
    (folder / "app" / "ui.py").write_text("print('ui')\n")
    (folder / "uv.lock").write_text(f"lock {version}\n")
    (folder / "pyproject.toml").write_text("[project]\nname = 'monthend'\n")
    (folder / launcher.START_NAME).write_text("start\n")
    return folder


class Said:
    """What a start said, and whether it stopped."""

    def __init__(self):
        self.lines: list[str] = []
        self.out = launcher.Output(quiet=True)
        self.out.say = self.lines.append
        self.out.detail = self.lines.append
        self.out.note = lambda text: None

    def text(self) -> str:
        return "\n".join(self.lines)


# --------------------------------------------------------------------------- which version, installed where


def test_the_same_files_are_the_same_version_wherever_they_are(tmp_path):
    one = a_tool(tmp_path / "Downloads" / "Month-end tool")
    two = a_tool(tmp_path / "Desktop" / "copy of it")
    assert launcher.fingerprint(one) == launcher.fingerprint(two)
    (two / "uv").mkdir()
    (two / "uv" / "uv").write_bytes(b"a large program")
    assert launcher.fingerprint(one) == launcher.fingerprint(two), "the bundled uv is not part of the version"
    (two / "monthend" / "engine.py").write_text("VERSION = '2'\n")
    assert launcher.fingerprint(one) != launcher.fingerprint(two)


def test_the_tool_installs_itself_once_and_leaves_the_download_out_of_it(state, tmp_path):
    download = a_tool(tmp_path / "Downloads" / "Month-end tool for Mac" / "Tool files")
    (download / ".venv").mkdir()
    (download / ".venv" / "big").write_text("x")
    (download / "monthend" / "__pycache__").mkdir()
    (download / "monthend" / "__pycache__" / "engine.cpython-313.pyc").write_bytes(b"x")
    (download / ".env").write_text("ANTHROPIC_API_KEY=not-copied")
    said = Said()
    installed = launcher.install(download, said.out)
    assert installed.parent == state / "app"
    assert launcher.is_installed_copy(installed)
    assert (installed / "monthend" / "engine.py").is_file()
    assert not (installed / ".venv").exists() and not (installed / "monthend" / "__pycache__").exists()
    assert not (installed / ".env").exists()
    assert "Installing" in said.text()
    again = Said()
    assert launcher.install(download, again.out) == installed
    assert not again.lines, "a version already installed is not copied again"


def test_a_download_unzipped_over_an_earlier_version_keeps_its_months(state, tmp_path, monkeypatch):
    """Before the memory moved to Documents, it was a workspace folder beside the Start file."""
    folder = tmp_path / "Month-end tool"
    download = a_tool(folder / "Tool files")
    (folder / "workspace" / "clinics" / "lakeshore").mkdir(parents=True)
    (folder / "workspace" / "clinics" / "lakeshore" / "2026-09.json").write_text("{}")
    documents = tmp_path / "Documents" / "Month-end close"
    monkeypatch.delenv("MONTHEND_WORKSPACE")
    monkeypatch.setattr(launcher.places, "default_workspace", lambda: documents)
    said = Said()
    launcher.carry_over_earlier_version(download, said.out)
    assert (documents / "clinics" / "lakeshore" / "2026-09.json").is_file()
    assert (folder / "workspace" / "MOVED.txt").is_file() and "moved to" in said.text()


def test_an_unrelated_folder_beside_the_download_is_not_taken_as_the_tools_memory(state, tmp_path, monkeypatch):
    """Unzipped into a folder that has a workspace and a .env of someone else's: neither is the tool's."""
    folder = tmp_path / "Projects"
    download = a_tool(folder / "Tool files")
    (folder / "workspace").mkdir()
    (folder / "workspace" / "budget.xlsx").write_text("someone else's")
    (folder / ".env").write_text("DATABASE_URL=postgres://elsewhere\n")
    documents = tmp_path / "Documents" / "Month-end close"
    settings_file = tmp_path / "settings-file" / ".env"
    monkeypatch.delenv("MONTHEND_WORKSPACE")
    monkeypatch.delenv("MONTHEND_SETTINGS_FOLDER")
    monkeypatch.setattr(launcher.places, "default_workspace", lambda: documents)
    monkeypatch.setattr(launcher.places, "settings_file", lambda: settings_file)
    launcher.carry_over_earlier_version(download, Said().out)
    assert not documents.exists() and not (folder / "workspace" / "MOVED.txt").exists()
    assert not settings_file.exists()
    (folder / ".env").write_text("ANTHROPIC_API_KEY=sk-test\n")
    launcher.carry_over_earlier_version(download, Said().out)
    assert settings_file.read_text() == "ANTHROPIC_API_KEY=sk-test\n", "the tool's own settings file is carried over"


def test_the_tidy_up_removes_only_the_tools_own_installs(state, monkeypatch):
    """The settings folder can be named by MONTHEND_SETTINGS_FOLDER, and so hold an app folder of someone else's."""
    app = launcher.installs_folder()
    (app / "Dana's own folder").mkdir(parents=True)
    (app / "Dana's own folder" / "notes.txt").write_text("not the tool's")
    (app / "0123456789ab").mkdir()
    (app / "0123456789ab" / ".installed").write_text("an earlier version")
    (app / "aaaaaaaaaaaa").mkdir()
    (app / "aaaaaaaaaaaa" / "notes.txt").write_text("named like a version, but not installed by the tool")
    (app / "0123456789ab.partial-999999999").mkdir()
    (app / f"bbbbbbbbbbbb.partial-{os.getpid()}").mkdir()
    keep = app / "fedcba987654"
    keep.mkdir()
    launcher.tidy_installs(keep, Said().out)
    assert sorted(p.name for p in app.iterdir()) == sorted(
        ["Dana's own folder", "aaaaaaaaaaaa", f"bbbbbbbbbbbb.partial-{os.getpid()}", "fedcba987654"])


def test_an_interrupted_install_is_not_used(state, tmp_path):
    download = a_tool(tmp_path / "Tool files")
    target = state / "app" / launcher.fingerprint(download)
    target.mkdir(parents=True)
    (target / "half").write_text("an install that stopped part way: no .installed mark")
    installed = launcher.install(download, Said().out)
    assert (installed / ".installed").is_file() and not (installed / "half").exists()


# --------------------------------------------------------------------------- one tool at a time


def test_a_second_double_click_waits_for_the_first(state):
    with launcher.StartLock() as first:
        assert first
        with launcher.StartLock() as second:
            assert not second, "the first start is still going (this process is alive)"
    with launcher.StartLock() as later:
        assert later, "once the first start is done, the next one goes ahead"


def test_a_start_that_crashed_does_not_block_the_next(state):
    launcher.lock_file().write_text(json.dumps({"pid": 999_999_999, "at": time.time()}))
    with launcher.StartLock() as mine:
        assert mine


def stub_start(monkeypatch, running=None, busy=False):
    """Stand in for everything a start does to the computer; record what it did."""
    did: dict = {"opened": [], "stopped": [], "launched": 0, "packages": 0}
    monkeypatch.setattr(launcher, "running_tool", lambda: running)
    monkeypatch.setattr(launcher, "month_in_progress", lambda memory: busy)
    monkeypatch.setattr(launcher, "stop_tool", lambda info=None: did["stopped"].append(info) or True)
    monkeypatch.setattr(launcher, "open_browser", lambda url, out: did["opened"].append(url))
    monkeypatch.setattr(launcher, "refresh_shortcuts", lambda root, out: None)

    def packages(uv, root, out):
        did["packages"] += 1
        return {"ocr": True}

    def launch(uv, root, out, record):
        did["launched"] += 1
        return {"pid": 1, "port": 8501, "url": "http://127.0.0.1:8501"}

    monkeypatch.setattr(launcher, "ensure_packages", packages)
    monkeypatch.setattr(launcher, "launch", launch)
    return did


def test_starting_again_when_it_is_open_only_shows_it(state, monkeypatch):
    version = launcher.fingerprint(launcher.TOOL_ROOT)
    did = stub_start(monkeypatch, running={"fingerprint": version, "url": "http://127.0.0.1:8501", "pid": 1})
    said = Said()
    assert launcher._start("uv", False, said.out) == launcher.EXIT_OK
    assert did["opened"] == ["http://127.0.0.1:8501"]
    assert did["launched"] == 0 and did["packages"] == 0 and not did["stopped"]
    assert "already open" in said.text()


def test_a_newer_copy_closes_the_older_one_when_nothing_is_processing(state, monkeypatch):
    did = stub_start(monkeypatch, running={"fingerprint": "older", "url": "http://127.0.0.1:8501", "pid": 1})
    assert launcher._start("uv", False, Said().out) == launcher.EXIT_OK
    assert len(did["stopped"]) == 1 and did["launched"] == 1


def test_a_newer_copy_leaves_the_older_one_open_while_it_processes_a_month(state, monkeypatch):
    did = stub_start(monkeypatch, running={"fingerprint": "older", "url": "http://127.0.0.1:8501", "pid": 1},
                     busy=True)
    said = Said()
    assert launcher._start("uv", False, said.out) == launcher.EXIT_OK
    assert not did["stopped"] and did["launched"] == 0
    assert did["opened"] == ["http://127.0.0.1:8501"]
    assert "processing a month" in said.text()


@pytest.fixture
def bystander():
    """Another program on the computer, holding a process number a crashed tool once had."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    yield process
    process.kill()
    process.wait()


def test_stop_never_ends_a_program_that_is_not_the_tool(state, bystander):
    notes = [
        {"pid": bystander.pid, "port": 1, "url": "http://127.0.0.1:1"},              # a note from before start times
        {"pid": bystander.pid, "port": 1, "url": "http://127.0.0.1:1",
         "process_started": "Mon Jan  5 09:00:00 2026" if sys.platform != "win32" else "1"},
    ]
    for note in notes:
        launcher.write_json(launcher.running_file(), note)
        assert launcher.running_tool() is None
        assert launcher.stop_tool() is False
        time.sleep(0.3)
        assert bystander.poll() is None, "the other program was ended"
        assert not launcher.running_file().exists(), "the stale note is forgotten"


def test_a_process_is_known_by_its_number_and_when_it_started(bystander):
    started = launcher.process_started(bystander.pid)
    assert started, "the system says when a process started"
    assert launcher.is_the_tool({"pid": bystander.pid, "port": 1, "process_started": started})
    assert not launcher.is_the_tool({"pid": bystander.pid, "port": 1, "process_started": started + "0"})


def test_a_note_left_by_a_restart_is_ignored(state, monkeypatch):
    launcher.write_json(launcher.running_file(), {"pid": 999_999_999, "port": 1, "url": "x"})
    did = stub_start(monkeypatch, running=None)
    assert launcher._start("uv", False, Said().out) == launcher.EXIT_OK
    assert did["launched"] == 1 and not launcher.running_file().exists()


def test_a_month_is_processing_only_while_its_progress_note_is_recent(tmp_path):
    note = tmp_path / "runs" / "20261201-090000-abcdef" / "status.json"
    note.parent.mkdir(parents=True)
    note.write_text(json.dumps({"state": "running"}))
    assert launcher.month_in_progress(tmp_path)
    old = time.time() - launcher.BUSY_WITHIN_SECONDS - 60
    os.utime(note, (old, old))
    assert not launcher.month_in_progress(tmp_path), "a run that crashed long ago is not still processing"
    note.write_text(json.dumps({"state": "done"}))
    assert not launcher.month_in_progress(tmp_path)


def test_a_port_in_use_by_something_else_is_not_shared():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as taken:
        try:
            taken.bind((launcher.HOST, launcher.FIRST_PORT))
            taken.listen()
        except OSError:
            pass                                   # already taken by something on this computer: as good
        port = launcher.choose_port()
        assert port != launcher.FIRST_PORT and launcher.port_is_free(port)


# --------------------------------------------------------------------------- what the tool needs

# uv 0.13's own words, from runs made to fail on purpose (2026-12-01), trimmed to the lines that matter.
UV_SAID = {
    "network": [
        """error: Failed to download `pydeck==0.9.3`
  cause: Network connectivity is disabled, but the requested data wasn't found in the cache: https://files.pythonhosted.org/packages/6f/34/3998411437aff304a9ed4fa37a6fe1ef3132bcd2b5eac59851b80c86123c/pydeck-0.9.3-py2.py3-none-any.whl""",
        """  cause: error sending request for url (https://files.pythonhosted.org/packages/15/b8/c31c51fbe7df901817d88c73eeec25079d0da5f7c7b67fc0bf071f6a2df5/pyarrow-26.0.1-cp313-cp313-macosx_12_0_arm64.whl)
  cause: client error (Connect)
  cause: tunnel error: failed to create underlying connection
  cause: tcp connect error
  cause: Connection refused (os error 61)""",
        """  cause: client error (Connect)
  cause: tunnel error: failed to create underlying connection
  cause: dns error
  cause: error resolving DNS
  cause: failed to lookup address information: nodename nor servname provided, or not known""",
    ],
    "certificate": [
        """error: Failed to download `packaging==26.4`
  cause: Failed to fetch: https://files.pythonhosted.org/packages/ba/7b/5504f91c9c2733f693d7759e50ede5d27119d4da7e5836c46d3b5ff81d56/packaging-26.4-py3-none-any.whl
  cause: error sending request for url (https://files.pythonhosted.org/packages/ba/7b/5504f91c9c2733f693d7759e50ede5d27119d4da7e5836c46d3b5ff81d56/packaging-26.4-py3-none-any.whl)
  cause: client error (Connect)
  cause: invalid peer certificate: UnknownIssuer""",
    ],
    "blocked": [
        "error: failed to create directory `/Users/dana/Library/Application Support/MonthEndTool/venv`: "
        "Permission denied (os error 13)",
        # Windows' words for the same (not run here: the shape of Windows' message for os error 5)
        "error: Failed to install: onnxruntime-1.23.2-cp313-cp313-win_amd64.whl\n"
        "  cause: failed to remove file `C:\\Users\\dana\\AppData\\Local\\MonthEndTool\\venv\\Lib\\site-packages\\"
        "onnxruntime\\capi\\onnxruntime.dll`: Access is denied. (os error 5)",
    ],
    "disk": [
        "error: Failed to install: numpy-2.5.5-cp313-cp313-macosx_14_0_arm64.whl\n"
        "  cause: failed to write to file: No space left on device (os error 28)",
        "  cause: There is not enough space on the disk. (os error 112)",
    ],
    "proxy": [
        "  cause: client error (Connect)\n  cause: unsuccessful tunnel\n  cause: 407 Proxy Authentication Required",
    ],
    "platform": [
        "error: Distribution `onnxruntime==1.23.2 @ registry+https://pypi.org/simple` can't be installed because "
        "it doesn't have a source distribution or wheel for the current platform",
    ],
}


@pytest.mark.parametrize("kind,said", [(kind, said) for kind, texts in UV_SAID.items() for said in texts])
def test_each_failure_is_said_as_what_to_do(kind, said):
    assert launcher.kind_of_problem(said) == kind
    message = launcher.problem_message(kind)
    assert message and "uv" not in message.split() and "os error" not in message


def stub_packages(monkeypatch, state, results: list[tuple[int, str]], check=None, have_python=True):
    """Stand in for uv and the tool's Python: each sync gives the next result; record the syncs."""
    syncs: list[dict] = []
    python = state / "venv" / "bin" / "python"
    if have_python:
        python.parent.mkdir(parents=True)
        python.write_text("")
    monkeypatch.setattr(launcher, "venv_python", lambda venv=None: python)

    def sync(uv, root, out, ocr, reinstall=False):
        syncs.append({"ocr": ocr, "reinstall": reinstall})
        return results[min(len(syncs), len(results)) - 1]

    checks = list(check or [{"bad": {}, "ocr": ""}])
    monkeypatch.setattr(launcher, "sync", sync)
    monkeypatch.setattr(launcher, "check_imports", lambda root: checks.pop(0) if len(checks) > 1 else checks[0])
    monkeypatch.setattr(launcher, "check_space", lambda needed, where=None: None)
    return syncs


def installed_before(root: Path, ocr: bool = True) -> None:
    launcher.write_json(launcher.install_file(), {"lock": launcher.file_hash(root / "uv.lock"), "complete": True,
                                                 "ocr": ocr})


def test_offline_with_nothing_new_to_install_starts_as_it_is(state, tmp_path, monkeypatch):
    root = a_tool(tmp_path / "tool")
    installed_before(root)
    stub_packages(monkeypatch, state, [(1, UV_SAID["network"][0])])
    launcher.ensure_packages("uv", root, Said().out)


def test_offline_with_a_new_version_says_to_connect(state, tmp_path, monkeypatch):
    root = a_tool(tmp_path / "tool")
    launcher.write_json(launcher.install_file(), {"lock": "an earlier version's", "complete": True})
    stub_packages(monkeypatch, state, [(1, UV_SAID["network"][0])])
    with pytest.raises(launcher.Stop, match="needs to download a few new parts"):
        launcher.ensure_packages("uv", root, Said().out)


def test_a_first_install_with_no_internet_says_to_connect(state, tmp_path, monkeypatch):
    root = a_tool(tmp_path / "tool")
    stub_packages(monkeypatch, state, [(1, UV_SAID["network"][1])], have_python=False)
    with pytest.raises(launcher.Stop, match="connected to the internet"):
        launcher.ensure_packages("uv", root, Said().out)


def test_a_company_filter_is_named_with_what_it_people_should_allow(state, tmp_path, monkeypatch):
    root = a_tool(tmp_path / "tool")
    stub_packages(monkeypatch, state, [(1, UV_SAID["certificate"][0])], have_python=False)
    with pytest.raises(launcher.Stop, match="pypi.org, files.pythonhosted.org and github.com"):
        launcher.ensure_packages("uv", root, Said().out)


def test_text_recognition_that_will_not_install_is_left_out_and_said(state, tmp_path, monkeypatch):
    root = a_tool(tmp_path / "tool")
    syncs = stub_packages(monkeypatch, state, [(1, UV_SAID["platform"][0]), (0, "Installed 60 packages in 2s")])
    said = Said()
    record = launcher.ensure_packages("uv", root, said.out)
    assert [s["ocr"] for s in syncs] == [True, False]
    assert record["ocr"] is False and "AI reader" in said.text()


def test_a_mac_older_than_14_is_not_asked_for_text_recognition(state, tmp_path, monkeypatch):
    root = a_tool(tmp_path / "tool")
    monkeypatch.setattr(launcher, "MAC", True)
    monkeypatch.setattr(launcher, "system_version", lambda: (13, 6))
    syncs = stub_packages(monkeypatch, state, [(0, "Installed 60 packages in 2s")])
    said = Said()
    launcher.ensure_packages("uv", root, said.out)
    assert [s["ocr"] for s in syncs] == [False], "no attempt that can only fail"
    assert "macOS 14" in said.text() and "13.6" in said.text()


def test_a_broken_install_is_repaired_once(state, tmp_path, monkeypatch):
    root = a_tool(tmp_path / "tool")
    broken = {"bad": {"streamlit": "ModuleNotFoundError: No module named 'streamlit'"}, "ocr": ""}
    syncs = stub_packages(monkeypatch, state, [(0, "Installed 1 package in 1ms")],
                          check=[broken, {"bad": {}, "ocr": ""}])
    said = Said()
    launcher.ensure_packages("uv", root, said.out)
    assert [s["reinstall"] for s in syncs] == [False, True]
    assert "Repairing" in said.text()


def test_an_install_that_cannot_be_repaired_says_what_to_send(state, tmp_path, monkeypatch):
    root = a_tool(tmp_path / "tool")
    broken = {"bad": {"pydantic_core": "ImportError: dlopen failed"}, "ocr": ""}
    stub_packages(monkeypatch, state, [(0, "Installed 1 package in 1ms")], check=[broken, broken])
    with pytest.raises(launcher.Stop, match="often antivirus") as stopped:
        launcher.ensure_packages("uv", root, Said().out)
    assert "start.log" in str(stopped.value)


def test_text_recognition_missing_a_microsoft_part_is_named(monkeypatch):
    monkeypatch.setattr(launcher, "WINDOWS", True)
    sentence = launcher.ocr_problem_sentence("ImportError: DLL load failed while importing "
                                             "onnxruntime_pybind11_state: The specified module could not be found.")
    assert "Visual C++ Redistributable" in sentence and "AI reader" in sentence


def test_not_enough_disk_says_how_much(state, monkeypatch):
    monkeypatch.setattr(launcher.shutil, "disk_usage", lambda path: type("Usage", (), {"free": 400_000_000})())
    with pytest.raises(launcher.Stop, match=r"about 1\.5 GB.*there is 0\.4 GB"):
        launcher.check_space(launcher.FIRST_INSTALL_BYTES)


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="a read-only folder, the Unix way")
def test_a_memory_folder_that_cannot_be_written_to_is_named(tmp_path):
    locked = tmp_path / "Documents"
    locked.mkdir()
    locked.chmod(0o555)
    try:
        with pytest.raises(launcher.Stop, match=re.escape(str(locked / "Month-end close"))):
            launcher.check_writable(locked / "Month-end close")
    finally:
        locked.chmod(0o755)


def test_windows_blocking_documents_names_the_setting(monkeypatch):
    monkeypatch.setattr(launcher, "WINDOWS", True)
    message = launcher.cannot_write_message(Path("C:/Users/dana/Documents/Month-end close"),
                                            PermissionError(13, "Access is denied"))
    assert "Controlled folder access" in message and "ransomware" in message


def test_a_tool_that_never_answers_says_what_to_send(state, tmp_path, monkeypatch):
    class Gone:
        pid = 1

        def poll(self):
            return 1

    root = a_tool(tmp_path / "tool")
    launcher.tool_log().parent.mkdir(parents=True, exist_ok=True)
    launcher.tool_log().write_text("ModuleNotFoundError: No module named 'streamlit'\n")
    monkeypatch.setattr(launcher, "spawn_tool", lambda root, port: Gone())
    monkeypatch.setattr(launcher, "check_imports", lambda root: {"bad": {}, "ocr": ""})
    with pytest.raises(launcher.Stop, match="did not start") as stopped:
        launcher.launch("uv", root, Said().out, {})
    assert str(launcher.tool_log()) in str(stopped.value), "the log to send is named"
    assert "No module named" not in str(stopped.value), "Python's own text is not shown (it is in start.log)"


# --------------------------------------------------------------------------- shortcuts


def test_shortcuts_are_made_once_and_a_deleted_one_stays_deleted(state, tmp_path, monkeypatch):
    root = a_tool(state / "app" / "abc")
    made = []
    monkeypatch.setattr(launcher, "make_shortcuts", lambda stub, out: made.append(stub) or ["Month-end tool"])
    said = Said()
    launcher.refresh_shortcuts(root, said.out)
    assert len(made) == 1 and "Next time" in said.text()
    launcher.refresh_shortcuts(root, Said().out)
    assert len(made) == 1, "made once; one the person deleted is not made again"
    stub = state / launcher.START_NAME
    assert str(root / launcher.START_NAME) in stub.read_text(encoding="utf-8", errors="replace") or \
        "%LOCALAPPDATA%" in stub.read_text(encoding="utf-8", errors="replace")


def test_the_fixed_start_file_follows_the_newest_install(state):
    older = a_tool(state / "app" / "aaa111")
    newer = a_tool(state / "app" / "bbb222")
    launcher.write_stub(older)
    stub = launcher.write_stub(newer)
    text = stub.read_bytes().decode("utf-8", errors="replace")
    assert "bbb222" in text and "aaa111" not in text
    if sys.platform != "win32":
        assert os.access(stub, os.X_OK)


# --------------------------------------------------------------------------- the real thing


def test_the_tool_starts_in_the_background_and_stops(state, monkeypatch):
    """Start the real tool with this Python, as ``start`` does, check it answers, and close it."""
    monkeypatch.setattr(launcher, "venv_python", lambda venv=None: Path(sys.executable))
    port = launcher.choose_port()
    process = launcher.spawn_tool(launcher.TOOL_ROOT, port)
    try:
        info = launcher.wait_until_up(process, port, seconds=120)
        assert info, "the tool did not answer:\n" + launcher.log_tail()
        assert launcher.running_tool()["port"] == port
        assert launcher.stop_tool(launcher.running_tool())
        assert not launcher.answers(port)
        assert not launcher.running_file().exists()
    finally:
        if process.poll() is None:
            process.kill()


# --------------------------------------------------------------------------- the handover zips


def fake_uv(tmp_path, monkeypatch) -> Path:
    """uv release files with the same layout as the real ones, pinned to their own hashes."""
    cache = tmp_path / "cache"
    folder = cache / f"uv-{package.UV_VERSION}"
    folder.mkdir(parents=True)
    pinned = {}
    for name, (release_file, _, inside, target) in package.UV_DOWNLOADS.items():
        program = f"uv for {name}".encode()
        if release_file.endswith(".zip"):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr(inside, program)
        else:
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
                info = tarfile.TarInfo(inside)
                info.size = len(program)
                archive.addfile(info, io.BytesIO(program))
        data = buffer.getvalue()
        (folder / release_file).write_bytes(data)
        import hashlib

        pinned[name] = (release_file, hashlib.sha256(data).hexdigest(), inside, target)
    monkeypatch.setattr(package, "UV_DOWNLOADS", pinned)
    return cache


def test_each_system_gets_one_start_file_and_everything_else_in_tool_files(tmp_path, monkeypatch):
    cache = fake_uv(tmp_path, monkeypatch)
    made = package.build(tmp_path / "out", source=REPO, cache=cache, source_zip=False)
    assert {path.name for path in made} == {"Month-end tool for Mac.zip", "Month-end tool for Windows.zip"}
    for system, spec in package.SYSTEMS.items():
        with zipfile.ZipFile(tmp_path / "out" / spec["zip"]) as archive:
            names = archive.namelist()
            top = {name.split("/")[0] for name in names}
            assert top == {spec["start"], "Read me first.txt", "Tool files"}, top
            assert f"Tool files/{spec['other']}" not in names, "no Start file for the other system"
            assert "Tool files/pyproject.toml" in names and "Tool files/monthend/launcher.py" in names
            assert not any("/.venv/" in n or "__pycache__" in n or n.endswith("/.env") for n in names)
            start = archive.getinfo(spec["start"])
            assert (start.external_attr >> 16) & 0o111, "the Start file must stay runnable on a Mac"
            for name, (_, _, _, target) in package.UV_DOWNLOADS.items():
                if name in spec["uv"]:
                    assert (archive.getinfo(f"Tool files/{target}").external_attr >> 16) & 0o111
            data = archive.read(spec["start"])
            if system == "windows":
                assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")
            else:
                assert b"\r\n" not in data
            assert max(len(n) for n in names) <= package.LONGEST_INSIDE


def test_a_uv_download_that_does_not_match_its_pinned_hash_stops_the_build(tmp_path, monkeypatch):
    cache = fake_uv(tmp_path, monkeypatch)
    release_file = package.UV_DOWNLOADS["windows"][0]
    (cache / f"uv-{package.UV_VERSION}" / release_file).write_bytes(b"something else")
    with pytest.raises(SystemExit, match="does not match its pinned SHA-256"):
        package.build(tmp_path / "out", source=REPO, cache=cache, systems=["windows"], source_zip=False)
    assert not (tmp_path / "out" / package.SYSTEMS["windows"]["zip"]).exists()


def test_ci_tests_with_the_uv_the_zips_carry():
    workflow = (REPO / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert f'version: "{package.UV_VERSION}"' in workflow


def test_the_start_files_hand_over_to_the_launcher():
    for name in ("Start month-end tool.command", "Start month-end tool.cmd"):
        text = (REPO / name).read_text(encoding="utf-8")
        assert "monthend" in text and "launcher.py" in text and " start " in text
        assert "[y/N]" not in text and "choice /C" not in text, "no question before starting"
        assert not any(word in text for word in ("install.sh", "install.ps1", "| sh", "| iex", "curl ")), \
            "nothing fetched from the internet is run as a script"
