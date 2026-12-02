"""Starting the tool, from a controller's side: an old download double-clicked after a newer tool is
installed; a start that fails; a Mac that will not let Terminal open the unzipped folder.

As in ``test_launcher.py``, the settings folder, the memory and the home folder are temporary ones,
and nothing that would make a shortcut, an app, a browser tab or a real install is run.
"""

from __future__ import annotations

import calendar
import io
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from monthend import launcher

REPO = Path(launcher.__file__).resolve().parent.parent           # the tool's folder the tests run against
sys.path.insert(0, str(REPO / "tools"))
import package  # noqa: E402

OLDER_COPY = "This copy is older than the tool already installed; start it from Month-end tool."
NOT_ALLOWED = "macOS is not letting Terminal open this folder"


@pytest.fixture
def state(tmp_path, monkeypatch) -> Path:
    """A fresh settings folder, memory and home folder for one test; no shortcut or app is ever made."""
    folder = tmp_path / "settings"
    monkeypatch.setenv("MONTHEND_SETTINGS_FOLDER", str(folder))
    monkeypatch.setenv("MONTHEND_WORKSPACE", str(tmp_path / "memory"))
    monkeypatch.setenv("MONTHEND_NO_BROWSER", "1")
    monkeypatch.setenv("MONTHEND_KEEP_WINDOW", "1")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setattr(launcher, "make_shortcuts", lambda stub, out: [])
    folder.mkdir()
    return folder


def a_tool(folder: Path, version: str, built: int | None = None) -> Path:
    """A small stand-in for the tool's folder, saying when it was made if ``built`` is given."""
    (folder / "monthend").mkdir(parents=True)
    (folder / "monthend" / "engine.py").write_text(f"VERSION = {version!r}\n")
    (folder / "uv.lock").write_text(f"lock {version}\n")
    (folder / "pyproject.toml").write_text("[project]\nname = 'monthend'\n")
    (folder / launcher.START_NAME).write_text("start\n")
    if built is not None:
        (folder / "built.txt").write_text(f"{built}\n")
    return folder


class Said:
    def __init__(self):
        self.lines: list[str] = []
        self.out = launcher.Output(quiet=True)
        self.out.say = self.lines.append
        self.out.detail = self.lines.append
        self.out.note = lambda text: None


def stand_in(monkeypatch, running: dict | None = None) -> dict:
    """Stand in for the packages, the browser, starting and closing the tool; record what a start did."""
    did: dict = {"launched": 0, "stopped": []}
    monkeypatch.setattr(launcher, "carry_over_earlier_version", lambda download, out: None)
    monkeypatch.setattr(launcher, "open_browser", lambda url, out: None)
    monkeypatch.setattr(launcher, "ensure_packages", lambda uv, root, out: {"ocr": True})
    monkeypatch.setattr(launcher, "stop_tool", lambda info=None: did["stopped"].append(info) or True)
    monkeypatch.setattr(launcher, "running_tool", lambda: running)
    monkeypatch.setattr(launcher, "month_in_progress", lambda memory: False)

    def launch(uv, root, out, record):
        did["launched"] += 1
        return {"pid": 1, "port": 8501, "url": "http://127.0.0.1:8501"}

    monkeypatch.setattr(launcher, "launch", launch)
    return did


# --------------------------------------------------------------------------- an older download


def test_an_older_download_leaves_the_newer_tool_open_and_says_so(state, tmp_path, monkeypatch, capsys):
    """Dana kept the first unzipped folder and double-clicked its Start file, out of habit."""
    newer = launcher.install(a_tool(tmp_path / "new" / "Tool files", "2", built=2_000_000_000), Said().out)
    launcher.write_stub(newer)
    did = stand_in(monkeypatch, running={"fingerprint": launcher.fingerprint(newer), "url": "http://127.0.0.1:8501",
                                         "pid": 1, "root": str(newer)})
    monkeypatch.setattr(launcher, "TOOL_ROOT", a_tool(tmp_path / "old" / "Tool files", "1", built=1_900_000_000))
    capsys.readouterr()
    assert launcher.start("uv", from_download=True) == launcher.EXIT_STOPPED
    assert capsys.readouterr().out.strip() == OLDER_COPY, "one sentence, and nothing else"
    assert not did["stopped"] and did["launched"] == 0, "the newer tool was closed"
    assert [p.name for p in launcher.installs_folder().iterdir()] == [newer.name], "the older copy was installed"


def test_a_download_that_does_not_say_when_it_was_made_counts_as_older(state, tmp_path, monkeypatch):
    launcher.install(a_tool(tmp_path / "new" / "Tool files", "2", built=2_000_000_000), Said().out)
    did = stand_in(monkeypatch)
    monkeypatch.setattr(launcher, "TOOL_ROOT", a_tool(tmp_path / "old" / "Tool files", "1"))
    with pytest.raises(launcher.Stop) as stopped:
        launcher._start("uv", True, Said().out)
    assert str(stopped.value) == OLDER_COPY and did["launched"] == 0


@pytest.mark.parametrize("installed,download", [
    (2_000_000_000, 2_100_000_000),          # a newer download: replaces it, as before
    (2_000_000_000, 2_000_000_000),          # made at the same time: as before
    (None, None),                            # neither says (made before these notes): as before
    (None, 2_000_000_000),                   # only the download says: it is the newer
])
def test_a_newer_download_still_replaces_the_tool_installed(installed, download, state, tmp_path, monkeypatch):
    launcher.install(a_tool(tmp_path / "earlier" / "Tool files", "1", built=installed), Said().out)
    did = stand_in(monkeypatch)
    monkeypatch.setattr(launcher, "TOOL_ROOT", a_tool(tmp_path / "later" / "Tool files", "2", built=download))
    assert launcher._start("uv", True, Said().out) == launcher.EXIT_OK and did["launched"] == 1


def test_only_a_complete_install_counts(state, tmp_path, monkeypatch):
    """An install that stopped part way (no .installed mark) says nothing about what is installed."""
    launcher.install(a_tool(tmp_path / "earlier" / "Tool files", "1", built=2_000_000_000), Said().out)
    unfinished = a_tool(launcher.installs_folder() / "aaaaaaaaaaaa", "3", built=2_200_000_000)
    assert not (unfinished / ".installed").exists()
    did = stand_in(monkeypatch)
    monkeypatch.setattr(launcher, "TOOL_ROOT", a_tool(tmp_path / "later" / "Tool files", "2", built=2_100_000_000))
    assert launcher._start("uv", True, Said().out) == launcher.EXIT_OK and did["launched"] == 1


def stand_in_uv(tmp_path, monkeypatch) -> Path:
    """uv release files laid out as the real ones, pinned to their own hashes; returns the cache."""
    import hashlib
    import tarfile

    cache = tmp_path / "cache"
    folder = cache / f"uv-{package.UV_VERSION}"
    folder.mkdir(parents=True)
    pinned = {}
    for name, (release_file, _, inside, target) in package.UV_DOWNLOADS.items():
        program, buffer = f"uv for {name}".encode(), io.BytesIO()
        if release_file.endswith(".zip"):
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr(inside, program)
        else:
            with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
                info = tarfile.TarInfo(inside)
                info.size = len(program)
                archive.addfile(info, io.BytesIO(program))
        (folder / release_file).write_bytes(buffer.getvalue())
        pinned[name] = (release_file, hashlib.sha256(buffer.getvalue()).hexdigest(), inside, target)
    monkeypatch.setattr(package, "UV_DOWNLOADS", pinned)
    return cache


def test_each_zip_says_when_its_version_was_made_and_the_installed_copy_keeps_it(state, tmp_path, monkeypatch):
    cache = stand_in_uv(tmp_path, monkeypatch)
    repository = tmp_path / "repository"
    repository.mkdir()
    for name in ("Start month-end tool.command", "Start month-end tool.cmd", "pyproject.toml"):
        (repository / name).write_text("x\n")
    quiet = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                 GIT_AUTHOR_DATE="2026-11-30T15:04:06+00:00", GIT_COMMITTER_DATE="2026-11-30T15:04:06+00:00")
    for command in (["init", "-q"], ["add", "-A"],
                    ["-c", "user.name=Build", "-c", "user.email=build@example.com", "-c", "commit.gpgsign=false",
                     "commit", "-q", "-m", "A release"]):
        subprocess.run(["git", *command], cwd=repository, env=quiet, check=True, capture_output=True)
    monkeypatch.setattr(package, "REPO", repository)
    committed = calendar.timegm((2026, 11, 30, 15, 4, 6))
    for system, spec in package.SYSTEMS.items():
        made = package.build(tmp_path / system, ref="HEAD", cache=cache, systems=[system], source_zip=False)[0]
        unzipped = tmp_path / f"{system} unzipped"
        with zipfile.ZipFile(made) as archive:
            archive.extractall(unzipped)
        installed = launcher.install(unzipped / "Tool files", Said().out)
        assert (installed / "built.txt").is_file(), f"the {system} zip does not say when its version was made"
        assert launcher.built(installed) == committed, system
        shutil.rmtree(installed)


# --------------------------------------------------------------------------- a start that fails


def test_a_start_that_fails_names_its_log_without_pythons_own_text(state, tmp_path, monkeypatch):
    class Gone:
        pid = 1

        def poll(self):
            return 1

    launcher.tool_log().parent.mkdir(parents=True, exist_ok=True)
    launcher.tool_log().write_text("Traceback (most recent call last):\nModuleNotFoundError: No module named 'x'\n")
    monkeypatch.setattr(launcher, "spawn_tool", lambda root, port: Gone())
    monkeypatch.setattr(launcher, "check_imports", lambda root: {"bad": {}, "ocr": ""})
    with pytest.raises(launcher.Stop) as stopped:
        launcher.launch("uv", a_tool(tmp_path / "tool", "1"), Said().out, {})
    message = str(stopped.value)
    assert message == f"The tool did not start. Send whoever supports the tool the file {launcher.tool_log()}."
    assert "Traceback" not in message and "No module named" not in message


# --------------------------------------------------------------------------- a Mac that will not let Terminal in


MAC_START = REPO / "Start month-end tool.command"
unix_only = pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0,
                               reason="a folder that cannot be read, the Unix way (as macOS privacy refuses it)")


@unix_only
def test_a_folder_terminal_may_not_read_is_said_plainly_not_as_missing_files(tmp_path):
    folder = tmp_path / "Downloads" / "Month-end tool for Mac"
    folder.mkdir(parents=True)
    start = folder / MAC_START.name
    shutil.copy2(MAC_START, start)
    folder.chmod(0o300)                       # the script can be run and its folder entered, but not read
    try:
        done = subprocess.run(["bash", str(start), "--quiet"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=60)
    finally:
        folder.chmod(0o755)
    assert done.returncode == 1
    assert done.stderr.strip().startswith(NOT_ALLOWED) and "missing" not in done.stderr
    assert "Privacy & Security, Files and Folders, Terminal" in done.stderr


@unix_only
def test_a_folder_terminal_may_not_enter_is_said_plainly(tmp_path):
    locked = tmp_path / "Desktop" / "Month-end tool for Mac"
    locked.mkdir(parents=True)
    locked.chmod(0o000)
    try:
        done = subprocess.run(["bash", "-c", '. "$1"', str(locked / MAC_START.name), str(MAC_START)],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
    finally:
        locked.chmod(0o755)
    assert done.returncode == 1 and NOT_ALLOWED in done.stdout


def test_the_guide_says_a_mac_may_ask_about_the_unzipped_folder():
    guide = (REPO / "docs" / "HANDOVER.md").read_text(encoding="utf-8")
    assert "A Mac may ask whether Terminal may open the folder you unzipped" in guide


# --------------------------------------------------------------------------- uv that cannot run, or no internet


BLOCKED_MAC = ("Something on this computer is stopping the tool's installer (uv, in Tool files) from running, often "
               "security software or a company rule. Ask IT to allow the month-end tool, and show them this message.")
BLOCKED_WINDOWS = BLOCKED_MAC.replace("(uv, in Tool files)", "(uv.exe, in Tool files)")
OFFLINE = "The first start needs the internet to download what the tool runs on (about 25 MB)."
FAKE_UV = {
    # A program that is there but cannot be run (as when security software stops it).
    "blocked": "#!/nonexistent/interpreter\n",
    # uv that runs, but cannot download Python.
    "offline": "#!/bin/bash\nif [ \"$1\" = --version ]; then echo 'uv 0.13.10'; exit 0; fi\n"
               "echo 'error: Failed to download Python: dns error' >&2\nexit 2\n",
}


def start_on_a_mac(tmp_path, uv: str, settings: Path) -> subprocess.CompletedProcess:
    """Double-click (as the Month-end tool app does, quietly) the Start file of an unzipped download."""
    folder = tmp_path / "Month-end tool for Mac"
    tool = folder / "Tool files"
    machine = subprocess.run(["uname", "-m"], capture_output=True, text=True).stdout.strip()
    (tool / "uv" / machine).mkdir(parents=True)
    (tool / "pyproject.toml").write_text("[project]\nname = 'monthend'\n")
    (tool / ".python-version").write_text("3.13\n")
    program = tool / "uv" / machine / "uv"
    program.write_text(FAKE_UV[uv])
    program.chmod(0o755)
    shutil.copy2(MAC_START, folder / MAC_START.name)
    environment = dict(os.environ, HOME=str(tmp_path / "home"), MONTHEND_SETTINGS_FOLDER=str(settings))
    return subprocess.run(["bash", str(folder / MAC_START.name), "--quiet"], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, env=environment, timeout=60)


@unix_only
def test_an_installer_that_cannot_run_is_said_as_such_not_as_no_internet(tmp_path):
    done = start_on_a_mac(tmp_path, "blocked", tmp_path / "settings")
    assert done.returncode == 1 and done.stderr.strip() == BLOCKED_MAC


@unix_only
def test_no_internet_on_the_first_start_names_the_log_of_what_uv_said(tmp_path):
    settings = tmp_path / "settings"
    done = start_on_a_mac(tmp_path, "offline", settings)
    log = settings / "logs" / "python-install.log"
    assert done.returncode == 1 and done.stderr.startswith(OFFLINE)
    assert done.stderr.strip().endswith(f" If it is connected, send {log}.")
    assert "dns error" in log.read_text(), "what uv said is kept"


@unix_only
def test_a_log_that_cannot_be_made_does_not_stop_the_start(tmp_path):
    """The logs folder cannot be made (here: its parent is a file): the start goes on, without a log."""
    (tmp_path / "not a folder").write_text("")
    done = start_on_a_mac(tmp_path, "offline", tmp_path / "not a folder" / "settings")
    assert done.stderr.startswith(OFFLINE) and "send" not in done.stderr and BLOCKED_MAC not in done.stderr


def test_the_windows_start_file_checks_that_uv_runs_and_keeps_what_it_says():
    """Read only (Windows runs in CI): the same steps as on a Mac, in plain batch, CRLF, no ( ) blocks."""
    data = (REPO / "Start month-end tool.cmd").read_bytes()
    assert data.count(b"\r\n") == data.count(b"\n"), "a .cmd needs CRLF line endings"
    lines = data.decode("ascii").split("\r\n")
    assert not [line for line in lines if line.rstrip().endswith("(") or line.strip() == ")"], "no ( ) blocks"
    check = lines.index('"%UV%" --version >>"%PYLOG%" 2>&1')
    install = next(i for i, line in enumerate(lines) if line.startswith('"%UV%" python install'))
    assert check < install and lines[check + 1] == "if errorlevel 1 goto :blocked"
    assert lines[install].endswith('>>"%PYLOG%" 2>&1')
    blocked = lines.index(":blocked")
    said = " ".join(line[len("echo "):] for line in lines[blocked + 2:blocked + 5])
    assert said == BLOCKED_WINDOWS and lines[blocked + 5] == "goto :wait"
    assert 'echo If it is connected, send "%PYLOG%".' in lines      # quoted: a profile folder may hold an "&"


# --------------------------------------------------------------------------- the client's PDFs and guide


def test_a_word_between_two_underscores_stops_the_build_naming_its_line(tmp_path):
    import mdpdf

    with pytest.raises(mdpdf.CannotRender, match=r"^docs/HANDOVER\.md line 3: "):
        mdpdf.make_pdf("# Title\n\nCall __init__ first.\n", "docs/HANDOVER.md", tmp_path / "out.pdf")


def test_names_with_underscores_in_backticks_still_render(tmp_path):
    import mdpdf

    mdpdf.make_pdf("# Title\n\nThe file `snake_case_name` and `__init__` are fine, and so is MONTHEND_USE_AI.\n",
                   "docs/HANDOVER.md", tmp_path / "out.pdf")


def test_the_guide_says_a_contract_billed_quarterly_or_yearly_is_not_handled_yet(tmp_path):
    import mdpdf

    guide = (REPO / "docs" / "HANDOVER.md").read_text(encoding="utf-8")
    limits = guide.split("## What it does not handle yet", 1)[1]
    assert "- a contract billed quarterly or yearly: contracts are priced per month" in limits
    mdpdf.make_pdf(guide, "docs/HANDOVER.md", tmp_path / "guide.pdf")      # it still renders whole
