"""Outputs: the completed workbook, the vendor spend report for the operating partner, and the entries to book."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from ..results import MonthResult


def output_names(result: MonthResult) -> dict[str, str]:
    """The file names of the month's completed workbook and of Marcus's report."""
    clinic = "".join(ch for ch in (result.clinic.split()[0] if result.clinic else "Clinic") if ch.isalnum())
    return {"workbook": f"Tracking_Workbook_{clinic}_{result.month}.xlsx",
            "report": f"Vendor_Spend_Report_{clinic}_{result.month}.xlsx"}


def save_book(book, path: Path) -> Path:
    """Save an openpyxl workbook at ``path`` and return where it went.

    When the file is open in Excel (Windows locks it), it is saved beside it, with the time in
    its name, rather than losing the run.
    """
    try:
        book.save(str(path))
    except PermissionError:
        path = path.with_name(f"{path.stem}_{dt.datetime.now():%H%M%S}{path.suffix}")
        book.save(str(path))
    return path


def write_outputs(result: MonthResult, out_dir: Path) -> dict[str, Path]:
    """Write the workbook, the vendor spend report (an Excel sheet of its own) and the machine-readable result.
    Returns their paths.

    Each output is written on its own: if one fails, the others are still produced and the
    failure is reported under the key "errors".
    """
    from .report_sheet import write_report_xlsx
    from .workbook import write_workbook

    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    errors: list[str] = []
    template = Path(result.template_path) if result.template_path else None
    for name, make in (
        ("workbook", lambda: write_workbook(result, template, out_dir)),
        ("report", lambda: write_report_xlsx(result, out_dir)),
    ):
        try:
            written[name] = make()
        except Exception as error:   # one output failing must not lose the others
            errors.append(f"The {name} could not be written: {type(error).__name__}: {error}")
    try:
        path = out_dir / "result.json"
        path.write_text(result.model_dump_json(indent=1), encoding="utf-8")
        written["result"] = path
    except Exception as error:
        errors.append(f"The result file could not be written: {type(error).__name__}: {error}")
    if errors:
        (out_dir / "errors.txt").write_text("\n".join(errors), encoding="utf-8")
        written["errors"] = out_dir / "errors.txt"
    return written
