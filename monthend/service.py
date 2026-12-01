"""The service layer: everything a front door needs, and nothing about how it is drawn.

The command line and the web app both call these functions. A hosted version would put the
same functions behind a web API. Every call that changes something takes the user's name,
so there is always a record of who did what.

A run happens in a background thread and writes its progress to its own folder. A page
that refreshes or reconnects just reads that folder again, so a stray click cannot stop or
restart a run.
"""

from __future__ import annotations

import datetime as dt
import getpass
import hashlib
import json
import posixpath
import re
import shutil
import threading
import time
import traceback
import uuid
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import files
from .cache import file_hash
from .engine import NoLedgerError, clinic_memory, memory_of, remember_outputs, run_month
from .intake import is_system_file
from .memory import Decision, LocalStore, clinics_in
from .outputs import write_outputs
from .results import FileChange, MonthResult
from .settings import Settings

# Open: still to fix, back every month. Accepted: left as it is on purpose, lower down the list. Disputed:
# taken up with the vendor, back every month. Resolved: dealt with outside the tool (a credit received,
# say), so stop reminding. None of them changes a figure.
ALLOWED_STATUSES = ["Open", "Accepted", "Disputed", "Resolved"]


def current_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


# --------------------------------------------------------------------------- what has been run


@dataclass
class MonthSummary:
    clinic_key: str              # folder name of the clinic's memory
    month: str
    stale: bool = False


def list_months(settings: Settings) -> list[MonthSummary]:
    """Every clinic and month that has been run, newest first."""
    store = LocalStore(settings.workspace / "clinics")
    found: list[MonthSummary] = []
    for clinic_key in clinics_in(store):
        memory = clinic_memory(settings, clinic_key)
        stale = set(memory.stale_months())
        found += [MonthSummary(clinic_key=clinic_key, month=month, stale=month in stale) for month in memory.months()]
    return sorted(found, key=lambda m: (m.month, m.clinic_key), reverse=True)


def load_result(settings: Settings, clinic: str, month: str) -> MonthResult | None:
    text = clinic_memory(settings, clinic).result_json(month)
    return MonthResult.model_validate_json(text) if text else None


def latest_result(settings: Settings) -> MonthResult | None:
    months = list_months(settings)
    return load_result(settings, months[0].clinic_key, months[0].month) if months else None


# --------------------------------------------------------------------------- the controller's decisions


def save_review(settings: Settings, result: MonthResult, identity: str, status: str, note: str, user: str = "") -> Decision:
    """Record the controller's status and note for one exception. Nothing is ever overwritten: this adds to the log."""
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"Status must be one of: {', '.join(ALLOWED_STATUSES)}.")
    finding = next((f for f in result.findings if f.identity == identity), None)
    if finding is None:
        raise ValueError("That exception is not in this month's results.")
    review_by = None
    if status == "Accepted":
        # An accepted item is not forgotten: it asks to be confirmed again after the review period.
        review_by = _add_months(result.period_end or dt.date.today(), settings.review_months)
    decision = Decision(
        kind="decision", identity=identity, status=status, note=note.strip(), facts_hash=finding.facts_hash,
        title=finding.title, by=user or current_user(), at=dt.datetime.now().replace(microsecond=0),
        month=result.month, review_by=review_by,
    )
    memory_of(settings, result).record(decision)
    return decision


def exclude_document(settings: Settings, result: MonthResult, file: str, reason: str, user: str = "") -> Decision:
    """Leave a document out of the month, with a reason that prints on the report. Apart from a new file, the one
    action that changes a figure."""
    if not reason.strip():
        raise ValueError("A reason is needed to exclude a document.")
    document = next((d for d in result.documents if d.file == file or Path(d.file).name == file), None)
    if document is None or not document.sha:
        raise ValueError(f"No document called {file} is in this month's results.")
    decision = Decision(
        kind="exclusion", identity=document.sha, note=reason.strip(),
        title=f"{document.vendor} {document.number} ({document.file})".strip(),
        by=user or current_user(), at=dt.datetime.now().replace(microsecond=0), month=result.month,
    )
    memory_of(settings, result).record(decision)
    return decision


def include_document(settings: Settings, result: MonthResult, file: str, user: str = "") -> None:
    """Undo an exclusion."""
    document = next((d for d in result.documents if d.file == file or Path(d.file).name == file), None)
    if document is None or not document.sha:
        raise ValueError(f"No document called {file} is in this month's results.")
    memory_of(settings, result).record(Decision(
        kind="exclusion_removed", identity=document.sha, title=document.file, by=user or current_user(),
        at=dt.datetime.now().replace(microsecond=0), month=result.month,
    ))


def excluded_files(settings: Settings, result: MonthResult) -> dict[str, str]:
    """File name -> reason, for the documents in this month that the controller has excluded."""
    exclusions = memory_of(settings, result).exclusions()
    return {d.file: exclusions[d.sha].note for d in result.documents if d.sha in exclusions}


def _add_months(date: dt.date, months: int) -> dt.date:
    index = date.month - 1 + months
    year, month = date.year + index // 12, index % 12 + 1
    return dt.date(year, month, min(date.day, 28))


# --------------------------------------------------------------------------- runs


@dataclass
class RunStatus:
    run_id: str
    state: str = "running"               # running, done, failed
    stage: str = "Starting"
    done: int = 0
    total: int = 0
    started: str = ""
    finished: str = ""
    error: str = ""
    clinic: str = ""
    clinic_key: str = ""
    month: str = ""
    outputs: dict[str, str] = field(default_factory=dict)


def _run_dir(settings: Settings, run_id: str) -> Path:
    return settings.workspace / "runs" / run_id


RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")


def where_now(settings: Settings, saved: str | Path) -> Path:
    """A location saved with a month, as it is on this computer now.

    A month's files that the tool keeps itself (its run's copy, under ``runs``) are found in
    the memory wherever the memory is now: moved out of the tool's folder, or copied to
    another computer. Anything else is where it was saved.
    """
    path = Path(saved)
    if path.exists():
        return path
    parts = PureWindowsPath(str(saved)).parts          # splits on / and \ alike, whichever computer saved it
    for index in range(len(parts) - 1, 0, -1):
        if parts[index - 1] == "runs" and RUN_ID.fullmatch(parts[index]):
            moved = settings.workspace.joinpath("runs", *parts[index:])
            return moved if moved.exists() else path
    return path


def new_run_folder(settings: Settings) -> tuple[str, Path]:
    """A fresh folder for a run. Uploaded files go in its ``inputs`` folder."""
    run_id = f"{dt.datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    folder = _run_dir(settings, run_id)
    (folder / "inputs").mkdir(parents=True, exist_ok=True)
    return run_id, folder


def _write_status(settings: Settings, status: RunStatus, must: bool = False) -> None:
    """Say where a run has got to. The screen reads this file about once a second.

    On Windows a file cannot be replaced at the instant something is reading it, so the write
    waits and tries again (see ``files``). A progress note that still cannot be written is let
    go: the next one will say more, and a note about progress must never fail the month it
    reports on. The last word on a run (``must``) is written whatever it takes.
    """
    path = _run_dir(settings, status.run_id) / "status.json"
    text = json.dumps(asdict(status))
    try:
        files.write_text(path, text)
    except OSError:
        if not must:
            return
        for _ in range(100):
            try:
                path.write_text(text, encoding="utf-8")
                return
            except OSError:
                time.sleep(0.1)


def get_status(settings: Settings, run_id: str) -> RunStatus | None:
    path = _run_dir(settings, run_id) / "status.json"
    for _ in range(20):     # the file is replaced as a whole; a look at it mid-replace is simply taken again
        try:
            text = path.read_text(encoding="utf-8")
            return RunStatus(**json.loads(text))
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, TypeError, OSError):
            time.sleep(0.02)
    return None


def run_now(settings: Settings, source: Path, run_id: str | None = None, refresh: bool = False,
            progress=None) -> tuple[MonthResult, dict[str, Path]]:
    """Run a month and write its outputs, in the calling thread. Used by the command line."""
    if run_id is None:
        run_id, _ = new_run_folder(settings)
    folder = _run_dir(settings, run_id)
    result = run_month(source, settings, progress=progress, refresh=refresh, staging=folder / "unpacked",
                       changes=file_changes(Path(source)))
    written = write_outputs(result, folder / "outputs")
    remember_outputs(settings, result, written)
    return result, written


def start_run(settings: Settings, source: Path, run_id: str | None = None, refresh: bool = False) -> str:
    """Start a run in the background and return its id straight away. Follow it with ``get_status``."""
    if run_id is None:
        run_id, _ = new_run_folder(settings)
    status = RunStatus(run_id=run_id, started=f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}")
    _write_status(settings, status)

    def progress(stage: str, done: int, total: int, detail: str) -> None:
        status.stage, status.done, status.total = stage, done, total
        _write_status(settings, status)

    def work() -> None:
        try:
            result, written = run_now(settings, source, run_id=run_id, refresh=refresh, progress=progress)
            status.clinic, status.clinic_key, status.month = result.clinic or result.entity, result.clinic_key, result.month
            status.outputs = {name: str(path) for name, path in written.items()}
            status.state, status.stage = "done", "Done"
        except NoLedgerError as error:
            status.state, status.error = "failed", str(error)
        except Exception as error:      # never leave a run looking as if it is still going
            status.state = "failed"
            status.error = f"{type(error).__name__}: {error}"
            try:
                (_run_dir(settings, run_id) / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            except OSError:
                pass
        status.finished = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}"
        _write_status(settings, status, must=True)

    threading.Thread(target=work, daemon=True, name=f"month-end-run:{run_id}").start()
    return run_id


def run_result(settings: Settings, run_id: str) -> MonthResult | None:
    path = _run_dir(settings, run_id) / "outputs" / "result.json"
    return MonthResult.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None


def rerun(settings: Settings, result: MonthResult) -> tuple[MonthResult, dict[str, Path]]:
    """Run a month again from the same files, so a decision or an exclusion shows in its outputs.

    Saved readings are used, so this takes a second or two and calls no AI.
    """
    source = where_now(settings, result.source)
    if not source.exists():
        raise FileNotFoundError(
            f"The files for {result.month_label} are no longer at {source}. Add them again on the Add files page.")
    return run_now(settings, source)


def stash_uploads(settings: Settings, files: list[tuple[str, bytes]]) -> tuple[str, Path]:
    """Put uploaded files in a new run folder and return (run id, what to run): the folder, or the zip if that is all there is."""
    from pathlib import PurePosixPath

    run_id, folder = new_run_folder(settings)
    inputs = folder / "inputs"
    for name, data in files:
        parts = [part for part in PurePosixPath(name.replace("\\", "/")).parts if part not in {"", ".", "..", "/"}]
        target = inputs.joinpath(*parts) if parts else inputs / "file"
        counter = 1
        while target.exists():          # two files with the same name: keep both
            target = target.with_name(f"{target.stem}_{counter}{target.suffix}")
            counter += 1
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    only = [path for path in inputs.rglob("*") if path.is_file()]
    if len(only) == 1 and only[0].suffix.lower() == ".zip":
        return run_id, only[0]
    return run_id, inputs


def stash_folder(settings: Settings, source: Path) -> tuple[str, Path]:
    """Copy a month's folder (or a zip of it) into a new run folder and return (run id, what to run).

    The run reads the tool's own copy, now and whenever the month is run again, so the
    folder it came from can be moved or deleted afterwards.
    """
    run_id, folder = new_run_folder(settings)
    target = folder / "inputs" / source.name
    if source.is_dir():
        shutil.copytree(source, target)
    else:
        shutil.copy2(source, target)
    return run_id, target


# --------------------------------------------------------------------------- a file added or replaced later

ADDED_FOLDER = "Added later"        # where files added after the month was processed sit in its copy
CHANGES_FILE = "changes.json"       # in a run's folder: the files added or replaced to make it


def _name_in_zip(member: zipfile.ZipInfo) -> str:
    """The name a zip's file is read by once the zip is unpacked, or "" for one the month never reads: a folder, a
    system file, or a name that would land outside the folder (``intake.unzip_safely`` skips those too)."""
    name = posixpath.normpath(member.filename.replace("\\", "/"))
    if (member.is_dir() or name in {".", ".."} or name.startswith(("/", "../")) or PureWindowsPath(name).drive
            or is_system_file(PurePosixPath(name))):
        return ""
    return name


def _month_hashes(source: Path) -> dict[str, str]:
    """Every file in a month's own copy, as {sha256: the name the month reads it by}, a zip's contents included."""
    found: dict[str, str] = {}

    def from_zip(archive: Path, prefix: str) -> None:
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                name = _name_in_zip(member)
                if name:
                    found.setdefault(hashlib.sha256(bundle.read(member)).hexdigest(), f"{prefix}{name}")

    if source.is_file():
        from_zip(source, "")
        return found
    for path in sorted(source.rglob("*")):
        relative = PurePosixPath(path.relative_to(source).as_posix())
        if not path.is_file() or is_system_file(relative):
            continue
        found.setdefault(file_hash(path), str(relative))
        if path.suffix.lower() == ".zip":
            try:
                from_zip(path, f"{relative.with_suffix('')}/")
            except zipfile.BadZipFile:
                pass
    return found


def _holds(source: Path, name: str) -> bool:
    """True when ``name`` is one of the month's own files, inside its folder: not inside a zip within it."""
    if source.is_file():
        with zipfile.ZipFile(source) as bundle:
            return any(_name_in_zip(member) == name for member in bundle.infolist())
    target = (source / name).resolve()
    return target.is_file() and source.resolve() in target.parents


def _unzip_except(archive: Path, destination: Path, leave_out: str) -> Path:
    """Unpack a month given as a zip into a new run's copy, as ``intake.unzip_safely`` does, without ``leave_out``.

    The file being replaced is simply not copied: nothing is deleted, here or anywhere else.
    """
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            name = _name_in_zip(member)
            if not name or name == leave_out:
                continue
            target = (destination / Path(*PurePosixPath(name).parts)).resolve()
            if root not in target.parents:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(member) as data, open(target, "wb") as sink:
                shutil.copyfileobj(data, sink)
    return destination


def _run_folder_of(source: Path) -> Path | None:
    """The run folder whose ``inputs`` hold this month's copy of its files, if the tool keeps them."""
    for folder in [source, *source.parents]:
        if folder.parent.name == "runs" and RUN_ID.fullmatch(folder.name):
            return folder
    return None


def file_changes(source: Path) -> list[FileChange]:
    """The files added to a month, or put in place of others, since it was first processed: none for most months."""
    folder = _run_folder_of(source)
    path = folder / CHANGES_FILE if folder else None
    if path is None or not path.exists():
        return []
    return [FileChange(**change) for change in json.loads(path.read_text(encoding="utf-8"))]


def add_files(settings: Settings, result: MonthResult, chosen: list[tuple[str, bytes]], replaces: str = "",
              user: str = "") -> tuple[str, Path]:
    """Copy a month's files into a new run with files added, or one put in place of another; return (run id, what to run).

    The run it starts from is not touched: its files are copied, never changed, so the month can go
    back to them (see ``earlier_files``). A replaced file is left out of the copy, and the change is
    recorded with who made it and when; the workbook's Run notes tab prints it. Nothing is deleted.
    A file that is already in the month, byte for byte, is refused rather than counted twice. Every
    refusal comes before anything is made.
    """
    source = where_now(settings, result.source)
    if not source.exists():
        raise FileNotFoundError(f"{result.month_label}'s files are no longer at {source}. Add them again on the "
                                "Add files page.")
    chosen = [(name, data) for name, data in chosen if data]
    if not chosen:
        raise ValueError("Choose a file to add.")
    if replaces and len(chosen) != 1:
        raise ValueError("Put one file in place of another at a time.")
    have = _month_hashes(source)
    for name, data in chosen:
        already = have.get(hashlib.sha256(data).hexdigest())
        if already:
            raise ValueError(f"{PurePosixPath(name).name} is already in {result.month_label}'s files, as {already}. "
                             "Nothing was added.")
    if replaces and replaces not in have.values():
        raise ValueError(f"{replaces} is not one of {result.month_label}'s files.")
    if replaces and not _holds(source, replaces):
        raise ValueError(f"{replaces} came inside a zip, so it cannot be replaced on its own. Add the month's files "
                         "again on the Add files page, with the new copy in place of the old.")

    run_id, folder = new_run_folder(settings)
    inputs = folder / "inputs"
    if source.is_dir():
        left_out = (source / replaces).resolve() if replaces else None
        root = inputs / source.name
        shutil.copytree(source, root, ignore=lambda where, names: [
            name for name in names if left_out is not None and (Path(where) / name).resolve() == left_out])
    else:
        root = _unzip_except(source, inputs / source.stem, leave_out=replaces)
    added = []
    for name, data in chosen:
        target = root / ADDED_FOLDER / (PurePosixPath(name.replace("\\", "/")).name or "file")
        counter = 1
        while target.exists():
            target = target.with_name(f"{target.stem}_{counter}{target.suffix}")
            counter += 1
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        added.append(target.relative_to(root).as_posix())
    change = FileChange(at=f"{dt.datetime.now():%Y-%m-%d %H:%M}", by=user or current_user(), added=added,
                        replaced=replaces, based_on=str(source))
    history = file_changes(source) + [change]
    files.write_text(folder / CHANGES_FILE, json.dumps([c.model_dump() for c in history], indent=1))
    return run_id, root


def earlier_files(settings: Settings, result: MonthResult) -> Path | None:
    """The month's files as they were before the last file was added or replaced, if they are still kept."""
    if not result.changes:
        return None
    path = where_now(settings, result.changes[-1].based_on)
    return path if path.exists() else None


# --------------------------------------------------------------------------- a month's files


def output_names(result: MonthResult) -> dict[str, str]:
    clinic = "".join(ch for ch in (result.clinic.split()[0] if result.clinic else "Clinic") if ch.isalnum())
    return {"workbook": f"Tracking_Workbook_{clinic}_{result.month}.xlsx",
            "report": f"Vendor_Spend_Report_{clinic}_{result.month}.pdf"}


def month_output(settings: Settings, result: MonthResult, name: str) -> bytes | None:
    """The month's completed workbook ("workbook") or one-page report ("report"), as last produced."""
    stored = {"workbook": "workbook.xlsx", "report": "report.pdf"}[name]
    return memory_of(settings, result).output(result.month, stored)


def source_path(settings: Settings, result: MonthResult, file: str | None) -> Path | None:
    """Where a source document is on this computer, if it still is: this month's files first, then earlier months'."""
    if not file:
        return None
    file = re.sub(r"#p\d+$", "", file)        # the second invoice in a file is that file, at a later page
    seen = 0
    current: MonthResult | None = result
    while current is not None and seen < 12:
        for row in current.inventory:
            if row.path and (row.name == file or Path(row.name).name == Path(file).name):
                path = where_now(settings, row.path)
                if path.exists():
                    return path
        seen += 1
        earlier = current.previous_month
        current = load_result(settings, current.clinic_key or current.clinic, earlier) if earlier else None
    return None


def is_stale(settings: Settings, result: MonthResult) -> bool:
    """True when an earlier month has been run again since this one was built on it."""
    return result.month in memory_of(settings, result).stale_months()


# --------------------------------------------------------------------------- this computer


@dataclass
class Check:
    label: str
    value: str
    ok: bool
    needed: bool = True          # False: the tool works without it


def environment(settings: Settings) -> list[Check]:
    """What `monthend doctor` and the app's Set up page show."""
    import sys

    from .readers import ocr

    tesseract = ocr.tesseract_path()
    problem = ocr.rapidocr_problem()
    rapid = not problem
    writable = True
    try:
        settings.workspace.mkdir(parents=True, exist_ok=True)
        probe = settings.workspace / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        writable = False
    return [
        Check("Python", sys.version.split()[0], sys.version_info >= (3, 11)),
        Check("Workspace folder", str(settings.workspace) + ("" if writable else " (cannot be written to)"), writable),
        Check("AI reader", "on" if settings.ai_enabled else
              "switched off in settings: no document is sent to the AI service, and no saved AI reading is used",
              settings.ai_enabled, needed=False),
        Check("AI key", "found" if settings.api_key_present else
              "not set: scanned invoices, photos and contracts will get a local reading only, and say so", settings.api_key_present,
              needed=settings.ai_enabled),
        Check("AI model", settings.model, True),
        Check("Portable OCR (RapidOCR)", "ready" if rapid else ocr.rapidocr_missing(problem), rapid,
              needed=settings.ocr_enabled and not tesseract),
        Check("Tesseract OCR", tesseract or "not installed (not needed when RapidOCR is ready)", bool(tesseract),
              needed=settings.ocr_enabled and not rapid),
        _ocr_in_use(settings, ocr.default_engine()),
    ]


def _ocr_in_use(settings: Settings, engine: str | None) -> Check:
    if not settings.ocr_enabled:
        return Check("Local OCR in use", "switched off in settings: scans and photos are not read on this computer"
                     + ("" if settings.ai_enabled else ", and with the AI reader off too they are not read at all"),
                     False, needed=False)
    return Check("Local OCR in use", engine or
                 "none: scans and photos are read by AI only, and only from a folder named invoices, contracts or bank statements",
                 bool(engine))


def save_switch(name: str, on: bool) -> Path:
    """Switch the AI reader (``settings.AI_SWITCH``) or local OCR (``settings.OCR_SWITCH``) on or off on this computer.

    Kept in this computer's settings file (see ``save_setting``), so it holds for every run until changed.
    """
    from .settings import AI_SWITCH, OCR_SWITCH

    if name not in {AI_SWITCH, OCR_SWITCH}:
        raise ValueError(f"Not a reading switch: {name}")
    return save_setting(name, "1" if on else "0")


def _setting_name(line: str) -> str:
    """The name a settings line sets: "NAME=value", or "export NAME=value" as a shell writes it."""
    name = line.split("=", 1)[0].strip()
    return name[len("export "):].strip() if name.startswith("export ") else name


def save_setting(name: str, value: str) -> Path:
    """Write one setting to this computer's settings file for the tool, keeping every other line in it.

    Never to the memory, the outputs or the repository. The file is in the computer's
    settings folder for applications, which is not synced, and only its owner can read it.
    """
    import os

    from .settings import OLD_SETTINGS, settings_file, write_private

    path = settings_file()
    # The first time, an earlier version's file (in the tool's folder) is carried across whole.
    start = path if path.exists() or os.environ.get("MONTHEND_SETTINGS_FOLDER", "").strip() else OLD_SETTINGS
    lines = start.read_text(encoding="utf-8").splitlines() if start.exists() else []
    lines = [line for line in lines if _setting_name(line) != name]
    lines.append(f"{name}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    write_private(path, "\n".join(lines) + "\n")
    os.environ[name] = value
    return path


def save_api_key(key: str) -> Path:
    """Save the AI key in this computer's settings file for the tool (see ``save_setting``)."""
    key = key.strip()
    if not key or any(ch.isspace() for ch in key):
        raise ValueError("That does not look like a key.")
    return save_setting("ANTHROPIC_API_KEY", key)
