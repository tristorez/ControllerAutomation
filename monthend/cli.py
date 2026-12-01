"""Command line front door: ``monthend preflight``, ``monthend run``, ``monthend doctor``.

The web app is the everyday way in. This is the plain route that always works, and the
fallback if a browser misbehaves.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .cache import ReadingCache
from .engine import NoLedgerError, run_month
from .intake import KIND_LABELS, take_inventory
from .money import fmt
from .results import MonthResult
from .settings import get_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="monthend", description="Month-end close for a clinic.")
    parser.add_argument("--version", action="version", version=f"monthend {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    preflight = commands.add_parser("preflight", help="List what is in a month's folder, without running anything.")
    preflight.add_argument("folder", type=Path)

    run = commands.add_parser("run", help="Run a month: reconcile, log invoices, check contracts, build the report.")
    run.add_argument("folder", type=Path, help="The month's folder or zip.")
    run.add_argument("--no-ai", action="store_true", help="Use local reading only.")
    run.add_argument("--refresh", action="store_true", help="Read every file again instead of using saved readings.")
    run.add_argument("--all", action="store_true", help="Print every reconciliation row, not only the exceptions.")
    run.add_argument("--open", action="store_true", help="Open the workbook and the report when the run finishes.")
    run.add_argument("--workspace", type=Path, default=None)

    commands.add_parser("doctor", help="Check that this computer is ready to run a month.")

    show = commands.add_parser("show", help="Show how one file reads: the text found in it and the fields taken from it.")
    show.add_argument("file", type=Path)
    show.add_argument("--refresh", action="store_true", help="Read the file again instead of using a saved reading.")

    args = parser.parse_args(argv)
    if args.command == "preflight":
        return _preflight(args)
    if args.command == "run":
        return _run(args)
    if args.command == "doctor":
        return _doctor()
    if args.command == "show":
        return _show(args)
    return 2


# --------------------------------------------------------------------------- commands


def _progress(stage: str, done: int, total: int, detail: str) -> None:
    if total > 1:
        if sys.stdout.isatty():
            print(f"\r  {stage}: {done}/{total}   ", end="", flush=True)
            if done == total:
                print()
        elif done == total:
            print(f"  {stage}: {total}", flush=True)
    elif stage and stage != "Done":
        print(f"  {stage}...", flush=True)


def _preflight(args) -> int:
    settings = get_settings()
    cache = ReadingCache(settings.workspace / "readings")
    inventory = take_inventory(args.folder, cache, staging=settings.workspace / "staging", progress=_progress)
    print(f"\nFiles in {args.folder}:\n")
    for kind, label in KIND_LABELS.items():
        items = inventory.of(kind)
        if not items:
            continue
        print(f"{label} ({len(items)})")
        for item in items:
            how = f"  [{item.read_by}]" if item.read_by else ""
            note = f"  - {item.note}" if item.note else ""
            print(f"    {item.name}{how}{note}")
    if inventory.skipped:
        print(f"\nSkipped system files: {len(inventory.skipped)}")
    return 0


def _run(args) -> int:
    settings = get_settings(workspace=args.workspace, use_ai=False if args.no_ai else None)
    try:
        result = run_month(args.folder, settings, progress=_progress, refresh=args.refresh,
                           staging=settings.workspace / "staging")
    except NoLedgerError as error:
        print(f"\nCannot run this month: {error}", file=sys.stderr)
        return 1
    print_result(result, show_all=args.all)

    from .names import slug
    from .outputs import write_outputs

    out_dir = settings.workspace / "outputs" / f"{slug(result.clinic) or 'clinic'}_{result.month}"
    written = write_outputs(result, out_dir)
    print(f"\nOutputs in {out_dir}:")
    for name in ("workbook", "report", "result"):
        if name in written:
            print(f"  {written[name].name}")
    if "errors" in written:
        print("\n" + written["errors"].read_text(encoding="utf-8"), file=sys.stderr)
    if args.open:
        for name in ("report", "workbook"):
            if name in written:
                _open_file(written[name])
    return 0


def _show(args) -> int:
    """Print what the local readers make of one file. The first thing to look at when a reading seems wrong."""
    from .cache import file_hash
    from .intake import classify_text, read_words
    from .readers.invoice_text import read_invoice
    from .readers.statement import read_statement

    settings = get_settings()
    path = args.file
    if not path.exists():
        print(f"No such file: {path}", file=sys.stderr)
        return 1
    cache = ReadingCache(settings.workspace / "readings", refresh=args.refresh)
    read_by, pages, problem = read_words(path, file_hash(path), cache)
    text = "\n".join(page.text() for page in pages)
    kind, why = classify_text(text)
    print(f"{path.name}: read by {read_by or 'nothing'}; looks like: {KIND_LABELS.get(kind, kind)}" + (f" ({why})" if why else ""))
    if problem:
        print(f"Problem: {problem}")
    for page in pages:
        print(f"\n--- page {page.number}, as read ---")
        for line in page.lines():
            print("  " + line)
    if kind == "statement":
        statement = read_statement(pages, path.name, read_by)
        print(f"\n--- as a bank statement ---\n  {statement.bank} | {statement.label} {statement.account} | "
              f"{statement.period_start} to {statement.period_end}")
        print(f"  opening {fmt(statement.opening, '?')}  closing {fmt(statement.closing, '?')}  "
              f"stated withdrawals {fmt(statement.stated_withdrawals, '?')}  stated deposits {fmt(statement.stated_deposits, '?')}  "
              f"stated items {statement.stated_count}")
        print(f"  lines read {len(statement.lines)}: withdrawals {fmt(statement.withdrawals)}  deposits {fmt(statement.deposits)}  "
              f"gaps {len(statement.gaps)}  pages {statement.pages_seen} of {statement.pages_expected}")
        for line in statement.lines:
            print(f"    {line.date:%b %d}  {line.description[:40]:40}  {fmt(line.withdrawal) if line.withdrawal else '':>12}  "
                  f"{fmt(line.deposit) if line.deposit else '':>12}  {fmt(line.balance, ''):>12}")
        for note in statement.problems:
            print(f"  note: {note}")
    elif kind == "invoice":
        doc = read_invoice(pages, path.name, read_by)
        print(f"\n--- as an invoice ---\n  {doc.vendor} | {doc.number} | dated {doc.date} | due {doc.due_date} | {doc.currency}")
        print(f"  bill to: {doc.bill_to}")
        for line in doc.lines:
            print(f"    {line.description[:48]:48}  {line.quantity or '':>6}  {fmt(line.unit_price, ''):>10}  {fmt(line.amount, ''):>11}")
        taxes = "; ".join(f"{tax.label} {fmt(tax.amount, '?')}" for tax in doc.taxes)
        print(f"  subtotal {fmt(doc.subtotal, '?')}  tax {taxes or 'none'}  total {fmt(doc.total, '?')}")
        for note in doc.computed + doc.annotations + doc.problems:
            print(f"  note: {note}")
    return 0


def _open_file(path: Path) -> None:
    """Open a file with whatever the computer uses for it (Excel, a PDF viewer)."""
    import os
    import subprocess

    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))                       # noqa: S606 - opening our own output
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except OSError:
        pass


def _doctor() -> int:
    from .readers import ocr

    settings = get_settings()
    checks = [
        ("Python", sys.version.split()[0], True),
        ("Workspace folder", str(settings.workspace), True),
        ("AI key", "found" if settings.api_key_present else "not set (scans, photos and contracts will not get an AI reading)",
         settings.api_key_present),
        ("AI model", settings.model, True),
        ("Tesseract OCR", ocr.tesseract_path() or "not installed", bool(ocr.tesseract_path())),
        ("RapidOCR (portable OCR)", "ready" if ocr.rapidocr_available() else "not installed", ocr.rapidocr_available()),
    ]
    print(f"monthend {__version__}\n")
    for label, value, ok in checks:
        print(f"  {'ok ' if ok else '-- '} {label}: {value}")
    engine = ocr.default_engine()
    print(f"\n  Local OCR in use: {engine or 'none (AI reading only)'}")
    return 0


# --------------------------------------------------------------------------- printing


def _table(rows: list[list[str]], right: set[int] = frozenset()) -> str:
    if not rows:
        return ""
    widths = [max(len(str(row[i])) for row in rows) for i in range(len(rows[0]))]
    lines = []
    for row in rows:
        cells = [str(cell).rjust(widths[i]) if i in right else str(cell).ljust(widths[i]) for i, cell in enumerate(row)]
        lines.append("  " + "  ".join(cells).rstrip())
    return "\n".join(lines)


def print_result(result: MonthResult, show_all: bool = False) -> None:
    print(f"\n{result.entity}, {result.clinic}: {result.month_label}")
    print(f"Ledger: {result.ledger_file}   (run took {result.seconds}s)")
    kinds: dict[str, int] = {}
    for row in result.inventory:
        kinds[row.kind] = kinds.get(row.kind, 0) + 1
    print("Files: " + ", ".join(f"{count} {KIND_LABELS.get(kind, kind).lower()}" for kind, count in kinds.items()))

    for account in result.accounts:
        print(f"\n{'=' * 78}\nBANK RECONCILIATION: {account.title}  (ledger account {account.ledger_account} {account.ledger_account_name})")
        print(f"Statement: {account.statement_file}  [read by {account.reader}]")
        confirmed = sum(1 for row in account.rows if row.status == "Confirmed in total")
        print(f"Bank lines: {account.bank_line_count}   matched: {account.matched_count}   "
              f"bank-only: {len(account.open_bank)}   ledger-only: {len(account.open_ledger)}"
              + (f"   confirmed in total only: {confirmed}" if confirmed else ""))

        print("\n  Proof")
        proof = [
            ["Balance per ledger", fmt(account.ledger_closing, "?")],
            *[[f"  add/less on bank, not in ledger: {l.description} ({l.date:%b %d})", fmt(l.amount)] for l in account.open_bank],
            ["Adjusted ledger balance", fmt(account.adjusted_ledger, "?")],
            ["Balance per bank statement", fmt(account.bank_closing, "?")],
            *[[f"  add/less in ledger, not on bank: {l.entry} {l.payee} ({l.date:%b %d})", fmt(l.amount)] for l in account.open_ledger],
            ["Adjusted bank balance", fmt(account.adjusted_bank, "?")],
            ["Difference", fmt(account.difference, "?") + ("   RECONCILED" if account.reconciled else "   NOT RECONCILED")],
        ]
        print(_table(proof, right={1}))

        rows = account.rows if show_all else [r for r in account.rows if r.status != "Matched" or r.reason]
        if rows:
            print("\n  " + ("All rows" if show_all else "Rows needing a look, and matches with a note"))
            table = [["Side", "Date", "Description", "Withdrawal", "Deposit", "Ledger", "Status", "Reason"]]
            for r in rows:
                table.append([
                    r.side, f"{r.date:%b %d}", r.description[:40], fmt(r.withdrawal) if r.withdrawal else "",
                    fmt(r.deposit) if r.deposit else "", ", ".join(r.ledger_entries)[:22], r.status, r.reason[:110],
                ])
            print(_table(table, right={3, 4}))

    actions = result.action_findings
    notes = [f for f in result.findings if f.severity == "info"]
    print(f"\n{'=' * 78}\nEXCEPTIONS FOR THE CONTROLLER: {len(actions)}   (plus {len(notes)} for information)\n")
    for number, finding in enumerate(actions, 1):
        print(f"{number:>3}. {finding.title}")
        if finding.detail:
            print(f"     {finding.detail}")
        if finding.suggestion:
            print(f"     What to do: {finding.suggestion}")
        if finding.entry:
            for account_name, debit, credit in finding.entry.lines:
                side = f"Dr {fmt(debit)}" if debit else f"    Cr {fmt(credit)}"
                print(f"       {side:<18} {account_name}")
        if finding.sources:
            print(f"     Source: {finding.source_text()}")
    for finding in notes:
        print(f"  (i) {finding.title}")


if __name__ == "__main__":
    raise SystemExit(main())
