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
import json
import threading
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .engine import NoLedgerError, clinic_memory, remember_outputs, run_month
from .memory import Decision, LocalStore, clinics_in
from .outputs import write_outputs
from .results import MonthResult
from .settings import Settings

# Open: seen, still to fix. Accepted: known and agreed, stays visible. Disputed: being argued with the
# vendor. Resolved: dealt with outside the tool (a credit received, say), so stop reminding.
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
    clinic_memory(settings, result.clinic or result.entity or "clinic").record(decision)
    return decision


def exclude_document(settings: Settings, result: MonthResult, file: str, reason: str, user: str = "") -> Decision:
    """Leave a document out of the month, with a reason that prints on the report. The one action that changes a figure."""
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
    clinic_memory(settings, result.clinic or result.entity or "clinic").record(decision)
    return decision


def include_document(settings: Settings, result: MonthResult, file: str, user: str = "") -> None:
    """Undo an exclusion."""
    document = next((d for d in result.documents if d.file == file or Path(d.file).name == file), None)
    if document is None or not document.sha:
        raise ValueError(f"No document called {file} is in this month's results.")
    clinic_memory(settings, result.clinic or result.entity or "clinic").record(Decision(
        kind="exclusion_removed", identity=document.sha, title=document.file, by=user or current_user(),
        at=dt.datetime.now().replace(microsecond=0), month=result.month,
    ))


def excluded_files(settings: Settings, result: MonthResult) -> dict[str, str]:
    """File name -> reason, for the documents in this month that the controller has excluded."""
    exclusions = clinic_memory(settings, result.clinic or result.entity or "clinic").exclusions()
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
    month: str = ""
    outputs: dict[str, str] = field(default_factory=dict)


def _run_dir(settings: Settings, run_id: str) -> Path:
    return settings.workspace / "runs" / run_id


def new_run_folder(settings: Settings) -> tuple[str, Path]:
    """A fresh folder for a run. Uploaded files go in its ``inputs`` folder."""
    run_id = f"{dt.datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    folder = _run_dir(settings, run_id)
    (folder / "inputs").mkdir(parents=True, exist_ok=True)
    return run_id, folder


def _write_status(settings: Settings, status: RunStatus) -> None:
    path = _run_dir(settings, status.run_id) / "status.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("status.tmp")
    temporary.write_text(json.dumps(asdict(status)), encoding="utf-8")
    temporary.replace(path)


def get_status(settings: Settings, run_id: str) -> RunStatus | None:
    path = _run_dir(settings, run_id) / "status.json"
    for _ in range(3):      # the file is replaced as a whole, but be tolerant of reading it mid-replace
        try:
            return RunStatus(**json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, TypeError, OSError):
            continue
    return None


def run_now(settings: Settings, source: Path, run_id: str | None = None, refresh: bool = False,
            progress=None) -> tuple[MonthResult, dict[str, Path]]:
    """Run a month and write its outputs, in the calling thread. Used by the command line."""
    if run_id is None:
        run_id, _ = new_run_folder(settings)
    folder = _run_dir(settings, run_id)
    result = run_month(source, settings, progress=progress, refresh=refresh, staging=folder / "unpacked")
    written = write_outputs(result, folder / "outputs")
    remember_outputs(settings, result, written.get("workbook"))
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
            status.clinic, status.month = result.clinic or result.entity, result.month
            status.outputs = {name: str(path) for name, path in written.items()}
            status.state, status.stage = "done", "Done"
        except NoLedgerError as error:
            status.state, status.error = "failed", str(error)
        except Exception as error:      # never leave a run looking as if it is still going
            status.state = "failed"
            status.error = f"{type(error).__name__}: {error}"
            (_run_dir(settings, run_id) / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        status.finished = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}"
        _write_status(settings, status)

    threading.Thread(target=work, daemon=True, name=f"month-end-run:{run_id}").start()
    return run_id


def run_result(settings: Settings, run_id: str) -> MonthResult | None:
    path = _run_dir(settings, run_id) / "outputs" / "result.json"
    return MonthResult.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None
