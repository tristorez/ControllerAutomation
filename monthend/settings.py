"""Settings come from the environment (and ``.env`` files), never from code.

That keeps secrets out of the repository and lets a hosted version supply the same values
from its own configuration.

Where things are kept does not depend on where the tool's folder is. Its memory is a
"Month-end close" folder in the user's Documents, the same whichever copy of the tool is
started, so the tool's folder can be moved, replaced by a newer version or deleted. This
computer's own settings, such as the AI key, are in the computer's settings folder for
applications, which is never synced. Earlier versions kept both inside the tool's folder:
the first start of this one copies them across and leaves the originals where they were.
"""

from __future__ import annotations

import os
import shutil
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEMORY_NAME = "Month-end close"            # the memory's folder, in Documents
SETTINGS_NAME = "MonthEndTool"             # this computer's settings for the tool (the Windows launcher keeps Python there too)
OLD_MEMORY = PROJECT_ROOT / "workspace"    # where earlier versions kept the memory...
OLD_SETTINGS = PROJECT_ROOT / ".env"       # ...and the AI key
MOVED_NOTE = "MOVED.txt"                   # left in the old memory once it has been copied

_carrying = threading.Lock()


def documents_folder() -> Path:
    """The user's Documents folder, where the computer really keeps it (Windows may have moved it into OneDrive)."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                value, _ = winreg.QueryValueEx(key, "Personal")
            found = Path(os.path.expandvars(value))
            if found.is_absolute():
                return found
        except OSError:
            pass
    return Path.home() / "Documents"


def default_workspace() -> Path:
    """Where the tool keeps its memory unless told otherwise."""
    return documents_folder() / MEMORY_NAME


def settings_folder() -> Path:
    """This computer's own settings for the tool, such as the AI key: never in a folder that is synced or shared."""
    chosen = os.environ.get("MONTHEND_SETTINGS_FOLDER", "").strip()
    if chosen:
        return Path(chosen)
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / SETTINGS_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / SETTINGS_NAME
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / SETTINGS_NAME


def settings_file() -> Path:
    return settings_folder() / ".env"


def _holds_files(folder: Path) -> bool:
    try:
        return folder.is_dir() and any(path.is_file() for path in folder.rglob("*"))
    except OSError:
        return False


def carry_over_memory(old: Path, new: Path) -> bool:
    """Copy the memory an earlier version kept inside the tool's folder to where it is kept now. True if copied.

    Never copies over a memory that already holds something. The old folder stays where it
    was, with a note saying where the memory went, so it is never copied twice (not even if
    the new folder is later emptied). If the copy cannot be made, nothing is half done.
    """
    with _carrying:
        if not _holds_files(old) or (old / MOVED_NOTE).exists() or _holds_files(new):
            return False
        staging = new.with_name(f"{new.name} (being copied {os.getpid()})")
        try:
            shutil.rmtree(staging, ignore_errors=True)
            shutil.copytree(old, staging)
            if _holds_files(new):             # another start of the tool got there first
                shutil.rmtree(staging, ignore_errors=True)
                return False
            if new.exists():
                shutil.rmtree(new)            # empty folders only
            staging.rename(new)
        except OSError:
            shutil.rmtree(staging, ignore_errors=True)
            return False
        try:
            (old / MOVED_NOTE).write_text(
                f"The month-end tool's memory is now kept in:\n\n    {new}\n\n"
                "This folder is the copy it was taken from. The tool no longer uses it, and it can be deleted once "
                "the tool shows your months.\n", encoding="utf-8")
        except OSError:
            pass                              # the copy is made; the note is a courtesy
        return True


def carry_over_settings(old: Path, new: Path) -> bool:
    """Copy an earlier version's settings file to where it is kept now, every line of it. True if copied.

    The old file stays where it was (it is still read, after the new one).
    """
    with _carrying:
        if new.exists() or not old.is_file():
            return False
        try:
            new.parent.mkdir(parents=True, exist_ok=True)
            write_private(new, old.read_text(encoding="utf-8"))
        except OSError:
            return False
        return True


writing = threading.RLock()     # one write of a settings file at a time; hold it across a read and its write


def write_private(path: Path, text: str) -> None:
    """Write a file only its owner can read (it may hold a key), whole or not at all.

    The text goes into a new owner-only file beside it, which then takes the old one's place: a
    write that fails (a full disk, say) leaves the file as it was, and a file that others could
    read before (one made by hand) is owner-only after.
    """
    with writing:
        temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            temporary.unlink()              # left by a write that was cut off
        except FileNotFoundError:
            pass
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
        except BaseException:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise


def load_env() -> None:
    """Load the settings files, without overriding real environment values; for each value the first file wins.

    This computer's settings for the tool come first, then a ``.env`` in the current folder or
    the tool's folder (where earlier versions kept it, and where a developer may keep one).
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    loaded: set[Path] = set()
    for candidate in (settings_file(), Path.cwd() / ".env", OLD_SETTINGS):
        try:
            if candidate.is_file() and candidate.resolve() not in loaded:
                loaded.add(candidate.resolve())
                load_dotenv(candidate, override=False)
        except OSError:
            continue


@dataclass(frozen=True)
class Settings:
    workspace: Path              # the tool's memory, run folders and cached readings
    model: str                   # the AI model used to read scans, photos and contracts
    api_key_present: bool
    use_ai: bool                 # AI calls may be made: a key is present and the AI reader is switched on
    ai_enabled: bool             # the AI reader is switched on; off, no AI reading is used at all, saved or new
    ocr_enabled: bool            # local OCR is switched on; off, scans and photos are not read on this computer
    max_ai_parallel: int         # how many AI calls may run at once
    ai_timeout_seconds: float    # limit for one AI call
    ai_stage_seconds: float      # limit for the whole AI reading stage
    currency: str = "CAD"        # the Default currency: the ledger's, and an invoice's when it names none


def chosen_workspace() -> Path:
    """The memory, unless one is named: the folder in Documents, with an earlier version's memory copied in first.

    If that copy cannot be made, the earlier memory stays in use where it is, so nothing is lost.
    """
    new = default_workspace()
    carry_over_memory(OLD_MEMORY, new)
    if not _holds_files(new) and _holds_files(OLD_MEMORY) and not (OLD_MEMORY / MOVED_NOTE).exists():
        return OLD_MEMORY
    return new


AI_SWITCH = "MONTHEND_USE_AI"      # 0 switches the AI reader off
OCR_SWITCH = "MONTHEND_USE_OCR"    # 0 switches local OCR off
CURRENCY_SETTING = "MONTHEND_CURRENCY"   # the Default currency, a three-letter code; CAD unless set


def default_currency(value: str | None = None) -> str:
    """The Default currency as a code: ``value``, or else the setting. "usd" is USD; anything not three letters is CAD."""
    from .currency import DEFAULT, clean     # standard library only, like this module

    return clean(os.environ.get(CURRENCY_SETTING) if value is None else value, DEFAULT)


def switched_on(name: str) -> bool:
    """A setting that is on unless it says otherwise: MONTHEND_USE_AI=0 (or false, no, off) switches the AI reader off."""
    return os.environ.get(name, "1").strip().lower() not in {"0", "false", "no", "off"}


def get_settings(workspace: Path | str | None = None, use_ai: bool | None = None,
                 ai_enabled: bool | None = None, ocr_enabled: bool | None = None, currency: str | None = None) -> Settings:
    """The settings for a run.

    Two switches turn off everything that reads by machine learning. ``MONTHEND_USE_AI=0``
    switches off the AI reader: no document is sent to the AI service, and no AI reading
    saved on an earlier run is used. ``MONTHEND_USE_OCR=0`` switches off local OCR: scans
    and photos are not read on this computer. With both off, only typed PDFs and
    spreadsheets are read, and every scan or photo is listed as not read. Both are on the
    Set up page, and kept in this computer's settings file.

    ``use_ai=False`` is narrower: no AI calls are made, but saved AI readings are still used
    (the tests reproduce a month that way, with no key and no network).

    ``MONTHEND_CURRENCY`` is the Default currency (CAD unless set): the currency the ledger is
    kept in, and the one an invoice is taken to be in when it does not say.
    """
    if not os.environ.get("MONTHEND_SETTINGS_FOLDER", "").strip():
        carry_over_settings(OLD_SETTINGS, settings_file())
    load_env()
    key = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
    named = workspace or os.environ.get("MONTHEND_WORKSPACE", "").strip()
    chosen = Path(named).expanduser() if named else chosen_workspace()      # "~/Month-end close" is in the home folder
    ai_on = switched_on(AI_SWITCH) if ai_enabled is None else ai_enabled
    ocr_on = switched_on(OCR_SWITCH) if ocr_enabled is None else ocr_enabled
    return Settings(
        workspace=chosen if chosen.is_absolute() else (Path.cwd() / chosen),
        model=os.environ.get("MONTHEND_MODEL", "claude-opus-5-5").strip() or "claude-opus-5-5",
        api_key_present=key,
        use_ai=key and ai_on and (use_ai is None or use_ai),
        ai_enabled=ai_on,
        ocr_enabled=ocr_on,
        max_ai_parallel=int(os.environ.get("MONTHEND_AI_PARALLEL", "4")),
        ai_timeout_seconds=float(os.environ.get("MONTHEND_AI_TIMEOUT", "60")),
        ai_stage_seconds=float(os.environ.get("MONTHEND_AI_STAGE_LIMIT", "240")),
        currency=default_currency(currency),
    )
