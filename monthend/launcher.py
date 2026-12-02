"""Starting the month-end tool: install it for this user, make sure of what it needs, and open it.

The Start files (``Start month-end tool.command`` on a Mac, ``Start month-end tool.cmd`` on
Windows) find uv and a Python, then hand over to this file. It runs before the tool's own
packages are installed, so it uses the standard library only, and ``monthend.settings``,
which does too at import.

A start, in order:

1. **Install.** Started from an unzipped download, the tool copies itself into this
   computer's settings folder for the tool (``app/<version>``). The download can then be
   deleted, and the shortcuts never point into Downloads.
2. **Already open?** If this version is running, the browser is pointed at it and that is
   all. An earlier version is closed first, unless a month is being processed in it.
3. **What it needs.** Somewhere to write, disk space, its Python packages (installed or
   brought up to date by uv), and that they load. Whatever is missing is said in one plain
   sentence that says what to do. A broken install is repaired once by itself.
4. **Open it.** The tool starts in the background, with no window to keep open; the
   browser opens on it when it answers; the shortcuts are made the first time.

Exit status: 0 when the tool is open, 3 when a start stopped with a message already shown.
"""

from __future__ import annotations

import argparse
import atexit
import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import webbrowser
from pathlib import Path

if __package__ in (None, ""):                      # run as a file by the Start scripts
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monthend import settings as places  # noqa: E402  (standard library only at import)

TOOL_ROOT = Path(__file__).resolve().parent.parent
WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"
START_NAME = "Start month-end tool.cmd" if WINDOWS else "Start month-end tool.command"
SHORTCUT_NAME = "Month-end tool"
HOST = "127.0.0.1"
FIRST_PORT = 8501
EXIT_OK, EXIT_STOPPED = 0, 3

# What the tool cannot run without. Text recognition (OCR) is checked apart: it is optional.
REQUIRED_MODULES = ["streamlit", "pdfplumber", "pypdfium2", "openpyxl", "reportlab", "PIL", "pillow_heif",
                    "pydantic", "anthropic", "dotenv", "monthend.engine"]
# Disk space wanted before an install: Python, the packages, and uv's copy of the downloads.
FIRST_INSTALL_BYTES = 1_500_000_000
UPDATE_BYTES = 500_000_000
HOSTS_TO_ALLOW = "pypi.org, files.pythonhosted.org and github.com"
SERVER_WAIT_SECONDS = 180
BUSY_WITHIN_SECONDS = 15 * 60          # a month's progress note this recent means it is still being processed
NOT_COPIED = {".venv", "venv", "__pycache__", ".pytest_cache", ".git", "workspace", "scratch",
              ".mypy_cache", ".ruff_cache", ".DS_Store", ".env", ".installed",
              ".build", "Harbourline month-end handover", "Harbourline month-end handover.zip"}   # tools/package.py's output


class Stop(Exception):
    """A start that cannot go on. The message says, in plain words, what to do about it."""


# --------------------------------------------------------------------------- where things are


def state_folder() -> Path:
    """This computer's own folder for the tool (``settings.settings_folder``): settings, install, logs."""
    return places.settings_folder()


def installs_folder() -> Path:
    return state_folder() / "app"


def venv_folder() -> Path:
    """The tool's Python packages: on this computer, never in the tool's folder (which may be synced)."""
    return state_folder() / "venv"


def venv_python(venv: Path | None = None) -> Path:
    venv = venv or venv_folder()
    return venv / ("Scripts/python.exe" if WINDOWS else "bin/python")


def running_file() -> Path:
    return state_folder() / "running.json"


def install_file() -> Path:
    return state_folder() / "install.json"


def lock_file() -> Path:
    return state_folder() / "start.lock"


def logs_folder() -> Path:
    return state_folder() / "logs"


def start_log() -> Path:
    return logs_folder() / "start.log"


def tool_log() -> Path:
    return logs_folder() / "tool.log"


def memory_folder() -> Path:
    """Where the tool keeps its memory, worked out as ``settings.get_settings`` does, without moving anything."""
    named = _named_workspace()
    return Path(named).expanduser() if named else places.default_workspace()


def _named_workspace() -> str:
    """The memory folder named by the environment or the settings file; blank when none is."""
    return os.environ.get("MONTHEND_WORKSPACE", "").strip() or _from_settings_file("MONTHEND_WORKSPACE")


def _from_settings_file(name: str) -> str:
    try:
        for line in places.settings_file().read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name:
                return value.strip().strip("'\"")
    except OSError:
        pass
    return ""


def _number(info: dict | None, key: str) -> int:
    """A process number or a port from a note; 0 when there is no note or it does not say."""
    return int((info or {}).get(key, 0) or 0)


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    os.replace(temporary, path)


# --------------------------------------------------------------------------- saying what happens


class Output:
    """What a start says. Quiet (started from the Mac app), only a stop is said, on stderr, for the app's dialog."""

    def __init__(self, quiet: bool = False):
        self.quiet = quiet
        self.log = None

    def open_log(self) -> None:
        try:
            logs_folder().mkdir(parents=True, exist_ok=True)
            path = start_log()
            if path.exists() and path.stat().st_size > 2_000_000:
                os.replace(path, path.with_name("start.previous.log"))
            self.log = open(path, "a", encoding="utf-8")
            self.log.write(f"\n=== {dt.datetime.now():%Y-%m-%d %H:%M:%S} start from {TOOL_ROOT}\n")
        except OSError:
            self.log = None

    def note(self, text: str) -> None:
        if self.log:
            try:
                self.log.write(text.rstrip("\n") + "\n")
                self.log.flush()
            except OSError:
                pass

    def say(self, text: str) -> None:
        self.note(text)
        if not self.quiet:
            print(text, flush=True)

    def detail(self, text: str) -> None:
        self.note(text)
        if not self.quiet:
            print("  " + text, flush=True)

    def fail(self, text: str) -> None:
        self.note("STOPPED: " + text)
        if self.quiet:
            print(text, file=sys.stderr, flush=True)
        else:
            print("\n" + text, flush=True)


# --------------------------------------------------------------------------- installing the tool


def _copied(path: Path) -> bool:
    return path.name not in NOT_COPIED and not path.name.endswith((".pyc", ".tmp"))


def tool_files(root: Path) -> list[Path]:
    """The tool's files, as they are copied when it is installed, in a fixed order."""
    found = []
    for folder, names, files in os.walk(root):
        names[:] = sorted(n for n in names if _copied(Path(folder) / n))
        found.extend(Path(folder) / f for f in sorted(files) if _copied(Path(folder) / f))
    return found


def fingerprint(root: Path) -> str:
    """Which version of the tool a folder holds: the same files give the same answer, wherever they are.

    The bundled uv is left out: it is large, and its version is pinned in ``tools/package.py``,
    which is counted.
    """
    digest = hashlib.sha256()
    for path in tool_files(root):
        if path.relative_to(root).parts[0] == "uv":
            continue
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        try:
            digest.update(path.read_bytes())
        except OSError:
            pass
        digest.update(b"\0")
    return digest.hexdigest()[:12]


def is_installed_copy(root: Path) -> bool:
    try:
        return root.resolve().parent == installs_folder().resolve()
    except OSError:
        return False


def _unblock(path: Path) -> None:
    """Remove Windows' mark that a file came from the internet, so its own copy is not asked about again."""
    if WINDOWS:
        try:
            os.remove(str(path) + ":Zone.Identifier")
        except OSError:
            pass


BUILT_FILE = "built.txt"       # in the zip's Tool files (tools/package.py): when that version was made, in seconds
OLDER_COPY = "This copy is older than the tool already installed; start it from Month-end tool."


def built(root: Path) -> int | None:
    """When the copy of the tool in this folder was made (its commit's time), or None if it does not say."""
    try:
        return int((root / BUILT_FILE).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def older_than_installed(download: Path) -> bool:
    """A download made before the newest complete install: starting it would put an older tool in its place.

    A copy that does not say when it was made counts as older than one that does. When no install
    says, nothing is refused (as before there were these notes); a copy made at the same time is the
    same version, and is used as before.
    """
    try:
        folders = list(installs_folder().iterdir())
    except OSError:
        return False
    made = [built(folder) for folder in folders
            if INSTALL_NAME.match(folder.name) and (folder / ".installed").is_file()]
    newest = max((when for when in made if when is not None), default=None)
    if newest is None:
        return False
    mine = built(download)
    return mine is None or mine < newest


def install(source: Path, out: Output) -> Path:
    """Copy the tool into this computer's settings folder for it, once per version. The copy is what runs."""
    version = fingerprint(source)
    target = installs_folder() / version
    if (target / ".installed").is_file():
        return target
    out.say("Installing the month-end tool for you on this computer.")
    partial = installs_folder() / f"{version}.partial-{os.getpid()}"
    shutil.rmtree(partial, ignore_errors=True)
    try:
        for path in tool_files(source):
            copy = partial / path.relative_to(source)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, copy)          # on a Mac this copies no quarantine flag
            _unblock(copy)
        (partial / ".installed").write_text(f"Installed {dt.datetime.now():%Y-%m-%d %H:%M} from {source}\n",
                                            encoding="utf-8")
        if MAC:
            # The person opened the download's Start file, so its copy is not "from the internet" any more:
            # macOS marks the files this start writes as quarantined all the same, and would ask again.
            subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(partial)], capture_output=True, check=False)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        os.replace(partial, target)
    except OSError as error:
        shutil.rmtree(partial, ignore_errors=True)
        raise Stop(cannot_write_message(installs_folder(), error)) from error
    return target


def carry_over_earlier_version(download: Path, out: Output) -> None:
    """Move an earlier version's memory and key, kept inside its own folder, to where they are kept now.

    The tool does this itself when it runs from that folder (``settings.get_settings``). A copy
    installed from a download runs from elsewhere, so the download's folder is looked at here,
    in case it was unzipped over an earlier version: ``Tool files`` and the folder holding it.
    """
    named = _named_workspace()
    for folder in (download, download.parent):
        memory, settings_file = folder / "workspace", folder / ".env"
        if not named and is_tool_memory(memory) and places.carry_over_memory(memory, places.default_workspace()):
            out.say(f"The months processed with the earlier version were moved to {places.default_workspace()}.")
        if not os.environ.get("MONTHEND_SETTINGS_FOLDER", "").strip() and is_tool_settings(settings_file):
            places.carry_over_settings(settings_file, places.settings_file())


def is_tool_memory(folder: Path) -> bool:
    """A folder the tool kept as its memory: it has the tool's own folders in it, not just any files."""
    return any((folder / part).is_dir() for part in ("clinics", "runs", "readings"))


TOOL_SETTING = re.compile(r"^\s*(ANTHROPIC_API_KEY|MONTHEND_[A-Z_]+)\s*=", re.MULTILINE)


def is_tool_settings(file: Path) -> bool:
    """A settings file of the tool's: it sets something the tool reads, not just any .env."""
    try:
        return file.is_file() and bool(TOOL_SETTING.search(file.read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return False


INSTALL_NAME = re.compile(r"^[0-9a-f]{12}$")
PARTIAL_NAME = re.compile(r"^[0-9a-f]{12}\.partial-(\d+)$")


def tidy_installs(keep: Path, out: Output) -> None:
    """Remove earlier installed versions that are not running, and leftovers from an interrupted install.

    Only the tool's own folders: named for a version, with the mark ``install`` leaves, or an
    install's unfinished copy whose start has ended. Anything else in the folder is left alone,
    and so is the version the fixed start file (what the shortcuts run) names: it may be newer
    than the copy started this time, and the next start uses it.
    """
    running = read_json(running_file()).get("root", "")
    named = start_file_version()
    try:
        folders = list(installs_folder().iterdir())
    except OSError:
        return
    for folder in folders:
        if folder.is_symlink() or not folder.is_dir():
            continue
        if folder.resolve() == keep.resolve() or (running and str(folder) == running) or folder.name == named:
            continue
        partial = PARTIAL_NAME.match(folder.name)
        installed = INSTALL_NAME.match(folder.name) and (folder / ".installed").is_file()
        if not (installed or (partial and not pid_alive(int(partial.group(1))))):
            continue
        shutil.rmtree(folder, ignore_errors=True)
        out.note(f"removed an earlier install: {folder}")


# --------------------------------------------------------------------------- is it already open?


def _kernel32():
    """Windows' process functions, declared with their real types (a handle does not fit in a C int)."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if WINDOWS:
        import ctypes
        from ctypes import wintypes

        kernel = _kernel32()
        handle = kernel.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259                              # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def process_started(pid: int) -> str:
    """When the system says this process started, or "" if it cannot say.

    With the process number it names one process: after a crash or a restart, the number can
    belong to another program, which started at another time.
    """
    if not isinstance(pid, int) or pid <= 0:
        return ""
    if WINDOWS:
        import ctypes
        from ctypes import wintypes

        kernel = _kernel32()
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ""
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                return ""
            return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
        finally:
            kernel.CloseHandle(handle)
    try:
        done = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10,
                              env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return " ".join(done.stdout.split())


_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def answers(port: int) -> bool:
    """The tool's web server on this port says it is up. Never through a proxy: it is on this computer."""
    try:
        with _NO_PROXY.open(f"http://{HOST}:{port}/_stcore/health", timeout=2) as reply:
            return reply.status == 200
    except Exception:
        return False


def is_the_tool(info: dict) -> bool:
    """The note names a process that is the tool: that process number, started at the moment ``serve`` wrote down.

    A note can outlive the tool (a power cut, a forced restart) and its number be taken by
    another program; that program started at another time. Where the start time cannot be read,
    the tool must answer on the note's port instead. That is a last resort only: any Streamlit
    app on that port would answer the same health check.
    """
    pid = _number(info, "pid")
    if not pid_alive(pid):
        return False
    recorded, now = info.get("process_started", ""), process_started(pid)
    if recorded and now:
        return recorded == now
    return answers(_number(info, "port"))


def running_tool() -> dict | None:
    """The tool running on this computer, if one is: what ``serve`` wrote, checked against the process and the port."""
    info = read_json(running_file())
    if info and is_the_tool(info) and answers(_number(info, "port")):
        return info
    return None


def wait_for_silent_tool(out: Output) -> dict | None:
    """The note names the tool, but it does not answer: it is still starting, or busy. Wait for it to answer.

    A start that was closed part way leaves its tool starting on its own. Its note is never just
    forgotten: that would leave it running, unseen, beside a second one. If it has not answered
    by the time a tool must have started, it is stuck, and it is closed so a fresh one can start.
    """
    info = read_json(running_file())
    if not info or not is_the_tool(info):
        return None
    out.say("The month-end tool is already starting. It will open in your browser.")
    deadline = time.time() + SERVER_WAIT_SECONDS
    while time.time() < deadline and pid_alive(_number(info, "pid")):
        if answers(_number(info, "port")):
            return info
        time.sleep(1)
    out.note("the running tool never answered: closing it")
    stop_tool(info)
    return None


def month_in_progress(memory: Path) -> bool:
    """A month is being processed: a run's progress note says so, and was written recently (a crash leaves an old one)."""
    now = time.time()
    try:
        notes = list((memory / "runs").glob("*/status.json"))
    except OSError:
        return False
    for note in notes:
        try:
            if now - note.stat().st_mtime > BUSY_WITHIN_SECONDS:
                continue
            if read_json(note).get("state") == "running":
                return True
        except OSError:
            continue
    return False


def stop_tool(info: dict | None = None) -> bool:
    """Close the running tool. True if one was running. Nothing is ended that is not shown to be the tool."""
    info = info or read_json(running_file())
    pid = _number(info, "pid")
    if not pid or not is_the_tool(info):
        forget_running(pid or None)            # a note left by a tool that is gone: forget it, end nothing
        return False
    if WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        for _ in range(50):
            if not pid_alive(pid):
                break
            time.sleep(0.1)
        else:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    port = _number(info, "port")
    for _ in range(100):
        if not pid_alive(pid) and not answers(port):
            break
        time.sleep(0.1)
    forget_running(pid)
    return True


def forget_running(pid: int | None = None) -> None:
    """Remove the note of the running tool, if it is about this process (or any, when none is named)."""
    info = read_json(running_file())
    if pid is None or info.get("pid") == pid:
        try:
            running_file().unlink()
        except OSError:
            pass


class StartLock:
    """Only one start at a time: a second double-click waits for the first instead of starting a second tool.

    The lock is the system's own lock on the file ``start.lock``, held while the start runs. The
    system lets go of it when the start ends however it ends (a closed window, a crash, a restart),
    so it is never left behind, and no process number is ever taken for a start that has ended.
    The file itself stays: deleting a lock file is what lets two starts each think they hold it.
    """

    def __init__(self):
        self.handle: int | None = None

    def __enter__(self) -> bool:
        path = lock_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            handle = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)   # not passed on to the programs a start runs
        except OSError:
            return True                   # no lock to be had here (the folder was just checked): go ahead
        try:
            if WINDOWS:
                import msvcrt

                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)           # the first byte, from the start of the file
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):                   # another start holds it
            os.close(handle)
            return False
        except OSError:
            pass                          # a folder that cannot be locked (some network drives): go ahead, unlocked
        self.handle = handle
        return True

    def __exit__(self, *exc) -> None:
        if self.handle is None:
            return
        try:
            if WINDOWS:
                import msvcrt

                os.lseek(self.handle, 0, os.SEEK_SET)
                msvcrt.locking(self.handle, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass                          # closing the file lets go of the lock all the same
        os.close(self.handle)
        self.handle = None


def start_under_way() -> bool:
    """Another start holds the start lock."""
    with StartLock() as mine:
        return not mine


def wait_for_other_start(seconds: float = 600) -> dict | None:
    """Another start is under way: wait for its tool to answer, as long as that start is still going."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        info = running_tool()
        if info:
            return info
        if not start_under_way():
            return running_tool()
        time.sleep(1)
    return None


# --------------------------------------------------------------------------- what the tool needs


def cannot_write_message(folder: Path, error: OSError) -> str:
    if WINDOWS:
        return (f"Windows is not letting the tool save in {folder}. If Windows Security showed a message about "
                "\"Controlled folder access\" or \"Unauthorized changes blocked\", open Windows Security, then Virus "
                "& threat protection, Manage ransomware protection, and allow the tool through (or ask IT). Then "
                f"start the tool again. ({error.strerror or error})")
    if MAC and isinstance(error, PermissionError):
        return (f"This Mac is not letting the tool use {folder}. Open System Settings, then Privacy & Security, "
                "Files and Folders, and turn on Documents for Terminal and for Month-end tool. Then start the tool "
                "again.")
    return (f"The tool cannot save in {folder} ({error.strerror or error}). Check that the disk is not full and "
            "the folder is not read-only, then start the tool again.")


def check_writable(folder: Path) -> None:
    probe = folder / f".write-test-{os.getpid()}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as error:
        raise Stop(cannot_write_message(folder, error)) from error


def _gigabytes(count: float) -> str:
    return f"{count / 1_000_000_000:.1f} GB"


def check_space(needed: int, where: Path | None = None) -> None:
    where = where or state_folder()
    while not where.exists() and where.parent != where:
        where = where.parent
    try:
        free = shutil.disk_usage(where).free
    except OSError:
        return
    if free < needed:
        raise Stop(f"The tool needs about {_gigabytes(needed)} of free space on this computer to install, and there "
                   f"is {_gigabytes(free)}. Free up some space (empty the Trash or Recycle Bin, or remove large files "
                   "you no longer need), then start the tool again.")


def system_version() -> tuple[int, int]:
    """This Mac's macOS version (13, 6), or (0, 0) elsewhere."""
    if not MAC:
        return (0, 0)
    parts = (platform.mac_ver()[0] or "0").split(".") + ["0"]
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return (0, 0)


def ocr_possible() -> tuple[bool, str]:
    """Whether the built-in text recognition can be installed here, and if not, the sentence that says so."""
    major, minor = system_version()
    if MAC and 0 < major < 14:
        return False, (f"Text recognition for scans and photos needs macOS 14 or later, and this Mac has macOS "
                       f"{major}.{minor}, so scans and photos are read by the AI reader instead. Updating macOS "
                       "(System Settings, General, Software Update) brings it back.")
    return True, ""


# uv's own words for what went wrong, sorted into what the person can do about it. The patterns
# come from uv 0.13's messages for each failure; tests/test_launcher.py holds the real messages,
# taken from runs that failed on purpose (offline, a refused or unknown proxy, a certificate from
# an unknown issuer, a folder that cannot be written to).
PROBLEMS: list[tuple[str, str]] = [
    ("proxy", r"\b407\b|proxy authentication|proxyauthrequired|unsuccessful tunnel|tunnel error: unsuccessful"),
    ("certificate", r"invalid peer certificate|unknownissuer|certificate verify failed|self[- ]signed certificate|"
                    r"certificate has expired|tls handshake|ssl error|handshake failure"),
    ("disk", r"no space left on device|not enough space on the disk|os error 28\b|os error 112\b"),
    ("network", r"dns error|failed to lookup address|could not resolve|connection refused|connection reset|"
                r"tcp connect error|network is unreachable|no such host|timed out|operation timed out|"
                r"network connectivity is disabled|offline mode"),
    ("blocked", r"access is denied|permission denied|os error 5\b|os error 13\b|being used by another process|"
                r"os error 32\b|operation not permitted"),
    ("network", r"error sending request|failed to fetch|failed to download|request failed after|connection closed"),
    ("platform", r"wheel for the current platform|no wheels with a matching|doesn't have a source distribution or "
                 r"wheel|none of them could be used|not supported on this platform"),
]
CONNECTION_PROBLEMS = {"proxy", "certificate", "network"}


def kind_of_problem(text: str) -> str:
    lowered = text.lower()
    for kind, pattern in PROBLEMS:
        if re.search(pattern, lowered):
            return kind
    return "other"


def problem_message(kind: str, needed: int = FIRST_INSTALL_BYTES) -> str:
    log = start_log()
    return {
        "proxy": ("This computer's network asks for a password before anything can be downloaded. Ask IT to let "
                  f"this computer reach {HOSTS_TO_ALLOW}, then start the tool again."),
        "certificate": ("A network filter is blocking the download of what the tool needs. Ask IT to allow "
                        f"{HOSTS_TO_ALLOW} for this computer, then start the tool again."),
        "network": ("The tool could not download what it needs. Check that this computer is connected to the "
                    f"internet and start the tool again. On a company network, IT may need to allow {HOSTS_TO_ALLOW}."),
        "disk": (f"This computer ran out of disk space while installing the tool. Free up about {_gigabytes(needed)} "
                 "(empty the Trash or Recycle Bin, or remove large files you no longer need) and start it again."),
        "blocked": ("Something on this computer is blocking the tool's files, often antivirus. Restart the computer "
                    f"and start the tool again. If that does not help, send IT the file {log}."),
        "platform": ("One of the parts the tool needs is not made for this computer's system. Updating the system "
                     f"usually fixes this; otherwise send IT the file {log}."),
        "other": f"The tool could not be installed. Send whoever supports the tool the file {log}.",
    }[kind]


def file_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _clean_environment() -> dict[str, str]:
    """This process's environment without VIRTUAL_ENV, which would point uv and the tool's Python at another one."""
    return {key: value for key, value in os.environ.items() if key != "VIRTUAL_ENV"}


def uv_environment() -> dict[str, str]:
    environment = _clean_environment()
    environment["UV_PROJECT_ENVIRONMENT"] = str(venv_folder())
    environment.setdefault("UV_SYSTEM_CERTS", "1")
    if WINDOWS:
        environment.setdefault("UV_LINK_MODE", "copy")
    return environment


QUIET_LINE = re.compile(r"^\s*[-+~] ")         # uv lists every package it adds or removes; not worth showing


def run_uv(uv: str, arguments: list[str], root: Path, out: Output) -> tuple[int, str]:
    """Run uv, showing its progress, and keep everything it says in the start log."""
    out.note(f"$ uv {' '.join(arguments)}")
    try:
        process = subprocess.Popen([uv, *arguments], cwd=root, env=uv_environment(), stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                                   encoding="utf-8", errors="replace")
    except OSError as error:
        out.note(f"could not run uv: {error}")
        return 1, f"could not run uv: {error}"
    said = []
    assert process.stdout is not None
    for line in process.stdout:
        said.append(line)
        if line.strip() and not QUIET_LINE.match(line):
            out.detail(line.rstrip())
        else:
            out.note(line)
    return process.wait(), "".join(said)


def sync(uv: str, root: Path, out: Output, ocr: bool, reinstall: bool = False) -> tuple[int, str]:
    arguments = ["sync", "--frozen", "--no-dev", "--project", str(root)]
    if ocr:
        arguments += ["--extra", "ocr"]
    if reinstall:
        arguments.append("--reinstall")
    return run_uv(uv, arguments, root, out)


CHECK_SCRIPT = r"""
import importlib, json, sys
bad = {}
for name in sys.argv[1].split(","):
    try:
        importlib.import_module(name)
    except BaseException as error:
        bad[name] = f"{type(error).__name__}: {error}"
ocr = ""
try:
    import onnxruntime, rapidocr
except BaseException as error:
    ocr = f"{type(error).__name__}: {error}"
print("MONTHEND-CHECK " + json.dumps({"bad": bad, "ocr": ocr}))
"""


def check_imports(root: Path) -> dict:
    """Load what the tool needs in its own Python: what does not load, and why text recognition does not, if it does not."""
    python = venv_python()
    if not python.exists():
        return {"bad": {"python": "the tool's Python is not installed"}, "ocr": "not installed"}
    try:
        done = subprocess.run([str(python), "-c", CHECK_SCRIPT, ",".join(REQUIRED_MODULES)], cwd=root,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                              env=_clean_environment())
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"bad": {"python": str(error)}, "ocr": "not checked"}
    for line in done.stdout.splitlines():
        if line.startswith("MONTHEND-CHECK "):
            return json.loads(line[len("MONTHEND-CHECK "):])
    return {"bad": {"python": (done.stderr or done.stdout).strip()[-500:] or "no answer"}, "ocr": "not checked"}


def ocr_problem_sentence(reason: str) -> str:
    """Why text recognition is not there, said plainly; scans and photos then go to the AI reader."""
    if WINDOWS and "dll load failed" in reason.lower():
        return ("Text recognition for scans and photos needs a free Microsoft component, the Visual C++ "
                "Redistributable, which IT can install. Until then scans and photos are read by the AI reader.")
    return ("Text recognition for scans and photos could not be installed on this computer, so they are read by "
            "the AI reader instead. Starting the tool again on an open internet connection usually brings it back.")


def ensure_packages(uv: str, root: Path, out: Output) -> dict:
    """Install the tool's Python packages, or bring them up to date, and make sure they load."""
    record = read_json(install_file())
    lock = file_hash(root / "uv.lock")
    have_python = venv_python().exists()
    same_lock = have_python and record.get("lock") == lock and record.get("complete", False)
    if not have_python:
        check_space(FIRST_INSTALL_BYTES)
        out.say("Getting the tool ready. The first time, this downloads about 250 MB and takes a few minutes.")
    elif not same_lock:
        check_space(UPDATE_BYTES)
        out.say("Bringing the tool up to date.")
    want_ocr, ocr_note = ocr_possible()

    code, said = sync(uv, root, out, ocr=want_ocr)
    with_ocr = want_ocr
    if code != 0 and kind_of_problem(said) in CONNECTION_PROBLEMS and same_lock:
        out.note("offline, and what is installed already matches this version: starting with it")
        return record
    if code != 0 and want_ocr:
        out.note("the install with text recognition did not finish; trying without it")
        code, said = sync(uv, root, out, ocr=False)
        with_ocr = False
        ocr_note = ocr_problem_sentence(said if code == 0 else "")
    if code != 0:
        kind = kind_of_problem(said)
        if kind in CONNECTION_PROBLEMS and have_python and record.get("lock") != lock:
            raise Stop("This version of the tool needs to download a few new parts. Connect this computer to the "
                       "internet and start the tool again.")
        raise Stop(problem_message(kind, FIRST_INSTALL_BYTES if not have_python else UPDATE_BYTES))

    changed = not same_lock or bool(re.search(r"^(Installed|Uninstalled) ", said, re.MULTILINE))
    if changed:
        check = check_imports(root)
        if check["bad"]:
            out.note(f"does not load: {check['bad']}")
            out.say("Repairing the tool's installation.")
            sync(uv, root, out, ocr=with_ocr, reinstall=True)
            check = check_imports(root)
            if check["bad"]:
                out.note(f"still does not load: {check['bad']}")
                raise Stop(problem_message("blocked"))
        if with_ocr and check.get("ocr"):
            ocr_note = ocr_problem_sentence(check["ocr"])
            out.note(f"text recognition does not load: {check['ocr']}")
        if ocr_note and ocr_note != record.get("ocr_note"):
            out.say(ocr_note)
        record.update({"lock": lock, "complete": True, "ocr": with_ocr and not check.get("ocr"),
                       "ocr_note": ocr_note, "root": str(root),
                       "installed": f"{dt.datetime.now():%Y-%m-%d %H:%M}"})
        write_json(install_file(), record)
    return record


# --------------------------------------------------------------------------- starting the server


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
    return True


def choose_port() -> int:
    """8501 if it is free, otherwise any free port: always given to the server, so it never moves by itself."""
    if port_is_free(FIRST_PORT):
        return FIRST_PORT
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((HOST, 0))
        return probe.getsockname()[1]


def spawn_tool(root: Path, port: int) -> subprocess.Popen:
    """Start the tool's web server in the background, with no window, writing to the tool log."""
    log = tool_log()
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists():
        try:
            os.replace(log, log.with_name("tool.previous.log"))
        except OSError:
            pass
    environment = _clean_environment()
    environment["PYTHONUTF8"] = "1"
    options: dict = {"cwd": root, "stdin": subprocess.DEVNULL, "env": environment, "close_fds": True}
    if WINDOWS:
        options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    with open(log, "ab") as output:
        return subprocess.Popen([str(venv_python()), "-m", "monthend.launcher", "serve", "--port", str(port)],
                                stdout=output, stderr=subprocess.STDOUT, **options)


def wait_until_up(process: subprocess.Popen, port: int, seconds: float = SERVER_WAIT_SECONDS) -> dict | None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if answers(port):
            for _ in range(50):
                info = read_json(running_file())
                if info.get("port") == port:
                    return info
                time.sleep(0.1)
            return {"pid": process.pid, "port": port, "url": f"http://{HOST}:{port}"}
        if process.poll() is not None:
            return None
        time.sleep(0.5)
    return None


def log_tail(lines: int = 30) -> str:
    try:
        return "\n".join(tool_log().read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def launch(uv: str, root: Path, out: Output, record: dict) -> dict:
    """Start the tool and wait for it to answer. A tool that will not start gets one repair and one more try."""
    for attempt in (1, 2):
        port = choose_port()
        out.say("Starting the month-end tool.")
        process = spawn_tool(root, port)
        info = wait_until_up(process, port)
        if info:
            return info
        if process.poll() is None:
            process.kill()
        out.note("the tool did not answer; its log ends:\n" + log_tail())
        if attempt == 1:
            check = check_imports(root)
            if not check["bad"]:
                break
            out.say("Repairing the tool's installation.")
            sync(uv, root, out, ocr=bool(record.get("ocr", True)), reinstall=True)
    raise Stop(f"The tool did not start. Send whoever supports the tool the file {tool_log()}.")


def serve(port: int) -> int:
    """Run the tool's web server (in the background, started by ``start``). Says where it is while it runs."""
    pid = os.getpid()
    write_json(running_file(), {"pid": pid, "process_started": process_started(pid), "port": port,
                                "url": f"http://{HOST}:{port}", "root": str(TOOL_ROOT),
                                "fingerprint": fingerprint(TOOL_ROOT),
                                "started": f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}"})
    atexit.register(forget_running, pid)
    from streamlit.web import cli as streamlit_cli

    sys.argv = ["streamlit", "run", str(TOOL_ROOT / "app" / "ui.py"), "--server.port", str(port),
                "--server.headless", "true"]
    try:
        return streamlit_cli.main() or 0
    except SystemExit as stopped:
        return int(stopped.code or 0)


def open_browser(url: str, out: Output) -> None:
    if os.environ.get("MONTHEND_NO_BROWSER"):
        out.note(f"not opening a browser (MONTHEND_NO_BROWSER): {url}")
        return
    try:
        opened = webbrowser.open(url)
    except Exception:
        opened = False
    if not opened:
        out.say(f"Open this address in your web browser: {url}")


# --------------------------------------------------------------------------- shortcuts


def write_stub(root: Path) -> Path:
    """A start file at a fixed place that starts the newest installed copy: the shortcuts point here."""
    stub = state_folder() / START_NAME
    target = root / START_NAME
    if WINDOWS:
        local = os.environ.get("LOCALAPPDATA", "")
        try:
            shown = "%LOCALAPPDATA%\\" + str(target.relative_to(local)) if local else str(target)
        except ValueError:
            shown = str(target)
        text = ("@echo off\r\nrem Starts the month-end tool installed on this computer. Made by the tool.\r\n"
                f"call \"{shown}\" %*\r\n")
        try:
            data = text.encode("oem")
        except (LookupError, UnicodeEncodeError):
            data = ("@echo off\r\nchcp 65001 >nul\r\n" + text.split("\r\n", 1)[1]).encode("utf-8")
        stub.write_bytes(data)
    else:
        quoted = str(target).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
        stub.write_text("#!/bin/bash\n# Starts the month-end tool installed on this computer. Made by the tool.\n"
                        f"exec \"{quoted}\" \"$@\"\n", encoding="utf-8")
        stub.chmod(0o755)
    return stub


def start_file_version() -> str:
    """The installed version the fixed start file starts (its folder's name under ``app``), or "" if none."""
    try:
        text = (state_folder() / START_NAME).read_bytes().decode("latin-1")     # the names in it are plain ASCII
    except OSError:
        return ""
    found = re.search(r"[\\/]app[\\/]([0-9a-f]{12})[\\/]" + re.escape(START_NAME), text)
    return found.group(1) if found else ""


WINDOWS_SHORTCUTS = r"""
$shell = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
  if (-not $folder) { continue }
  $path = Join-Path $folder ($env:MONTHEND_SHORTCUT + '.lnk')
  $link = $shell.CreateShortcut($path)
  $link.TargetPath = $env:MONTHEND_STUB
  $link.WorkingDirectory = $env:MONTHEND_STUB_FOLDER
  $link.Description = 'Start the month-end tool'
  $link.Save()
  Write-Output $path
}
"""

MAC_APP_SCRIPT = """try
	do shell script quoted form of "{stub}" & " --quiet"
on error message number code
	if code is not -128 then display dialog message buttons {{"OK"}} default button 1 with title "Month-end tool" with icon caution
end try
"""


def mac_app_path() -> Path:
    return Path.home() / "Applications" / f"{SHORTCUT_NAME}.app"


def make_shortcuts(stub: Path, out: Output) -> list[str]:
    """Windows: a Month-end tool icon on the desktop and in the Start menu. Mac: a Month-end tool app in Applications."""
    made: list[str] = []
    if WINDOWS:
        environment = dict(os.environ, MONTHEND_STUB=str(stub), MONTHEND_STUB_FOLDER=str(stub.parent),
                           MONTHEND_SHORTCUT=SHORTCUT_NAME)
        try:
            done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                   "-Command", WINDOWS_SHORTCUTS], env=environment, capture_output=True, text=True,
                                  timeout=120)
            made = [line.strip() for line in done.stdout.splitlines() if line.strip()]
            if done.returncode != 0:
                out.note(f"shortcuts: {done.stderr.strip()}")
        except (OSError, subprocess.TimeoutExpired) as error:
            out.note(f"shortcuts not made: {error}")
    elif MAC:
        app = mac_app_path()
        escaped = str(stub).replace("\\", "\\\\").replace('"', '\\"')
        try:
            app.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory() as folder:
                script = Path(folder) / "start.applescript"
                script.write_text(MAC_APP_SCRIPT.format(stub=escaped), encoding="utf-8")
                done = subprocess.run(["osacompile", "-o", str(app), str(script)], capture_output=True, text=True,
                                      timeout=120)
            if done.returncode == 0:
                made = [str(app)]
            else:
                out.note(f"app not made: {done.stderr.strip()}")
        except (OSError, subprocess.TimeoutExpired) as error:
            out.note(f"app not made: {error}")
    return made


def refresh_shortcuts(root: Path, out: Output) -> None:
    """Point the fixed start file at this copy; make the shortcuts the first time only (one deleted stays deleted)."""
    try:
        stub = write_stub(root)
    except OSError as error:
        out.note(f"start file not written: {error}")
        return
    record = read_json(install_file())
    if record.get("shortcuts"):
        return
    made = make_shortcuts(stub, out)
    if made:
        record["shortcuts"] = made
        write_json(install_file(), record)
        where = ("the Month-end tool icon on your desktop or in the Start menu" if WINDOWS
                 else "Month-end tool in Launchpad or your Applications folder")
        out.say(f"Next time, start the tool from {where}.")


def close_terminal_window_soon(out: Output) -> None:
    """On a Mac, close the Terminal window this start opened in, once its script has finished."""
    if not MAC or os.environ.get("TERM_PROGRAM") != "Apple_Terminal" or os.environ.get("MONTHEND_KEEP_WINDOW"):
        return
    try:
        tty = os.ttyname(sys.stdin.fileno())
    except OSError:
        return
    script = (f'delay 1\ntell application "Terminal"\nrepeat with w in windows\ntry\n'
              f'if tty of selected tab of w is "{tty}" then close w\nend try\nend repeat\nend tell')
    try:
        subprocess.Popen(["osascript", "-e", script], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as error:
        out.note(f"window left open: {error}")


# --------------------------------------------------------------------------- a start


def start(uv: str, from_download: bool = False, quiet: bool = False) -> int:
    out = Output(quiet)
    try:
        check_writable(state_folder())
        out.open_log()
        with StartLock() as mine:
            if not mine:
                out.say("The month-end tool is already starting. It will open in your browser.")
                info = wait_for_other_start()
                if not info:
                    raise Stop("The tool did not start. Double-click Start month-end tool again.")
                open_browser(info["url"], out)
                return EXIT_OK
            return _start(uv, from_download, out)
    except Stop as stop:
        out.fail(str(stop))
        return EXIT_STOPPED


def _start(uv: str, from_download: bool, out: Output) -> int:
    if from_download and older_than_installed(TOOL_ROOT):
        raise Stop(OLDER_COPY)                 # before anything is copied, and before the tool in use is closed
    if from_download:
        carry_over_earlier_version(TOOL_ROOT, out)
    root = install(TOOL_ROOT, out) if from_download else TOOL_ROOT
    installed = is_installed_copy(root)
    if installed:
        uv = _own_uv(root) or uv
    version = fingerprint(root)
    info = running_tool() or wait_for_silent_tool(out)
    if info:
        if info.get("fingerprint") == version:
            out.say("The month-end tool is already open. Showing it in your browser.")
            open_browser(info["url"], out)
            if installed:
                refresh_shortcuts(root, out)
            return EXIT_OK
        if month_in_progress(memory_folder()):
            out.say("An earlier copy of the tool is processing a month, so it stays open. This copy is used the "
                    "next time the tool starts.")
            open_browser(info["url"], out)
            if installed:
                refresh_shortcuts(root, out)      # so the next start, from the shortcuts, is this copy
            return EXIT_OK
        out.say("Closing the earlier copy of the tool.")
        stop_tool(info)
    elif read_json(running_file()):
        forget_running()                       # left by a tool that is no longer running (a restart, a crash)

    check_writable(memory_folder())
    record = ensure_packages(uv, root, out)
    info = launch(uv, root, out, record)
    if installed:
        tidy_installs(root, out)
        refresh_shortcuts(root, out)
    open_browser(info["url"], out)
    out.say("The month-end tool is open in your browser. Use Close the tool, at the bottom of its menu, when "
            "you are done.")
    if not out.quiet:
        close_terminal_window_soon(out)
    return EXIT_OK


def _own_uv(root: Path) -> str:
    """The uv that came with an installed copy, so nothing outside the install is needed to start it."""
    if WINDOWS:
        candidate = root / "uv" / "uv.exe"
    else:
        candidate = root / "uv" / platform.machine() / "uv"
    return str(candidate) if candidate.is_file() else ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="launcher", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    begin = commands.add_parser("start", help="Install if needed, make sure of what the tool needs, and open it.")
    begin.add_argument("--uv", default=shutil.which("uv") or "uv", help="The uv to install with.")
    begin.add_argument("--install", action="store_true", help="Started from an unzipped download: install it first.")
    begin.add_argument("--quiet", action="store_true", help="Say nothing unless the start stops (the Mac app).")
    run = commands.add_parser("serve", help="Run the tool's web server (started by start).")
    run.add_argument("--port", type=int, default=FIRST_PORT)
    commands.add_parser("stop", help="Close the running tool.")
    args = parser.parse_args(argv)
    if args.command == "start":
        return start(args.uv, from_download=args.install, quiet=args.quiet)
    if args.command == "serve":
        return serve(args.port)
    stopped = stop_tool()
    print("The month-end tool is closed." if stopped else "The month-end tool was not running.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
