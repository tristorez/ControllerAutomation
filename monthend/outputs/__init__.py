"""Outputs: the completed workbook, the vendor spend report for the operating partner, and the entries to book."""

from __future__ import annotations

from pathlib import Path

from ..results import MonthResult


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
