"""The service layer: everything a front door needs, and nothing about how it is drawn.

The command line and the web app both call these functions. A hosted version would put the
same functions behind a web API. Every call that changes something takes the user's name,
so there is always a record of who did what.

A run happens in a background thread and writes its progress to its own folder. A page
that refreshes or reconnects just reads that folder again, so a stray click cannot stop or
restart a run.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import getpass
import hashlib
import json
import os
import posixpath
import re
import shutil
import threading
import time
import traceback
import uuid
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from decimal import Decimal

from . import currency, files
from .cache import file_hash
from .dates import parse_date
from .engine import STORED_OUTPUTS, NoLedgerError, clinic_memory, memory_of, remember_outputs, run_month
from .intake import CannotOpenFiles, is_system_file, unzip_safely
from .memory import Decision, LocalStore, clinics_in
from .models import ACCEPTED, WAITING, status_now
from .money import fmt, parse_money
from .names import vendor_key
from .outputs import output_names, write_outputs  # noqa: F401  (output_names: the app names its downloads with it)
from .results import FileChange, MonthResult
from .settings import Settings
from .text import printable

# What the controller can record about an exception, with her explanation. Waiting: she has looked, and
# the fix is not in yet; it comes back every month. Accepted: it stands as it is; it moves down her list.
# Neither changes a figure: a file does that (add, replace, leave out, or her own figures for an invoice).
ALLOWED_STATUSES = [WAITING, ACCEPTED]


def current_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


def _record(settings: Settings, result: MonthResult, user: str, **fields) -> Decision:
    """Add one entry to the clinic's log of decisions, saying who made it and when, and return it."""
    decision = Decision(**fields, by=user or current_user(), at=dt.datetime.now().replace(microsecond=0),
                        month=result.month)
    memory_of(settings, result).record(decision)
    return decision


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
    """A month's saved result; None when there is none, or it cannot be read (see ``result_unreadable``)."""
    text = clinic_memory(settings, clinic).result_json(month)
    if not text:
        return None
    try:
        return MonthResult.model_validate_json(text)
    except ValueError:
        return None


def result_busy(settings: Settings, clinic: str, month: str) -> bool:
    """True when a month's saved result is there but could not be opened just now (another program holding it, say).
    Nothing is wrong with it: it opens again once that program lets go."""
    memory = clinic_memory(settings, clinic)
    return memory.result_json(month) is None and memory.could_not_read("months", month, "result.json")


def result_unreadable(settings: Settings, clinic: str, month: str) -> bool:
    """True when a month has a saved result that cannot be read: damaged, or saved by a version of the tool that
    wrote it differently. Processing the month's files again replaces it."""
    text = clinic_memory(settings, clinic).result_json(month)
    if not text:
        return False
    try:
        MonthResult.model_validate_json(text)
    except ValueError:
        return True
    return False


def latest_result(settings: Settings) -> MonthResult | None:
    """The month processed most recently, whichever clinic or month it is: the one the command line's note and exclude
    act on. Not the newest month of the clinic named last: with several clinics that is often another clinic's."""
    results = (load_result(settings, item.clinic_key, item.month) for item in list_months(settings))
    return max((result for result in results if result is not None), key=lambda result: result.run_at, default=None)


# --------------------------------------------------------------------------- the controller's decisions


def save_review(settings: Settings, result: MonthResult, identity: str, status: str, note: str, user: str = "") -> Decision:
    """Record that an exception is Waiting or Accepted, with the controller's explanation, which is required: it prints
    with the exception. The words earlier versions used are taken as today's (Open and Disputed are Waiting, Resolved
    is Accepted). Nothing is ever overwritten: this adds to the log."""
    status = status_now(status)
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"Choose {WAITING} or {ACCEPTED}.")
    note = printable(note).strip()
    if not note:
        raise ValueError("Write an explanation first. It prints with the exception, in the workbook and on the report.")
    finding = next((f for f in result.findings if f.identity == identity), None)
    if finding is None:
        raise ValueError("That exception is not in this month's results.")
    return _record(settings, result, user, kind="decision", identity=identity, status=status, note=note,
                   facts_hash=finding.facts_hash, title=finding.title)


def exclude_document(settings: Settings, result: MonthResult, file: str, reason: str, user: str = "") -> Decision:
    """Leave a document out of the month, with a reason that prints on the report. Like adding a file or correcting
    an invoice's figures, it changes a figure, so it needs a reason."""
    if not reason.strip():
        raise ValueError("A reason is needed to exclude a document.")
    sha, title = _file_to_leave_out(result, file)
    return _record(settings, result, user, kind="exclusion", identity=sha, note=printable(reason).strip(), title=title)


def _named(items, file: str, name_of, folders_may_differ: bool = False):
    """The one of ``items`` that ``file`` names: the one called exactly that; failing that, the only one whose name
    without its folder is ``file`` (or, with ``folders_may_differ``, is ``file``'s without its folder). None when no
    item, or more than one, has that name: a file added later may share its name with one in another folder
    (scanners use scan0013.pdf again), and the two are never taken for each other."""
    items = list(items)
    exact = next((item for item in items if name_of(item) == file), None)
    if exact is not None:
        return exact
    bare = Path(file).name if folders_may_differ else file
    found = [item for item in items if Path(name_of(item)).name == bare]
    return found[0] if len(found) == 1 else None


def _file_to_leave_out(result: MonthResult, file: str) -> tuple[str, str]:
    """(hash, what it is in words) for an invoice or a contract file of this month that can be left out."""
    document = _named(result.documents, file, lambda d: d.file)
    if document is not None and document.sha:
        return document.sha, f"{document.vendor} {document.number} ({document.file})".strip()
    contract = _named((c for c in result.contracts if c.sha), file, lambda c: c.file)
    if contract is not None:
        return contract.sha, f"Contract file {contract.file} ({contract.vendor})"
    raise ValueError(f"No document called {file} is in this month's results.")


def include_document(settings: Settings, result: MonthResult, file: str, user: str = "") -> None:
    """Undo an exclusion. A contract left out is no longer among the month's contracts, so it is found by its file."""
    try:
        sha, _ = _file_to_leave_out(result, file)
    except ValueError:
        left_out = [(finding.facts.get("sha", ""), ref.file) for finding in result.findings
                    if finding.rule == "contract_left_out" for ref in finding.sources if ref.file]
        sha = (_named(left_out, file, lambda pair: pair[1]) or ("", ""))[0]
        if sha not in memory_of(settings, result).exclusions():
            raise
    _record(settings, result, user, kind="exclusion_removed", identity=sha, title=file)


def excluded_files(settings: Settings, result: MonthResult) -> dict[str, str]:
    """File name -> reason, for the documents in this month that the controller has excluded."""
    exclusions = memory_of(settings, result).exclusions()
    left = {d.file: exclusions[d.sha].note for d in result.documents if d.sha in exclusions}
    for finding in result.findings:           # a contract left out is no longer among the contracts: its note says which
        sha = finding.facts.get("sha", "") if finding.rule == "contract_left_out" else ""
        if sha in exclusions and finding.sources and finding.sources[0].file:
            left[finding.sources[0].file] = exclusions[sha].note
    return left


# --------------------------------------------------------------------------- the controller's corrections


def check_figures(subtotal: str, tax: str, other_tax: str, total: str, date: str = "", number: str = "",
                  vendor: str = "", need_vendor: bool = False) -> dict[str, str]:
    """An invoice's figures as the controller typed them, checked the way any reading is: they must add up.

    Returns them as text, ready to keep. Raises ValueError with the reason, in her words.
    """
    amounts = {}
    for name, label, text, needed in (("subtotal", "the amount before tax", subtotal, True), ("tax", "the HST or GST", tax, False),
                                      ("other_tax", "the other tax", other_tax, False), ("total", "the total", total, True)):
        text = (text or "").strip()
        value = parse_money(text) if text else (None if needed else Decimal("0.00"))
        if value is None:
            raise ValueError(f"Enter {label}, as an amount such as 1,234.56." if not text else
                             f"{text} is not an amount: enter {label} such as 1,234.56.")
        amounts[name] = value
    added = amounts["subtotal"] + amounts["tax"] + amounts["other_tax"]
    if added != amounts["total"]:
        raise ValueError(f"The figures do not add up: {fmt(amounts['subtotal'])} before tax, plus {fmt(amounts['tax'])} "
                         f"and {fmt(amounts['other_tax'])} of tax, is {fmt(added)}, not {fmt(amounts['total'])}.")
    when = parse_date(date.strip()) if date and date.strip() else None
    if date and date.strip() and when is None:
        raise ValueError(f"{date} is not a date: enter it as 2026-09-15.")
    if need_vendor and not vendor.strip():
        raise ValueError("Enter the vendor's name.")
    figures = {name: str(value) for name, value in amounts.items()}
    figures.update(number=printable(number).strip(), vendor=printable(vendor).strip(),
                   date=when.isoformat() if when else "")
    return figures


def _file_sha(settings: Settings, result: MonthResult, file: str) -> str:
    """The hash a correction is filed under: the invoice's own (each invoice in a file of several has its own), or,
    for a file the tool could not read, the file's."""
    document = _named((d for d in result.documents + result.failed_documents if d.sha), file, lambda d: d.file)
    if document is not None:
        return document.sha
    row = _named(result.inventory, file, lambda row: row.name)
    if row is not None and row.sha:
        return row.sha
    path = source_path(settings, result, file)
    if path is None:
        raise ValueError(f"No document called {file} is in this month's files.")
    return file_hash(path)


def correct_document(settings: Settings, result: MonthResult, file: str, figures: dict[str, str], reason: str,
                     user: str = "") -> Decision:
    """Put the controller's figures in place of the tool's reading of one invoice. They print on the report, with her
    reason. ``figures`` come from ``check_figures``."""
    if not reason.strip():
        raise ValueError("A reason is needed: it prints on the report beside the figures.")
    return _record(settings, result, user, kind="correction", identity=_file_sha(settings, result, file),
                   note=printable(reason).strip(), figures=figures, title=f"Figures entered for {file}")


def undo_correction(settings: Settings, result: MonthResult, file: str, user: str = "") -> None:
    """Go back to the tool's own reading of an invoice."""
    _record(settings, result, user, kind="correction_removed", identity=_file_sha(settings, result, file), title=file)


def corrected_files(settings: Settings, result: MonthResult) -> dict[str, Decision]:
    """File name -> the controller's correction, for this month's invoices she has corrected."""
    corrections = memory_of(settings, result).corrections()
    found = {d.file: corrections[d.sha] for d in result.documents + result.failed_documents if d.sha in corrections}
    found.update({row.name: corrections[row.sha] for row in result.inventory
                  if row.sha in corrections and row.name not in found and row.kind == "invoice"})
    return found


def record_contract_price(settings: Settings, result: MonthResult, vendor: str, amount: str, effective: str, reason: str,
                          user: str = "") -> Decision:
    """Record the monthly price the controller believes a contract carries, from a date, with her reason.

    It is shown beside the price read from the paper on file, on the report and in the workbook,
    and changes no figure: the price in force changes only with a paper signed by both parties.
    """
    if not reason.strip():
        raise ValueError("A reason is needed: it prints on the report beside the price.")
    value = parse_money((amount or "").strip())
    if value is None:
        raise ValueError("Enter the monthly price, before tax, as an amount such as 1,234.56.")
    when = parse_date((effective or "").strip())
    if when is None:
        raise ValueError("Enter the date the price applies from, such as 2026-09-01.")
    if not any(contract.vendor == vendor for contract in result.contracts):
        raise ValueError(f"No contract for {vendor} is on file this month.")
    return _record(settings, result, user, kind="contract_price", identity=vendor_key(vendor),
                   note=printable(reason).strip(), figures={"amount": str(value), "effective": when.isoformat()},
                   title=f"Contract price recorded for {vendor}")


def take_back_contract_price(settings: Settings, result: MonthResult, vendor: str, user: str = "") -> None:
    """Take back the price the controller recorded for a contract: only the price read is shown again."""
    _record(settings, result, user, kind="contract_price_removed", identity=vendor_key(vendor),
            title=f"Contract price recorded for {vendor}")


def contract_price_record(settings: Settings, result: MonthResult, vendor: str) -> Decision | None:
    """The price the controller has recorded for a vendor's contract, if she has recorded one."""
    return memory_of(settings, result).contract_prices().get(vendor_key(vendor))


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
    runner: str = ""                     # the tool process doing the run (see ``runner_token``)
    details: str = ""                    # where a failed run's full details are saved


STOPPED = ("The tool was closed before these files were finished, so nothing from this run was kept. Process the "
           "files again.")


def runner_token() -> str:
    """This tool process, as a run's status names it. A run can only go on inside the process that started it.

    Kept in the environment so it outlives a reload of this module, and tied to the process id so
    a new start of the tool never takes an old one's token for its own.
    """
    token = os.environ.get("MONTHEND_RUNNER", "")
    if not token.startswith(f"{os.getpid()}-"):
        token = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
        os.environ["MONTHEND_RUNNER"] = token
    return token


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


@contextmanager
def _kept_only_if_whole(folder: Path):
    """Around filling a new run folder: one that cannot be filled whole (a file another program holds, a disk that is
    full) is removed again, and the error goes on to the screen, which says so. Only the tool's own new folder."""
    try:
        yield
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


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
            status = RunStatus(**json.loads(text))
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, TypeError, OSError):
            time.sleep(0.02)
            continue
        if status.state == "running" and status.runner and status.runner != runner_token():
            # Started by a tool process that has since been closed: it will never finish.
            status.state, status.error = "failed", STOPPED
        return status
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
    status = RunStatus(run_id=run_id, started=f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}", runner=runner_token())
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
        except (NoLedgerError, CannotOpenFiles) as error:
            status.state, status.error = "failed", str(error)
        except Exception as error:      # never leave a run looking as if it is still going
            status.state = "failed"
            status.error = f"{type(error).__name__}: {error}"
            details = _run_dir(settings, run_id) / "error.txt"
            try:
                details.write_text(f"While: {status.stage}\n\n{traceback.format_exc()}", encoding="utf-8")
                status.details = str(details)
            except OSError:
                pass
        status.finished = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}"
        _write_status(settings, status, must=True)

    threading.Thread(target=work, daemon=True, name=f"month-end-run:{run_id}").start()
    return run_id


def rerun(settings: Settings, result: MonthResult) -> tuple[MonthResult, dict[str, Path]]:
    """Run a month again from the same files, so a decision or an exclusion shows in its outputs.

    Saved readings are used, so this takes a second or two and calls no AI: a document with no saved AI reading
    keeps the reading it had (processing the month's files again is what reads it afresh). The zips the run before
    unpacked are not kept a second time: once this run has saved the month, the earlier unpacked copy is removed.
    """
    source = where_now(settings, result.source)
    if not source.exists():
        raise FileNotFoundError(
            f"The files for {result.month_label} are no longer at {source}. Add them again on the Add files page.")
    before = _unpacked_by(settings, result)
    done = run_now(dataclasses.replace(settings, use_ai=False), source)
    now = _unpacked_by(settings, done[0])
    for folder in before - now:
        shutil.rmtree(folder, ignore_errors=True)
    return done


def _unpacked_by(settings: Settings, result: MonthResult) -> set[Path]:
    """The folders a month's run unpacked its zips into (``run_now``'s ``unpacked`` and ``unpacked-zips``), as they are
    on this computer now: where its documents were read from. Only ever inside a run folder of the tool's own."""
    found: set[Path] = set()
    for row in result.inventory:
        path = where_now(settings, row.path) if row.path else None
        for folder in path.parents if path is not None else []:
            if folder.name in {"unpacked", "unpacked-zips"} and folder.parent.parent.name == "runs" \
                    and RUN_ID.fullmatch(folder.parent.name):
                found.add(folder)
                break
    return found


def _put_new(target: Path, data: bytes) -> Path:
    """Write ``data`` at ``target``, or, when a file of that name is already there, beside it (two files with the same
    name: keep both), as name_1, then name_1_2, and so on. Returns where it was written."""
    counter = 1
    while target.exists():
        target = target.with_name(f"{target.stem}_{counter}{target.suffix}")
        counter += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def stash_uploads(settings: Settings, files: list[tuple[str, bytes]]) -> tuple[str, Path]:
    """Put uploaded files in a new run folder and return (run id, what to run): the folder, or the zip if that is all there is."""
    run_id, folder = new_run_folder(settings)
    inputs = folder / "inputs"
    with _kept_only_if_whole(folder):
        for name, data in files:
            parts = [part for part in PurePosixPath(name.replace("\\", "/")).parts if part not in {"", ".", "..", "/"}]
            _put_new(inputs.joinpath(*parts) if parts else inputs / "file", data)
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
    with _kept_only_if_whole(folder):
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
    system file, a file protected with a password, or a name that would land outside the folder
    (``intake.unzip_safely`` skips those too)."""
    name = posixpath.normpath(member.filename.replace("\\", "/"))
    if (member.is_dir() or member.flag_bits & 0x1 or name in {".", ".."} or name.startswith(("/", "../"))
            or PureWindowsPath(name).drive or is_system_file(PurePosixPath(name))):
        return ""
    return name


def _month_hashes(source: Path) -> dict[str, str]:
    """Every file in a month's own copy, as {sha256: the name the month reads it by}, a zip's contents included."""
    found: dict[str, str] = {}

    def from_zip(archive: Path, prefix: str) -> None:
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                name = _name_in_zip(member)
                try:
                    data = bundle.read(member) if name else None
                except (OSError, RuntimeError, ValueError, zipfile.BadZipFile, EOFError, zlib.error):
                    continue        # a file in it that cannot be taken out: the month does not read it either
                if data is not None:
                    found.setdefault(hashlib.sha256(data).hexdigest(), f"{prefix}{name}")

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
              user: str = "", note: str = "") -> tuple[str, Path]:
    """Copy a month's files into a new run with files added, or one put in place of another; return (run id, what to run).

    The run it starts from is not touched: its files are copied, never changed, so the month can go
    back to them (see ``earlier_files``). A replaced file is left out of the copy, and the change is
    recorded with who made it, when, and the controller's explanation (``note``) when she gave one; the
    workbook's Run notes tab prints it. Nothing is deleted.
    A file that is already in the month, byte for byte, is refused rather than counted twice. Every
    refusal comes before anything is made. A month given as a zip is copied as a folder, which keeps a record of what
    the zip could not give (protected with a password, say), so every later run still says so.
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
    with _kept_only_if_whole(folder):
        if source.is_dir():
            left_out = (source / replaces).resolve() if replaces else None
            root = inputs / source.name
            shutil.copytree(source, root, ignore=lambda where, names: [
                name for name in names if left_out is not None and (Path(where) / name).resolve() == left_out])
        else:       # the file being replaced is simply not taken out: nothing is deleted, here or anywhere else
            root = unzip_safely(source, inputs / source.stem, leave_out=replaces, keep_record=True)
        added = []
        for name, data in chosen:
            target = _put_new(root / ADDED_FOLDER / (PurePosixPath(name.replace("\\", "/")).name or "file"), data)
            added.append(target.relative_to(root).as_posix())
        change = FileChange(at=f"{dt.datetime.now():%Y-%m-%d %H:%M}", by=user or current_user(), added=added,
                            replaced=replaces, based_on=str(source), note=printable(note).strip())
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


def month_output(settings: Settings, result: MonthResult, name: str) -> bytes | None:
    """The month's completed workbook ("workbook") or vendor spend report ("report"), as last produced.

    The report has been an Excel sheet since the PDF was retired. A month processed before then
    keeps only its old report.pdf, so there is no report to give until it is processed again.
    """
    stored = STORED_OUTPUTS[name]
    return memory_of(settings, result).output(result.month, stored)


def output_problems(settings: Settings, result: MonthResult) -> dict[str, dict[str, str]]:
    """The month's outputs that could not be brought up to date the last time it was processed:
    name -> {"problem": why, "made": when the copy still kept was made, or ""}."""
    status = memory_of(settings, result).output_status(result.month)
    return {name: entry for name, entry in status.items() if entry.get("problem")}


def source_path(settings: Settings, result: MonthResult, file: str | None) -> Path | None:
    """Where a source document is on this computer, if it still is: this month's files first, then earlier months'.

    Found by its name (see ``_named``). Once a month has a file of that name, an earlier month's file stands in for it
    only if it is the same file, byte for byte: scanners and phones use the same names month after month.
    """
    if not file:
        return None
    file = re.sub(r"#p\d+$", "", file)        # the second invoice in a file is that file, at a later page
    seen = 0
    same: str | None = None                   # the content of the file of that name, once a month has one
    current: MonthResult | None = result
    while current is not None and seen < 12:
        row = _named((row for row in current.inventory if row.path), file, lambda row: row.name, folders_may_differ=True)
        if row is not None and (same is None or (row.sha and row.sha == same)):
            path = where_now(settings, row.path)
            if path.exists():
                return path
            same = row.sha if same is None else same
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
    optional: bool = False       # the AI checks: the tool runs without them, and says which documents were read once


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
              settings.ai_enabled, needed=False, optional=True),
        Check("AI key", "found" if settings.api_key_present else
              "not set: scanned invoices, photos and contracts will get a local reading only, and say so", settings.api_key_present,
              needed=settings.ai_enabled, optional=True),
        Check("AI model", settings.model, True, optional=True),
        Check("Portable OCR (RapidOCR)", "ready" if rapid else ocr.rapidocr_missing(problem), rapid,
              needed=settings.ocr_enabled and not tesseract),
        Check("Tesseract OCR", tesseract or "not installed (not needed when RapidOCR is ready)", bool(tesseract),
              needed=settings.ocr_enabled and not rapid),
        _ocr_in_use(settings, ocr.default_engine()),
        Check("Default currency", f"{settings.currency} ({currency.name(settings.currency)}): the ledger's currency, and an "
              "invoice's when it names none", True, needed=False),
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


def save_currency(code: str) -> Path:
    """Set the Default currency on this computer (see ``save_setting``): the ledger's currency, CAD unless changed."""
    from .settings import CURRENCY_SETTING

    cleaned = currency.clean(code, "")
    if not cleaned:
        raise ValueError(f"Not a currency code: {code!r}. Use three letters, such as CAD or USD.")
    return save_setting(CURRENCY_SETTING, cleaned)


def _setting_name(line: str) -> str:
    """The name a settings line sets: "NAME=value", or "export NAME=value" as a shell writes it."""
    name = line.split("=", 1)[0].strip()
    return name[len("export "):].strip() if name.startswith("export ") else name


def save_setting(name: str, value: str) -> Path:
    """Write one setting to this computer's settings file for the tool, keeping every other line in it.

    Never to the memory, the outputs or the repository. The file is in the computer's
    settings folder for applications, which is not synced, and only its owner can read it.
    """
    from .settings import OLD_SETTINGS, settings_file, write_private, writing

    path = settings_file()
    with writing:       # a save read between another's read and write would lose the other's setting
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
