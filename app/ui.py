"""The web app: screens for running a month and working through its results.

Screens only. Everything that reads a file, matches a line or records a decision happens in
``monthend.service``, the same functions the command line uses. A hosted version would put
those functions behind a web address and keep these screens (or replace them) unchanged.

A month is closed in three steps, and the first three screens are those steps, in order: add
the month's files, work through the exceptions one at a time, review and send. Processed files
go straight to the exceptions, because they are the work; each step ends by pointing at the
next. The other screens are for looking closer at a figure.

Started with ``Start month-end tool.command`` (Mac) or ``Start month-end tool.cmd`` (Windows),
which install it and run it in the background (``monthend/launcher.py``); Close the tool, in
the menu, stops it. For working on it, in the foreground:

    uv run streamlit run app/ui.py
"""

from __future__ import annotations

import datetime as dt
import html
import io
import itertools
import os
import re
import shutil
import sys
import tempfile
import threading
import zipfile
from collections import Counter
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import NamedTuple

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `monthend` is found however this is started

from app import help_page  # noqa: E402
from monthend import __version__, currency, launcher, service  # noqa: E402
from monthend.dates import day_text, key_label, month_key, next_month_key, tidy  # noqa: E402
from monthend.fixes import Fix, file_to_replace, fix_for, holds_several  # noqa: E402
from monthend.intake import KIND_LABELS, is_system_file  # noqa: E402
from monthend.models import ACCEPTED, TO_LOOK_AT, WAITING, SourceRef, status_label  # noqa: E402
from monthend.models import STATUSES as STATES  # noqa: E402
from monthend.money import fmt  # noqa: E402
from monthend.names import slug  # noqa: E402
from monthend.outputs import previews  # noqa: E402
from monthend.outputs import report_sheet as sheet  # noqa: E402
from monthend.readers.ledger import looks_like_ledger, read_ledger  # noqa: E402
from monthend.reconcile.contracts import RENEWAL_DAYS  # noqa: E402
from monthend.readers.ocr import IMAGE_SUFFIXES, pages_with_hidden_text  # noqa: E402
from monthend.readers.statement import looks_like_statement, missing_pages, own_page_count, read_statement  # noqa: E402
from monthend.readers.words import pdf_pages  # noqa: E402
from monthend.reconcile.report import ABOVE_CONTRACT  # noqa: E402
from monthend.results import MonthResult  # noqa: E402
from monthend.settings import AI_SWITCH, OCR_SWITCH, PROJECT_ROOT, get_settings, settings_file  # noqa: E402

LEDGER_TYPES = {".xlsx", ".xlsm", ".csv"}           # what a ledger export can be
WORD_TYPES = {".docx", ".docm"}                      # an invoice or contract sent as a Word file
MOST_FILES = 5000                                    # more than this in one choice is not a month's files

# The month's three steps, in order: (screen, what the step is).
STEPS = [("run", "Add the month's files"), ("exceptions", "Work through the exceptions"), ("review", "Review and send")]

KINDS_PLURAL = {"invoice": "invoices or bills", "info": "read-mes or notes", "other": "not used"}

# Where an exception stands (monthend.models), as each is shown: a colour, an icon, and a mark for the list.
STATE_COLOUR = {TO_LOOK_AT: "orange", WAITING: "blue", ACCEPTED: "green"}
STATE_ICON = {TO_LOOK_AT: ":material/radio_button_unchecked:", WAITING: ":material/schedule:",
              ACCEPTED: ":material/check_circle:"}
STATE_MARK = {TO_LOOK_AT: "\u25cb", WAITING: "\u25d4", ACCEPTED: "\u2713"}
# What the controller can do about an exception. Each needs an explanation.
FIX, WAIT, ACCEPT = "Fix it", "Waiting on someone", "Accept as is"
CHOICE_ICON = {FIX: ":material/build:", WAIT: ":material/schedule:", ACCEPT: ":material/check:"}

# How a month's run reports its progress (monthend.engine), in the order the stages come.
# "Done" comes before the outputs are written, so it stands for that last stage.
RUN_STAGES = ["Looking at files", "Reconciling the bank accounts", "Reading invoices and contracts",
              "Tying invoices to the ledger and to payments", "Checking contracts and building the report",
              "Writing the workbook and the report"]
STAGE_PART_OF = {"Second reading by AI": "Reading invoices and contracts", "Done": "Writing the workbook and the report"}

# The tool's own folders, never offered as a month's files.
TOOL_FOLDERS = {"app", "monthend", "tests", "docs", "workspace", "deliverables", "scratch", "readings", "runs",
                "harbourline month-end handover"}           # tools/package.py's output: it holds Dana's workbook
# A month in a folder's name: "September_2026_Lakeshore", "Sep-2026", "2026-09 Lakeshore".
MONTH_WORDS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH_IN_NAME = re.compile(r"(?<![a-z])(" + "|".join(MONTH_WORDS) + r")[a-z]*[\s_.-]*((?:19|20)\d{2})(?!\d)", re.IGNORECASE)
YEAR_MONTH_IN_NAME = re.compile(r"(?<!\d)((?:19|20)\d{2})[\s_.-]?(0[1-9]|1[0-2])(?!\d)")

STYLE = """
<style>
.block-container, [data-testid="stMainBlockContainer"] {padding: 1.4rem 2rem 3rem 2rem; max-width: 100%;}
h1 {font-size: 1.9rem !important;}
/* A figure in a box */
[data-testid="stMarkdownContainer"] p.figure {font-size: 1.6rem; font-weight: 600; line-height: 1.2; margin: 0;}
[data-testid="stMarkdownContainer"] p.figure.good {color: #1b7f3b;}
[data-testid="stMarkdownContainer"] p.figure.warn {color: #b25e09;}
[data-testid="stMarkdownContainer"] p.figure.bad {color: #c02a2a;}
/* The month's three steps */
.st-key-stepper {padding: 0.35rem 0.5rem; border-radius: 0.75rem; background: #f3f6fa; border: 1px solid #e2e8f0;
                 margin-bottom: 0.4rem;}
.st-key-stepper [data-testid="stPageLink"] a {border-radius: 999px; padding: 0.15rem 0.85rem 0.15rem 0.45rem;}
.st-key-stepper [data-testid="stPageLink"] p {font-size: 0.95rem;}
.st-key-stepper [data-testid="stIconMaterial"] {font-size: 1.3rem;}
[class*="st-key-step-current"] [data-testid="stPageLink"] a {background: #1F4E79;}
[class*="st-key-step-current"] [data-testid="stPageLink"] a p,
[class*="st-key-step-current"] [data-testid="stIconMaterial"] {color: #ffffff !important; font-weight: 600;}
[class*="st-key-step-done"] [data-testid="stIconMaterial"] {color: #1b7f3b !important;}
[class*="st-key-step-todo"] [data-testid="stPageLink"] a p {color: #475467;}
/* The other ways to give a month's files read as links */
.st-key-other-ways button p, .st-key-other-ways button [data-testid="stIconMaterial"] {color: #1F4E79;}
.st-key-other-ways button p {text-decoration: underline; text-underline-offset: 3px;}
/* The exception on show */
.st-key-current-exception {border: 1px solid #c7d4e5 !important; border-left: 6px solid #1F4E79 !important;
                           background: #fbfcfe; border-radius: 0.6rem;}
</style>
"""


# --------------------------------------------------------------------------- shared pieces


def settings():
    return get_settings()


def user() -> str:
    return (st.session_state.get("user") or service.current_user()).strip()


def number(value) -> float | None:
    """A Decimal as a float, for display in a table only. Figures are never calculated here."""
    return None if value is None else float(value)


def plural(count: int, word: str, many: str | None = None) -> str:
    return f"{count} {word if count == 1 else (many or word + 's')}"


def _month_name(key: str) -> str:
    try:
        return key_label(key)
    except ValueError:
        return key


def clinic_name(key: str) -> str:
    return key.replace("-", " ").title()


def short(text: str, most: int = 80) -> str:
    return text if len(text) <= most else text[:most - 1].rstrip() + "\u2026"


def md(text) -> str:
    """Text to show inside formatted text exactly as it is: no stray bold, links, colours or formulas."""
    return re.sub(r"([\\`*_\[\]$~|<>])", r"\\\1", str(text))


def read_phrase(read_by: str) -> str:
    """For a sentence: "read from typed text", "read by text recognition and AI"."""
    words = _reading(read_by)
    if not words:
        return "not read"
    return f"read from {words}" if words.startswith("typed text") else f"read by {words}"


def _reading(read_by: str) -> str:
    """How a file was read, in words: "text" is typed text, "ocr:rapidocr+ai" is text recognition and AI, and so on."""
    words: list[str] = []
    for part in (read_by or "").split("+"):
        word = "text recognition" if part.startswith("ocr") else {
            "text": "typed text", "spreadsheet": "spreadsheet", "scan": "scanned pages", "ai": "AI",
            "controller": "your own figures"}.get(part, part)
        if word and word not in words:
            words.append(word)
    return " and ".join(words)


def how_read(read_by: str) -> str:
    """For a table: "Typed text", "Text recognition and AI", "Not read"."""
    text = _reading(read_by) or "not read"
    return text[:1].upper() + text[1:]


READ_BY_HELP = ("Typed text and spreadsheets are read exactly. Text recognition (OCR) reads a scan or photo on this "
                "computer. AI is a second reading by the AI model, compared with the first.")


def to_look_at(result: MonthResult | None) -> list:
    """The month's exceptions that nothing has been done about yet."""
    return [f for f in result.report.exceptions if f.status == TO_LOOK_AT] if result else []


def stat(column, label: str, value, help: str | None = None, tone: str = "") -> None:
    """A figure with its label, in a box. Wraps rather than cutting off on a narrow screen.

    ``tone`` colours the figure: "good", "warn" or "bad".
    """
    with column.container(border=True):
        st.caption(label, help=help)
        st.markdown(f'<p class="figure {tone}">{html.escape(str(value))}</p>', unsafe_allow_html=True)


def money_column(label: str, help: str | None = None):
    return st.column_config.NumberColumn(label, format="accounting", help=help)


class _NotOpened(Exception):
    """A month's saved result that is not there, or could not be read: never kept by the cache below, because one
    that could not be opened just now (another program holding it) opens next time, with nothing about it changed."""


@st.cache_resource(max_entries=12, show_spinner=False)
def _load(workspace: str, clinic_key: str, month: str, stamp: int) -> MonthResult:
    result = service.load_result(get_settings(workspace=workspace), clinic_key, month)
    if result is None:
        raise _NotOpened
    return result


def load(clinic_key: str, month: str) -> MonthResult | None:
    path = settings().workspace / "clinics" / clinic_key / "months" / month / "result.json"
    stamp = path.stat().st_mtime_ns if path.exists() else 0
    try:
        return _load(str(settings().workspace), clinic_key, month, stamp)
    except _NotOpened:
        return None


def current() -> MonthResult | None:
    choice = st.session_state.get("month_choice")
    return load(*choice) if choice else None


def need_month(title: str, step: str | None = None) -> MonthResult | None:
    """The month chosen in the sidebar; or, when nothing has been run yet, a pointer to step 1."""
    result = current()
    if result is None:
        heading(None, title, step)
        choice = st.session_state.get("month_choice")
        if choice and service.result_busy(settings(), *choice):
            st.warning(f"**{clinic_name(choice[0])}, {_month_name(choice[1])} could not be opened just now:** another "
                       "program may be using its saved results, so try again in a moment.", icon=":material/warning:")
        elif choice and service.result_unreadable(settings(), *choice):
            st.warning(f"**{clinic_name(choice[0])}, {_month_name(choice[1])} cannot be opened:** its saved results could "
                       "not be read (damaged, or saved by a different version of the tool). Your decisions and explanations are "
                       "kept separately and are safe. Add the month's files again to process it afresh.",
                       icon=":material/warning:")
        else:
            st.info("No month has been processed on this computer yet. Start with step 1: add a month's files.",
                    icon=":material/info:")
        go_button("Go to step 1: Add the month's files", "run", key="go-run")
    return result


def go_button(label: str, page: str, key: str, primary: bool = True) -> None:
    """A button that opens another screen."""
    if st.button(label, type="primary" if primary else "secondary", icon=":material/arrow_forward:",
                 icon_position="right", key=key):
        st.switch_page(pages()[page])


@st.cache_data(max_entries=64, show_spinner=False)
def _page_png(path: str, stamp: int, page: int) -> bytes | None:
    image = previews.page_image(Path(path), page)
    return previews.png_bytes(image) if image is not None else None


def show_source(result: MonthResult, refs, key: str) -> None:
    """The source document for a row, beside it."""
    files: dict[str, int | None] = {}          # each document once, at the page its first mention gives
    for ref in refs:
        if ref.file:
            files.setdefault(ref.file, ref.page)
    if not files:
        st.caption("There is no document to show for this row.")
        return
    name, page = next(iter(files.items()))
    if len(files) > 1:
        name = st.radio("Document", list(files), horizontal=True, key=f"doc-{key}")
        page = files[name]
    path = service.source_path(settings(), result, name)
    if path is None:
        st.caption(f"{md(name)} is no longer where it was read from, so it cannot be shown.")
        return
    if not previews.can_preview(path):
        st.caption(f"{md(name)} is not a document that can be shown here.")
        return
    pages_in = previews.page_count(path)
    shown = min(page or 1, max(pages_in, 1))
    if pages_in > 1:
        shown = st.number_input("Page", 1, pages_in, value=shown, key=f"page-{key}-{name}")
    data = _page_png(str(path), path.stat().st_mtime_ns, int(shown))
    if data is None:
        st.caption(f"{md(name)} could not be shown.")
    else:
        with st.container(border=True):
            st.image(data, caption=f"{name}, page {shown} of {pages_in}" if pages_in > 1 else name, width="stretch")


def update_month(result: MonthResult, done: str, recorded: bool = True) -> None:
    """Run the month again from the same files so a change shows in its figures and outputs.

    ``recorded``: a change (a decision, a document left out) was saved before this; say so if the
    month cannot be run again to show it.
    """
    saved = "Your change is saved, but " if recorded else ""
    try:
        with st.spinner("Updating the month..."):
            _, written = _in_the_open(lambda: service.rerun(settings(), result))
        notify(done)
        if "errors" in written:
            problems = written["errors"].read_text(encoding="utf-8").replace("\n", " ")
            st.session_state["notice"] = (f"{saved or 'The month is updated, but '}not every file could be remade: "
                                          f"{problems} Review and send says which copy you would download.")
    except FileNotFoundError:
        gone = (f"{result.month_label}'s files are no longer at {result.source}. Add them again on the Add files page "
                "to bring the month up to date.")
        st.session_state["notice"] = f"Your change is recorded, but it will not show yet. {gone}" if recorded else gone
    except Exception as error:          # a fault in the tool: the change is kept, and the screen says so plainly
        fault = f"because of a fault in the tool ({type(error).__name__}: {md(error)})"
        st.session_state["notice"] = (
            (f"Your change is saved, but the month could not be updated to show it, {fault}. The figures on screen are "
             "from before the change." if recorded else f"The month could not be updated, {fault}.")
            + " Send this message to whoever supports the tool.")
    st.rerun()


def _in_the_open(work):
    """Do ``work`` (processing a month again) in a thread named as the month's runs are, and wait for it: so every other
    page, in this tab or another, knows a month is being processed while it is (``processing``)."""
    outcome: dict = {}

    def run() -> None:
        try:
            outcome["value"] = work()
        except BaseException as error:        # handed back to the page, which says what happened
            outcome["error"] = error

    worker = threading.Thread(target=run, name="month-end-run:update", daemon=True)
    worker.start()
    worker.join()
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


def files_gone(result: MonthResult) -> bool:
    """True when the files a month was processed from are no longer on this computer (so it cannot be run again)."""
    return not service.where_now(settings(), result.source).exists()


def hold_focus(list_name: str, identity: str, position: int | None = None) -> None:
    """After a change re-sorts a list, open the same item again, not whatever now sits in its row. ``position``: which
    of two items with one identity (two identical bank fees on one day) it is, while the list stays as it is."""
    st.session_state[f"{list_name}-focus"] = identity
    st.session_state[f"{list_name}-at"] = position
    st.session_state[f"{list_name}-version"] = st.session_state.get(f"{list_name}-version", 0) + 1


# Under a control that changes the month, while the month's files are missing.
FILES_MISSING = ":orange[:material/warning:] Not while the month's files are missing: add them again first."
# Under a control that processes a month again, while a month is being processed.
PROCESSING = ":orange[:material/hourglass_top:] Wait until the month has finished processing."


def processing() -> bool:
    """True while a month is being processed (``month_being_processed``), and then a line saying to wait, where it is
    called: beside a control that processes the month again, which is off until the run has finished. Two runs at once
    would each write the month, and the one that finished last would undo the other's change. Any month's run holds
    every month's controls: the simplest rule that is always safe."""
    if not month_being_processed():
        return False
    st.caption(PROCESSING)
    return True


def exclusion_controls(result: MonthResult, file: str, key: str, focus: tuple[str, str]) -> None:
    """Leave a document out of the month (apart from a new file, the one action that changes a figure), or put it back.

    ``focus`` is (list, item) to open again afterwards: leaving a document out moves its row.
    """
    gone = files_gone(result)
    excluded = service.excluded_files(settings(), result)
    if file in excluded:
        st.warning(f"{md(document_name(file))} is left out of the month. Reason: {md(excluded[file])}",
                   icon=":material/block:")
        busy = processing()
        if st.button("Put it back", key=f"include-{key}", icon=":material/undo:", disabled=gone or busy) and saved(
                lambda: service.include_document(settings(), result, file, user=user())):
            hold_focus(*focus)
            update_month(result, "The document is back in the month.")
        return
    with st.expander(f"Leave {md(document_name(file))} out of the month", icon=":material/block:"):
        st.caption("For a document that should not count: a true duplicate, one sent by mistake, or a file that is not "
                   "what the tool took it for. It changes the month's figures, so it needs a reason, and the reason "
                   "prints on the report. You can put the document back at any time. (If the document is right but the "
                   "tool read it wrong, correct the figures instead; if a better copy has come, replace the file.)")
        if gone:
            st.caption(FILES_MISSING)
            return
        busy = processing()
        with st.form(f"exclude-{key}"):
            reason = st.text_input("Reason *", placeholder="e.g. The vendor sent this invoice twice.")
            if st.form_submit_button("Leave it out and update the month", disabled=busy) and saved(
                    lambda: service.exclude_document(settings(), result, file, reason, user=user())):
                hold_focus(*focus)
                update_month(result, "The document has been left out.")


def document_name(file: str) -> str:
    """A document as the controller knows it: "scan0013.pdf", or "scan0013.pdf, the invoice from page 3" for one of
    several invoices in a file (named "invoices/scan0013.pdf#p3" in the month)."""
    name, _, page = file.partition("#p")
    name = PurePosixPath(name).name
    return f"{name}, the invoice from page {page}" if page.isdigit() else name


def document_read(result: MonthResult, file: str):
    """The tool's reading of one of the month's documents, by its name in the month; None for none."""
    return next((d for d in result.documents if d.file == file), None)


def amount_text(value) -> str:
    """An amount as it is typed into a box: 1,234.56; blank for none."""
    return "" if value is None else f"{value:,.2f}"


def correction_controls(result: MonthResult, file: str, key: str, focus: tuple[str, str], document=None) -> None:
    """The controller's own figures for an invoice, in place of the tool's reading: for a reading that is wrong, or a
    file the tool could not read (``document`` None). They must add up, as any reading must, and they print on the
    report with her reason. She can go back to the tool's reading at any time."""
    gone = files_gone(result)
    corrected = service.corrected_files(settings(), result).get(file)
    if corrected is not None:
        st.info(f"**Your figures are used for this invoice,** not the tool's reading. Reason: {md(corrected.note)}",
                icon=":material/edit_note:")
        busy = processing()
        if st.button("Go back to the tool's reading", key=f"uncorrect-{key}", icon=":material/undo:",
                     disabled=gone or busy) and saved(lambda: service.undo_correction(settings(), result, file, user=user())):
            hold_focus(*focus)
            update_month(result, "The tool's own reading is used again.")
        return
    with st.expander("Correct the figures" if document is not None else "Enter this invoice's figures",
                     icon=":material/edit_note:", expanded=document is None):
        st.caption("For an invoice the tool read wrong, or could not read. Your figures are used in place of its reading "
                   "and print on the report with your reason. They must add up: before tax, plus tax, is the total.")
        if gone:
            st.caption(FILES_MISSING)
            return
        start = {} if document is None else {
            "vendor": document.vendor, "number": document.number, "date": f"{document.date:%Y-%m-%d}" if document.date else "",
            "subtotal": amount_text(document.subtotal), "tax": amount_text(document.recoverable_tax),
            "other": amount_text(document.other_tax or None), "total": amount_text(document.total)}
        busy = processing()
        with st.form(f"correct-{key}"):
            left, right = st.columns(2)
            vendor = left.text_input("Vendor", value=start.get("vendor", ""))
            number = right.text_input("Invoice number", value=start.get("number", ""))
            date = left.text_input("Invoice date", placeholder="2026-09-15", value=start.get("date", ""))
            subtotal = right.text_input("Before tax", value=start.get("subtotal", ""))
            tax = left.text_input("HST or GST", value=start.get("tax", ""))
            other = right.text_input("Other tax, not recoverable", value=start.get("other", ""))
            total = left.text_input("Total", value=start.get("total", ""))
            reason = st.text_input("Reason (prints on the report) *",
                                   placeholder="e.g. The total is under a sticky note; these are the figures on the paper.")
            if st.form_submit_button("Use these figures and update the month", disabled=busy) and saved(
                    lambda: service.correct_document(settings(), result, file, service.check_figures(
                        subtotal, tax, other, total, date=date, number=number, vendor=vendor,
                        need_vendor=document is None), reason, user=user()), what="Your figures"):
                hold_focus(*focus)
                update_month(result, "Your figures are used for this invoice.")


def contract_controls(result: MonthResult, contract, key: str, focus: tuple[str, str]) -> None:
    """What can be done about a contract: record the price you believe it carries, beside the price read (it changes no
    figure), and leave the file out of the month, for a file that is not what the tool took it for."""
    gone = files_gone(result)
    record = service.contract_price_record(settings(), result, contract.vendor)
    if record is not None:
        st.info(f"**You record this contract's price as {fmt(Decimal(record.figures['amount']))} a month from "
                f"{day_text(dt.date.fromisoformat(record.figures['effective']))}.** Reason: {md(record.note)} It shows "
                "beside the price read from the contract, on the report and in the workbook, and changes no figure.",
                icon=":material/edit_note:")
        busy = processing()
        if st.button("Take the record back", key=f"unprice-{key}", icon=":material/undo:", disabled=gone or busy) and saved(
                lambda: service.take_back_contract_price(settings(), result, contract.vendor, user=user())):
            hold_focus(*focus)
            update_month(result, "Your record of the price is taken back.")
    else:
        with st.expander("Record the price you believe the contract carries", icon=":material/edit_note:"):
            st.caption("For a price you believe is right that the tool's reading of the contract does not show: a "
                       "contract it read wrong, or a price agreed with the vendor. Your price and reason are shown beside "
                       "the price read, on the report and in the workbook, so Marcus sees both. It changes no figure: the "
                       "contract row, the count above contract and the exceptions still measure against the paper on "
                       "file. The price in force changes only with a paper signed by both parties: add the signed copy "
                       "to the month's files, from the exception about it or with Add or replace a file.")
            if gone:
                st.caption(FILES_MISSING)
            else:
                in_force = contract.rate_for(result.period_start) if result.period_start else None
                busy = processing()
                with st.form(f"price-{key}"):
                    left, right = st.columns(2)
                    amount = left.text_input("Monthly price, before tax",
                                             value=amount_text(in_force.amount) if in_force else "")
                    effective = right.text_input("From", placeholder="2026-09-01",
                                                 value=f"{in_force.effective:%Y-%m-%d}" if in_force else "")
                    reason = st.text_input("Reason (prints on the report)",
                                           placeholder="e.g. Page 2 of the signed agreement says 1,280.00, not 1,820.00.")
                    if st.form_submit_button("Record this price and update the month", disabled=busy) and saved(
                            lambda: service.record_contract_price(settings(), result, contract.vendor, amount, effective,
                                                                  reason, user=user()), what="Your price"):
                        hold_focus(*focus)
                        update_month(result, "Your price is recorded beside the price read.")
    if contract.sha:
        exclusion_controls(result, contract.file, key=f"cx-{key}", focus=focus)


def downloads(result: MonthResult, key: str, primary: bool = False) -> None:
    """The month's vendor spend report and completed workbook, both Excel files, as last produced."""
    names = service.output_names(result)
    report = service.month_output(settings(), result, "report")
    workbook = service.month_output(settings(), result, "workbook")
    copies = {"report": report, "workbook": workbook}
    problems = service.output_problems(settings(), result)
    for name, label in (("report", "The vendor spend report"), ("workbook", "The workbook")):
        problem = problems.get(name)
        if problem:
            made = problem.get("made", "")
            kept = (f"The download is the copy made {tidy(f'{dt.datetime.fromisoformat(made):%b %d at %H:%M}')}, before your "
                    "latest changes." if made and copies[name] else "There is no copy to "
                    "download.")
            st.error(f"**{label} could not be brought up to date.** {md(problem['problem'].rstrip('.'))}. {kept} This is a fault in "
                     "the tool: send this message to whoever supports it.", icon=":material/error:")
    if not workbook and not report:
        st.caption("Process the month's files again to produce its workbook and report.")
        return
    if workbook and not report and "report" not in problems:
        # Processed before the report became an Excel sheet: its old PDF is not offered in its place.
        st.caption("This month was processed before the report became an Excel sheet. Process it again to make it.")
        busy = processing()
        if st.button("Make the report", key=f"remake-{key}", icon=":material/refresh:",
                     disabled=files_gone(result) or busy):
            update_month(result, "The month's report has been made.", recorded=False)
    left, right = st.columns(2)
    if report:
        left.download_button("Report (Excel)", report, file_name=names["report"],
                             mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             help="The vendor spend report for the fund's operating partner: one sheet, in his layout.",
                             icon=":material/summarize:", type="primary" if primary else "secondary", on_click="ignore",
                             key=f"report-{key}", width="stretch")
    if workbook:
        right.download_button("Workbook (Excel)", workbook, file_name=names["workbook"],
                              mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              help="Your tracking workbook, filled in for the month.", icon=":material/table_view:",
                              on_click="ignore", key=f"wb-{key}", width="stretch")


def stepper(current_step: str, result: MonthResult | None) -> None:
    """The month's three steps in a row, the current one marked. Each is a link to its screen."""
    links = pages()
    still = len(to_look_at(result))
    with st.container(horizontal=True, gap="small", vertical_alignment="center", key="stepper"):
        for index, (name, label) in enumerate(STEPS, 1):
            if index > 1:
                st.markdown(":gray[:material/chevron_right:]", width="content")
            done = result is not None and (name == "run" or (name == "exceptions" and not still))
            state = "current" if name == current_step else ("done" if done else "todo")
            if name == "exceptions" and still:
                label = f"{label} ({still} to look at)"
            with st.container(key=f"step-{state}-{name}", width="content"):
                st.page_link(links[name], label=label, icon=":material/check_circle:" if done else f":material/counter_{index}:",
                             disabled=result is None and name != "run")


def heading(result: MonthResult | None, title: str, step: str | None = None, show_month: bool = True) -> None:
    if step:
        stepper(step, result)
    st.title(title)
    if result is not None and show_month:
        st.caption(f"{result.entity}, {result.clinic}: {result.month_label}")
    notice = st.session_state.pop("notice", None)
    if notice:
        st.warning(notice, icon=":material/warning:")
    toast = st.session_state.pop("toast", None)
    if toast:
        st.toast(toast[0], icon=":material/check_circle:", duration=toast[1])


def cannot_save(what: str) -> str:
    """A change the tool could not write to a file of its own, in one sentence: never Python's own words."""
    return f"{what} could not be saved: another program may be using the file, so try again in a moment."


def cannot_copy(error: OSError) -> str:
    """Files the tool could not copy into its own folder, in one sentence, naming the first one that failed."""
    name = ""
    if isinstance(error, shutil.Error) and error.args and isinstance(error.args[0], list) and error.args[0]:
        first = error.args[0][0]
        name = PurePosixPath(str(first[0]).replace("\\", "/")).name if isinstance(first, tuple) and first else ""
    elif isinstance(getattr(error, "filename", None), str) and not Path(error.filename).is_relative_to(settings().workspace):
        name = PurePosixPath(error.filename.replace("\\", "/")).name     # one of her files, not the tool's own
    if name:
        return f"{name} could not be copied into the tool's own folder: another program may be using it, so try again in a moment."
    return ("The files could not be copied into the tool's own folder: another program may be using one of them, so try "
            "again in a moment.")


def saved(change, what: str = "Your change", icon: str | None = None) -> bool:
    """Make a change (``change``, a call to ``service``); True when it is saved. When it is refused (its reason, in the
    service's words) or a file it writes cannot be written just now (``cannot_save``), the screen says so where the
    control is, and the rest of the page is drawn as usual."""
    try:
        change()
    except ValueError as error:
        st.error(str(error), icon=icon)
        return False
    except OSError:
        st.error(cannot_save(what), icon=icon)
        return False
    return True


def notify(message: str, long: bool = False) -> None:
    """Confirm something on the next pass, in a corner of the screen, so the page does not move."""
    st.session_state["toast"] = (message, "long" if long else "short")


def next_bar(text: str, label: str, page: str, key: str) -> None:
    """What to do next, with a button that goes there."""
    with st.container(border=True, horizontal=True, vertical_alignment="center"):
        st.markdown(text, width="stretch")
        go_button(label, page, key=key)


def stale_warning(result: MonthResult, key: str) -> None:
    if service.is_stale(settings(), result):
        with st.container(border=True, horizontal=True, vertical_alignment="center"):
            st.markdown(":orange[:material/warning:] **An earlier month has changed since this one was processed**, so "
                        "what it carried forward may be out of date.", width="stretch")
            busy = processing()
            if st.button("Update this month", key=f"stale-{key}", icon=":material/refresh:",
                         disabled=files_gone(result) or busy):
                update_month(result, "The month has been brought up to date.", recorded=False)


# --------------------------------------------------------------------------- Step 1: Add the month's files


# The ways to give the tool a month's files: the first is offered, the others are a click away.
WAYS = {"folder": ("Upload a folder", ":material/drive_folder_upload:"),
        "files": ("Upload files or a zip", ":material/upload_file:"),
        "path": ("Type the folder's location", ":material/keyboard:")}


class Found(NamedTuple):
    """Whose month some files are, as their ledger export says: what a run of them is anchored on."""

    file: str        # the ledger export
    clinic: str      # as the export names it, e.g. "Lakeshore Clinic"
    key: str         # where the tool keeps its memory of that clinic, e.g. "lakeshore-clinic"
    month: str       # e.g. "2026-09"; "" when the export cannot be read
    entries: int

    @property
    def label(self) -> str:
        return _month_name(self.month)


def run_page() -> None:
    if st.session_state.pop("just_ran", None):
        st.session_state["fresh_run"] = True
        st.switch_page(pages()["exceptions"])
    result = current()
    heading(result, "Add the month's files", step="run", show_month=False)
    run_id = st.session_state.get("run")
    if run_id:
        follow_run(run_id)
        return

    config = settings()
    remembered = service.list_months(config)
    with st.container(width=860):
        st.markdown("Give the tool everything that came in for the month, in one folder: the ledger export, the bank "
                    "statements, the invoices. It reconciles, logs and checks them, and fills in your workbook and the "
                    "report. Whatever it cannot settle comes to you in step 2.")
        if remembered:
            unfinished(result)
            month_files(result)
            next_up(remembered, result)
        offered = st.container()      # the first time: the month folders already here, drawn once the choice is known

        source, uploads, problem = choose_files()
        names, sheets, pdfs, unreadable = chosen_files(source, uploads)
        problem = problem or unreadable
        if not remembered:
            with offered:
                already_here(config, primary=not (names or problem))
        with st.expander("What goes in the folder?", icon=":material/help:"):
            st.markdown(
                "- **The ledger export** (.xlsx or .csv). The one file the tool cannot do without. It also says which "
                "clinic and month the files are for.\n"
                "- **The bank statements** for the month. Typed or scanned are both fine.\n"
                "- **The invoices and bills**: PDFs, scans and phone photos.\n"
                "- **Contracts and your tracking workbook**, only when they have changed. The tool remembers them from "
                "last time.\n"
                "- Anything else that came in, such as a cover email. It is shown for reference and changes no figure.")
            st.caption("The tool looks inside each file to see what it is, so file names and subfolders do not matter. "
                       "Zips are fine.")
        if problem:
            st.error(problem, icon=":material/error:")
        elif names:
            with st.container(border=True, key="chosen"):
                found, runnable = read_back(names, sheets, remembered)
                if len(names) < MOST_FILES:      # past that it is not a month's files, and nothing is read
                    missing_pages_notice(pdfs)
                busy = processing()
                if st.button(f"Process {found.label}" if found else "Process the files", type="primary",
                             icon=":material/play_arrow:", disabled=not runnable or busy, key="run-month"):
                    start(config, source, uploads)
                if runnable:
                    st.caption("The first time a month's files are processed, every document is read: allow a minute "
                               "or two. Processing the same files again takes seconds.")
        if not config.api_key_present:
            st.caption(":material/info: No AI key is set, so scanned invoices, photos and contracts get one reading, on "
                       "this computer, and the results say which ones. A key can be added on the **Set up** page.")


def unfinished(result: MonthResult | None) -> None:
    """The month in hand, if it still has exceptions to look at: best finished before the next month is run."""
    still = to_look_at(result)
    if still:
        next_bar(f"**{result.month_label}** still has {plural(len(still), 'exception')} to look at. It is best "
                 "finished before the next month's files are added, because each month carries forward your decisions.",
                 f"Continue with {result.month_label}", "exceptions", key="continue")


def next_up(remembered: list, result: MonthResult | None) -> None:
    """Before any files are chosen: the month that comes next for the clinic in hand."""
    key = (result.clinic_key if result is not None else "") or remembered[0].clinic_key
    months = sorted(known.month for known in remembered if known.clinic_key == key)
    if not months:
        return
    clinic = result.clinic if result is not None and result.clinic_key == key and result.clinic else clinic_name(key)
    st.markdown(f":material/event_upcoming: **Next up: {md(clinic)}, {_month_name(next_month_key(months[-1]))}.** "
                f"The last month processed is {_month_name(months[-1])}.")


_following = next_month_key       # by this name in tests/test_app.py


def already_here(config, primary: bool) -> None:
    """The first time on a computer: month folders already in the tool's folder, earliest first, one press each."""
    folders = [(folder, folder_month(folder)) for folder in starter_folders()]
    if not folders:
        return
    with st.container(border=True, key="already-here"):
        if len(folders) == 1:
            folder, found = folders[0]
            whose = (f"{md(found.clinic)}'s {found.label} files are" if found and found.clinic else
                     f"The {found.label} files are" if found else f"The files in {md(folder.name)} are")
            st.markdown(f"**{whose} already here,** in the tool's folder.")
        else:
            st.markdown("**These months' files are already here,** in the tool's folder. Start with the earliest: each "
                        "month carries forward to the next.")
        busy = processing()
        for index, (folder, found) in enumerate(folders):
            with st.container(horizontal=True, vertical_alignment="center"):
                if st.button(f"Process {found.label}" if found else f"Process {md(folder.name)}",
                             key=f"starter-{folder.name}", icon=":material/play_arrow:", disabled=busy,
                             type="primary" if primary and index == 0 else "secondary"):
                    start(config, folder, [])
                if len(folders) > 1:
                    st.caption(f":material/folder: {md(folder.name)}"
                               + (f" · {md(found.clinic)}" if found and found.clinic else ""), width="content")


def choose_files() -> tuple[Path | None, list, str]:
    """Where the month's files are: (a folder or zip on this computer, uploaded files, what is wrong with the choice)."""
    how = st.session_state.get("how", "folder")
    source, uploads, problem = None, [], ""
    if how == "path":
        typed = st.text_input("Where the month's folder is", key="folder-path",
                              placeholder="e.g. C:\\Close\\October_2026_Lakeshore",
                              help="The full location of the month's folder, or of a zip of it.")
        st.caption("To copy a folder's location: on a Mac, select it in Finder and press Option-Command-C. On Windows, "
                   "hold Shift, right-click the folder and choose Copy as path. The tool keeps its own copy of the "
                   "files, so the folder can be moved afterwards.")
        typed = (typed or "").strip().strip('"').strip("'")
        if typed:
            path = Path(typed).expanduser()
            if not path.exists():
                problem = f"Nothing was found at {path}. Check the location and try again."
            elif path.is_file() and path.suffix.lower() != ".zip":
                problem = f"{path.name} is a single file. Give the folder that holds the month's files, or a zip of it."
            else:
                source = path
    else:
        if how == "files":
            chosen = st.file_uploader("The month's files, or a zip of them", accept_multiple_files=True,
                                      key="upload-files", help="Select all the files at once, or a zip of the month's folder.")
        else:
            chosen = st.file_uploader("The month's folder", accept_multiple_files="directory", key="upload-folder",
                                      help="Choose the folder that holds the month's files. Your browser may ask you to "
                                           "confirm the upload.")
        uploads = list(chosen or [])
        st.caption("The folder can be anywhere on this computer: the tool keeps its own copy of the files.")
    with st.container(horizontal=True, gap="medium", key="other-ways"):
        for way, (label, icon) in WAYS.items():
            if way != how:
                st.button(f"{label} instead", key=f"how-{way}", type="tertiary", icon=icon,
                          on_click=st.session_state.__setitem__, args=("how", way))
    return source, uploads, problem


def read_back(names: list[str], sheets: dict[str, bytes], remembered: list) -> tuple[Found | None, bool]:
    """Say whose month the chosen files are, and where it falls among the months the tool remembers.

    Returns the month a run of them would be anchored on (None when no ledger export can be read) and whether they can
    be processed at all. Only to tell the controller what she chose: the run reads everything again.
    """
    summary = file_mix(names)
    ledgers = ledger_exports(sheets)
    if len(names) >= MOST_FILES:          # the tool would copy them all: not a month's files
        st.warning(f"This folder holds more than {MOST_FILES:,} files, far more than a month's. Choose the month's "
                   "folder, not, say, the whole Desktop.", icon=":material/warning:")
        return None, False
    if not ledgers:
        if any(name.lower().endswith(".zip") for name in names):
            st.info(f"{summary}. No ledger export is among the loose files; the run looks inside the zip for one.",
                    icon=":material/info:")
            return None, True
        st.warning(f"{summary}. None of them is a ledger export: a spreadsheet (.xlsx or .csv) with Date, Account, "
                   "Debit and Credit columns. The month cannot be processed without one.", icon=":material/warning:")
        return None, False
    found = ledgers[0]
    if not found.month:
        st.warning(f"{summary}. {md(found.file)} looks like the ledger export, but it cannot be read. Processing the "
                   "files says why.", icon=":material/warning:")
        return None, True
    st.markdown(f"#### :green[:material/check_circle:] {md(found.clinic) + ' · ' if found.clinic else ''}{found.label}")
    others = (f" There are {len(ledgers)} ledger exports: the one with the most entries is used, and the run says so."
              if len(ledgers) > 1 else "")
    st.caption(f"{summary}. The ledger export is {md(found.file)}.{others}")
    colour, text = place_in_order(found, remembered)
    icon = {"green": "check_circle", "orange": "warning", "gray": "info"}[colour]
    st.markdown(f":{colour}[:material/{icon}:] {text}")
    if any(known.clinic_key == found.key and known.month == found.month for known in remembered):
        if st.button(f"Open {found.label} instead", key="open-instead", icon=":material/arrow_forward:",
                     icon_position="right"):
            st.session_state["month_wanted"] = (found.key, found.month)
            st.switch_page(pages()["exceptions"])
    with st.expander(f"See the {plural(len(names), 'file')}"):
        st.text("\n".join(sorted(names)[:300]) + (f"\n... and {len(names) - 300} more" if len(names) > 300 else ""))
    return found, True


def place_in_order(found: Found, remembered: list) -> tuple[str, str]:
    """Where a month falls among the months the tool remembers for its clinic: (a colour, a sentence)."""
    months = sorted(known.month for known in remembered if known.clinic_key == found.key)
    label = found.label
    if found.month in months:
        later = [month for month in months if month > found.month]
        return "orange", (f"{label} is already processed. Processing it again replaces it with these files; your "
                          "decisions are kept." + (f" If anything changes, {_month_name(later[0])} then asks to be "
                                                   "updated." if later else ""))
    if not months:
        if remembered:
            return "gray", (f"No month is remembered for {md(found.clinic or 'this clinic')} yet, so this one starts "
                            "fresh. If the tool knows the clinic by another name, the run finds it by its bank accounts.")
        return "gray", ("Nothing is remembered yet, so this month starts fresh. If you have the month before it, add "
                        "that one first: each month carries forward to the next.")
    latest = months[-1]
    if found.month < latest:
        return "orange", (f"{label} comes before {_month_name(latest)}, the last month processed, which was processed "
                          f"without it. To carry {label} forward, process the later months' files again afterwards, in "
                          "order.")
    gap = []
    month = next_month_key(latest)
    while month < found.month:
        gap.append(month)
        month = next_month_key(month)
    if not gap:
        return "green", f"Carries on from {_month_name(latest)}."
    one = len(gap) == 1
    missing = _month_name(gap[0]) if one else f"{_month_name(gap[0])} to {_month_name(gap[-1])}"
    return "orange", (f"The last month processed is {_month_name(latest)}, so {missing} {'is' if one else 'are'} "
                      f"missing, and nothing carries forward from {'it' if one else 'them'}. Add {_month_name(gap[0])} "
                      "first if you have it.")


def starter_folders() -> list[Path]:
    """Month folders in the tool's folder (a ledger export at the top level), earliest month first, other than its own."""
    return [Path(folder) for folder in _month_folders(str(PROJECT_ROOT))]


@st.cache_data(ttl=30, show_spinner=False)
def _month_folders(root: str) -> list[str]:
    try:
        candidates = [folder for folder in Path(root).iterdir() if folder.is_dir()]
    except OSError:
        return []
    found: list[Path] = []
    for folder in candidates:
        if folder.name.startswith((".", "_")) or folder.name.lower() in TOOL_FOLDERS:
            continue
        try:              # a folder that cannot be read is left out, not the end of the list
            if any(path.is_file() and path.suffix.lower() in LEDGER_TYPES and looks_like_ledger(path)
                   for path in folder.iterdir()):
                found.append(folder)
        except OSError:
            continue
    return [str(folder) for folder in sorted(found, key=_month_order)[:6]]


def _month_order(folder: Path) -> tuple:
    """Earliest month first, by the month and year in the folder's name; folders without one after them, by name."""
    if found := MONTH_IN_NAME.search(folder.name):
        return 0, int(found.group(2)), MONTH_WORDS.index(found.group(1).lower()) + 1, folder.name.lower()
    if found := YEAR_MONTH_IN_NAME.search(folder.name):
        return 0, int(found.group(1)), int(found.group(2)), folder.name.lower()
    return 1, 0, 0, folder.name.lower()


ZIP_PASSWORD = ("That zip is protected with a password, so the tool cannot open it. Unzip it yourself (you will be asked "
                "for the password), then give the folder that comes out.")


def _has_password(bundle: zipfile.ZipFile) -> bool:
    return any(info.flag_bits & 0x1 for info in bundle.infolist())


def _zipped(archive, name: str) -> bytes:
    """One file from inside a zip (a path, or the zip's bytes), opening it again: it is closed once the files are listed."""
    with zipfile.ZipFile(archive) as bundle:
        return bundle.read(name)


def chosen_files(source: Path | None, uploads) -> tuple[list[str], dict[str, bytes], dict, str]:
    """The names of the files chosen (looking inside a zip), the spreadsheets among them (as bytes), the PDFs among them
    (each as a way to read it, so nothing is read until it is looked at), and what is wrong, if anything.

    Only to tell the controller what she chose, before anything is run.
    """
    names: list[str] = []
    sheets: dict[str, bytes] = {}
    pdfs: dict = {}

    def keep(name: str, read) -> None:
        if is_system_file(PurePosixPath(name.replace("\\", "/"))):
            return
        names.append(name)
        suffix = Path(name).suffix.lower()
        if suffix in LEDGER_TYPES:
            sheets[name] = read()
        elif suffix == ".pdf":
            pdfs[name] = read

    try:
        if source is not None and source.is_dir():
            for path in itertools.islice((p for p in source.rglob("*") if p.is_file()), MOST_FILES):
                keep(path.relative_to(source).as_posix(), path.read_bytes)
        elif source is not None:
            with zipfile.ZipFile(source) as bundle:
                if _has_password(bundle):
                    return [], {}, {}, ZIP_PASSWORD
                for name in bundle.namelist():
                    if not name.endswith("/"):
                        keep(name, lambda name=name: _zipped(source, name))
        for item in uploads:
            if item.name.lower().endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(item.getvalue())) as bundle:
                    if _has_password(bundle):
                        return [], {}, {}, ZIP_PASSWORD
                    for name in bundle.namelist():
                        if not name.endswith("/"):
                            keep(name, lambda name=name, data=item.getvalue(): _zipped(io.BytesIO(data), name))
            else:
                keep(item.name, item.getvalue)
    except zipfile.BadZipFile:
        return [], {}, {}, ("That zip file cannot be opened: it may be damaged, or not finished downloading. Make the zip "
                        "again, or give the folder itself.")
    except OSError as error:
        return [], {}, {}, f"The files cannot be read: {error}"
    except Exception as error:          # nothing in a look at the files may stop the page
        return [], {}, {}, (f"The files cannot be read ({type(error).__name__}: {error}). If they are in a zip, unzip it "
                            "and give the folder instead.")
    if not names and (source is not None or uploads):
        where = "That folder" if source is not None and source.is_dir() else "That zip" if source is not None else "The upload"
        return [], {}, {}, f"{where} has no files in it that the tool can use. Check that it is the month's folder."
    return names, sheets, pdfs, ""


@st.cache_data(max_entries=64, show_spinner=False)
def _ledger_summary(suffix: str, data: bytes) -> tuple[str, str, int] | None:
    """(clinic, month, entries) when a spreadsheet is a ledger export, else None. The month is "" when it cannot be read."""
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / f"file{suffix}"
        path.write_bytes(data)
        if not looks_like_ledger(path):
            return None
        try:
            ledger = read_ledger(path)
        except Exception:         # a ledger export by its columns that cannot be read: the run says why
            return "", "", 0
        return ledger.clinic or ledger.entity, month_key(ledger.period_end), len(ledger.lines)


def ledger_exports(sheets: dict[str, bytes]) -> list[Found]:
    """The spreadsheets that are a ledger export (Date, Account, Debit and Credit columns), whose month each is for,
    the one with the most entries first: that is the one a run uses."""
    found = []
    for name, data in sheets.items():
        summary = _ledger_summary(Path(name).suffix.lower(), data)
        if summary is not None:
            clinic, month, entries = summary
            # The clinic's memory is filed the way the run files it (monthend.engine.clinic_memory).
            found.append(Found(file=name, clinic=clinic, key=slug(clinic or "clinic") or "clinic", month=month,
                               entries=entries))
    return sorted(found, key=lambda item: item.entries, reverse=True)


@st.cache_data(max_entries=256, show_spinner=False)
def _pdf_pages_summary(data: bytes) -> tuple[list[int], int, str] | None:
    """(pages missing, pages it says it has, the account if it is a bank statement) for a typed PDF that prints its
    page count. None when there is nothing to judge as the files are chosen: no "Page n of N" anywhere, or a page
    that is a scan (the run reads scans, and still raises a missing page of a statement)."""
    try:              # a file it cannot make sense of is simply not judged: nothing here may stop the page
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "file.pdf"
            path.write_bytes(data)
            pages = pdf_pages(path)
            if not pages or any(not page.words for page in pages):
                return None
            if any(page.picture for page in pages) and pages_with_hidden_text(path):
                return None               # a scanner's own reading under a scan, not typed text
        expected = own_page_count(pages)
        if not expected:
            return None
        text = "\n".join(page.text() for page in pages)
        account = read_statement(pages, "file.pdf", "text").account if looks_like_statement(text) else ""
        return missing_pages(pages), expected, account or ""
    except Exception:
        return None


def pages_to_ask_for(found: list[tuple[str, list[int], int, str]]) -> list[tuple[str, list[int], int, str]]:
    """Of (file, pages missing, pages it says it has, account), the documents to ask for again, in the order given.

    A bank statement is asked for only when no copy of that account's statement among the files
    is whole, and then only the copy with the fewest pages missing: the run uses the most
    complete copy, and says the rest were not used.
    """
    whole = {account for _, missing, _, account in found if account and not missing}
    fewest: dict[str, tuple] = {}
    for item in found:
        _, missing, _, account = item
        if missing and account and account not in whole:
            if account not in fewest or len(missing) < len(fewest[account][1]):
                fewest[account] = item
    return [item for item in found if item[1] and (not item[3] or fewest.get(item[3]) is item)]


def pages_phrase(numbers: list[int]) -> str:
    """[3] -> "page 3"; [2, 3, 5] -> "pages 2, 3 and 5"."""
    if len(numbers) == 1:
        return f"page {numbers[0]}"
    return "pages " + ", ".join(str(n) for n in numbers[:-1]) + f" and {numbers[-1]}"


def missing_pages_notice(pdfs: dict) -> None:
    """Documents that say they have more pages than they hold, named as soon as the files are chosen, with what to ask
    for. Nothing waits on it: the files can be processed as they are."""
    found = []
    for name, read in pdfs.items():
        try:
            summary = _pdf_pages_summary(read())
        except Exception:     # gone, or a zip changed since it was listed: not judged, and nothing held up
            continue
        if summary:
            found.append((name, *summary))
    asks = pages_to_ask_for(found)
    if not asks:
        return
    lines = [f"- **{md(name)}** is missing {pages_phrase(missing)} of {expected}. "
             + ("Ask the bank for the full statement." if account else "Ask whoever sent it for the full document.")
             for name, missing, expected, account in asks]
    one = len(asks) == 1 and len(asks[0][1]) == 1
    st.warning(f"**{'A page is' if one else 'Pages are'} missing.** The files can still be processed now. When the full "
               "copy comes, add it and process the month again.\n\n" + "\n".join(lines), icon=":material/find_in_page:")


def folder_month(folder: Path) -> Found | None:
    """Whose month a month folder holds, from the ledger export at its top."""
    try:
        sheets = {path.name: path.read_bytes() for path in folder.iterdir()
                  if path.is_file() and path.suffix.lower() in LEDGER_TYPES}
    except OSError:
        return None
    found = ledger_exports(sheets)
    return found[0] if found and found[0].month else None


def file_mix(names: list[str]) -> str:
    """What was chosen, in a line: "33 files: 2 spreadsheets, 27 PDFs, 4 photos"."""
    kinds = Counter()
    for name in names:
        suffix = Path(name).suffix.lower()
        if suffix in LEDGER_TYPES:
            kinds["spreadsheet"] += 1
        elif suffix == ".pdf":
            kinds["PDF"] += 1
        elif suffix in IMAGE_SUFFIXES:
            kinds["photo"] += 1
        elif suffix in WORD_TYPES:
            kinds["Word file"] += 1
        elif suffix == ".zip":
            kinds["zip file"] += 1
        else:
            kinds["other file"] += 1
    parts = [plural(kinds[kind], kind) for kind in ("spreadsheet", "PDF", "Word file", "photo", "zip file", "other file")
             if kinds[kind]]
    return f"{plural(len(names), 'file')}: {', '.join(parts)}"


def start(config, source: Path | None, uploads) -> None:
    """Start a run in the background and follow it on this screen. How files are read is chosen on the Set up page."""
    # The run reads the tool's own copy of the files, so where they came from can change afterwards.
    try:
        if source is None:
            run_id, source = service.stash_uploads(config, [(item.name, item.getvalue()) for item in uploads])
        else:
            run_id, source = service.stash_folder(config, source)
    except OSError as error:
        st.error(cannot_copy(error), icon=":material/error:")
        return
    refresh = st.session_state.pop("refresh_next", False)          # for the next run only
    service.start_run(config, source, run_id=run_id, refresh=refresh)    # the AI and OCR switches are in config
    st.session_state["run"] = run_id
    st.rerun()


def failure_advice(status) -> str:
    """What to do after a run stopped, in a line or two: by why it stopped, not one guess for every case."""
    if status.error == service.STOPPED:
        return "Earlier months and your decisions are as they were."
    if status.error.startswith(("No ledger export", "The zip ")):
        return "Nothing was changed: earlier months and your decisions are as they were."
    where = f" It stopped while: {status.stage[:1].lower() + status.stage[1:]}." if status.stage and status.stage != "Starting" else ""
    details = f" The full details are saved in `{status.details}`." if status.details else ""
    return (f"This is a fault in the tool, not in your files.{where} Earlier months and your decisions are as they were."
            f"{details} Send that file, or this message, to whoever supports the tool. Processing the same files again "
            "will stop in the same place, so in the meantime the month can be closed the usual way.")


def stage_position(stage: str) -> int | None:
    """Where a run's reported stage sits in RUN_STAGES; None for a stage this screen does not know."""
    if stage == "Starting":
        return 0
    stage = STAGE_PART_OF.get(stage, stage)
    return RUN_STAGES.index(stage) if stage in RUN_STAGES else None


def forget_run(run_id: str) -> None:
    """Stop following a run, so the Add files page is free for the next one (also after a browser refresh)."""
    st.session_state.pop("run", None)
    st.session_state.setdefault("finished_runs", set()).add(run_id)
    if "run" in st.query_params:
        del st.query_params["run"]


@st.fragment(run_every=1.0)
def follow_run(run_id: str) -> None:
    """Follow a run from its folder. A refresh or a second tab just reads the same folder again."""
    status = service.get_status(settings(), run_id)
    if status is None:
        st.warning("Those files are not being processed on this computer.", icon=":material/warning:")
        if st.button("Start another", type="primary"):
            forget_run(run_id)
            st.rerun()
        return
    if status.state == "running":
        started = dt.datetime.strptime(status.started, "%Y-%m-%d %H:%M:%S") if status.started else dt.datetime.now()
        elapsed = int((dt.datetime.now() - started).total_seconds())
        at = stage_position(status.stage)
        with st.container(border=True):
            st.markdown(f"**Processing the files** :gray[({plural(elapsed, 'second')} so far)]")
            if at is None:                  # a stage this screen does not know: say what it is doing
                st.markdown(f":blue[:material/autorenew:] {status.stage}")
            for index, label in enumerate(RUN_STAGES if at is not None else []):
                if index < at:
                    st.markdown(f":green[:material/check_circle:] {label}")
                elif index == at:
                    also = f": {status.stage[:1].lower() + status.stage[1:]}" if status.stage not in (label, "Starting", "Done") else ""
                    st.markdown(f":blue[:material/autorenew:] **{label}**{also}")
                else:
                    st.markdown(f":gray[:material/radio_button_unchecked: {label}]")
            if status.total > 1:
                fraction = min(max(status.done / status.total, 0.0), 1.0)
                st.progress(fraction, text=f"{status.stage}: {status.done} of {status.total}")
        st.caption("The first time a month's files are processed, every document is read, which takes up to a minute "
                   "or two; after that it takes seconds. This page can be refreshed or closed without stopping it.")
        return
    if status.state == "failed":
        st.error(f"**Processing stopped.** {md(status.error)}", icon=":material/error:")
        st.markdown(failure_advice(status))
        if st.button("Start again", type="primary", icon=":material/restart_alt:"):
            forget_run(run_id)
            st.rerun()
        return
    if "errors" in status.outputs:
        try:
            problems = Path(status.outputs["errors"]).read_text(encoding="utf-8").replace("\n", " ")
        except OSError:
            problems = "Not every file could be written."
        st.session_state["notice"] = (f"The files are processed, but not every output could be written: {problems} "
                                      "Review and send says what you can download.")
    # The month picker in the sidebar is already drawn in this pass, so the new month is handed
    # to the next pass, which sets the picker before drawing it.
    st.session_state["month_wanted"] = (status.clinic_key, status.month)
    st.session_state["just_ran"] = run_id
    forget_run(run_id)
    st.rerun()


# --------------------------------------------------------------------------- Step 2: Exceptions


def exceptions_page() -> None:
    result = need_month("Exceptions", "exceptions")
    if result is None:
        return
    heading(result, "Exceptions", step="exceptions")
    exceptions = list(result.report.exceptions)
    still = to_look_at(result)
    if st.session_state.pop("fresh_run", None):
        just_processed(result)
    stale_warning(result, "exceptions")
    if files_gone(result):
        with st.container(border=True, horizontal=True, vertical_alignment="center"):
            st.markdown(f":orange[:material/warning:] **{result.month_label}'s files are no longer where they were read "
                        f"from** ({md(result.source)}). Nothing can be saved here until the month's files are added "
                        "again.", width="stretch")
            go_button("Add the files again", "run", key="gone-run", primary=False)
    if not exceptions:
        next_bar("**There are no exceptions this month.** Next: check the report and send it.", "Review and send",
                 "review", key="next-exceptions")
    else:
        if not still:
            waiting = sum(1 for f in exceptions if f.status == WAITING)
            goes = "" if not waiting else (" The one waiting on someone goes on the report with your explanation."
                                           if waiting == 1 else
                                           f" The {waiting} waiting on someone go on the report with your explanations.")
            next_bar(f"**Nothing left to look at.**{goes} Next: check the report and send it.", "Review and send",
                     "review", key="next-exceptions")
        state_counts(exceptions)
        current = one_at_a_time(result, exceptions)
        exception_list(exceptions, current)
    for_information(result)
    for_reference(result)


def state_counts(exceptions: list) -> None:
    """How the month's exceptions stand, in one line, in the same words each one uses."""
    counts = Counter(f.status for f in exceptions)
    with st.container(horizontal=True, gap="small", vertical_alignment="center"):
        for state in STATES:
            if counts[state]:
                st.badge(f"{counts[state]} {status_label(state).lower()}", color=STATE_COLOUR[state],
                         icon=STATE_ICON[state])


def just_processed(result: MonthResult) -> None:
    """How the files went, said once, straight after they are processed, above the work they leave."""
    accounts = result.bank_accounts_count
    reconciled = result.reconciled_count
    parts = [f"{reconciled} of {plural(accounts, 'bank account')} reconciled",
             f"{plural(len(result.payables.records), 'invoice')} logged"]
    if result.resolved and result.previous_month:
        parts.append(f"{len(result.resolved)} of {_month_name(result.previous_month)}'s exceptions cleared")
    show = st.success if result.all_reconciled else st.warning
    show(f"**{result.month_label}'s files are processed:** {', '.join(parts)}.", icon=":material/check_circle:")
    change = st.session_state.pop("file_change", None)
    if change and tuple(change["month"]) == (result.clinic_key, result.month):
        now = {f.identity for f in result.report.exceptions}
        cleared = [title for identity, title in change["before"].items() if identity not in now]
        new = [f.title for f in result.report.exceptions if f.identity not in change["before"]]
        said = (f"{plural(len(cleared), 'exception')} cleared: " + "; ".join(md(short(title)) for title in cleared) + "."
                if cleared else "No exception cleared.")
        if new:
            said += f" {plural(len(new), 'new exception')}: " + "; ".join(md(short(title)) for title in new) + "."
        st.info(f"**{md(change['what'])}.** {said}", icon=":material/upload_file:")


# --------------------------------------------------------------------------- a file added or replaced later


def fix_controls(result: MonthResult, finding) -> bool:
    """The file that clears this exception, when a file can: chosen here with an explanation, then the month is
    processed again with it. True when a file is asked for."""
    fix = fix_for(finding)
    if fix is None:
        return False
    names = {row.name for row in result.inventory}
    replaces = file_to_replace(finding, fix, result.ledger_file, names)
    shared, leave_out = "", ""
    if fix.kind == "replace" and replaces and holds_several(
            replaces, [d.file for d in result.documents + result.failed_documents]):
        # Put in place of whole, the file would take its other invoices out of the month with it: the new copy is
        # added, and only this invoice is left out. One the tool could not read cannot be left out on its own.
        shared, leave_out, replaces = replaces, finding_document(result, finding) or "", ""
        if not leave_out:
            st.caption(f"{md(PurePosixPath(shared).name)} holds other invoices too, so it is not replaced whole: enter "
                       "this invoice's figures from the corrected copy below instead.")
            return False
    if fix.kind == "replace" and not replaces and not leave_out:   # its document is not among the month's files
        fix = Fix("add", fix.label.replace("Replace with", "Add"), fix.what)
    st.markdown(f"**{fix.label}**")
    if fix.kind == "ledger":
        st.caption(f"Book the entry in the accounting system first, then export the ledger again and add it here. "
                   f"It takes the place of {md(replaces)}.")
    elif replaces:
        st.caption(f"It takes the place of {md(replaces)} in {result.month_label}'s files.")
    elif leave_out:
        st.caption(f"It takes the place of {md(document_name(leave_out))}, which is left out of the month with your "
                   f"explanation as the reason: {md(PurePosixPath(shared).name)} holds other invoices too, and they stay.")
    else:
        st.caption(f"It is added to {result.month_label}'s files.")
    add_and_process(result, key=f"fix-{slug(finding.identity)}", replaces=replaces, many=fix.kind == "add",
                    button=fix.label, explain=True, leave_out=leave_out)
    st.caption("The month is processed again in seconds, and your explanations are kept. So are the files as they "
               "were, so this can be undone on the Add files page.")
    return True


def month_files(result: MonthResult | None) -> None:
    """For the month in hand: add a file that came late, or put a better copy in place of one, without the rest again."""
    if result is None or not result.month:
        return
    with st.expander(f"Add or replace a file in {result.month_label}", icon=":material/upload_file:"):
        st.caption("For a document that came after the month was processed, the ledger exported again once entries are "
                   "booked, or a better copy of a document already here. Only the new file is needed. The month is "
                   "processed again in seconds, and your explanations are kept.")
        names = sorted((row.name for row in result.inventory if row.kind != "other"),
                       key=lambda name: (name != result.ledger_file, name.lower()))
        kinds = {row.name: KIND_LABELS.get(row.kind, row.kind) for row in result.inventory}
        replaces = st.selectbox("Does it take the place of a file already here?", [""] + names, key="replace-which",
                                format_func=lambda name: f"{name} ({kinds.get(name, '')})" if name else
                                "No: it is a new document")
        add_and_process(result, key=f"month-files-{'replace' if replaces else 'add'}", replaces=replaces,
                        many=not replaces, button="Replace it and process the month" if replaces else
                        "Add and process the month")
        if result.changes:
            st.markdown("**Added or replaced since the month was first processed**")
            for change in result.changes:
                added = ", ".join(change.added)
                st.caption(f"{change.at}, {md(change.by)}: " + (f"{md(change.replaced)} replaced by {md(added)}."
                                                                if change.replaced else f"{md(added)} added."))
            earlier = service.earlier_files(settings(), result)
            busy = earlier is not None and processing()
            if earlier is not None and st.button("Undo the last of these", key="undo-file-change",
                                                 icon=":material/undo:", disabled=busy):
                last = result.changes[-1]
                what = (f"Back to {last.replaced} in place of {', '.join(last.added)}" if last.replaced else
                        f"Back to the files before {', '.join(last.added)} was added")
                try:
                    run_id = service.start_run(settings(), earlier)
                except OSError:
                    st.error(cannot_save("Going back to the earlier files"), icon=":material/error:")
                else:
                    process_files(result, run_id, what)


def add_and_process(result: MonthResult, key: str, replaces: str, many: bool, button: str, explain: bool = False,
                    leave_out: str = "") -> None:
    """Choose the file or files, then process the month again with them: in place of ``replaces``, if it is set.

    ``explain``: ask for the controller's explanation, which is required, and keep it with the change (the workbook's
    Run notes print it). Fixing an exception asks for one; adding a file on the Add files page does not.
    ``leave_out``: one invoice of a file that holds several ("file#p3"), left out of the month in the same step, with
    the explanation as its reason, so the new copy takes its place and the file's other invoices stay.
    """
    gone = files_gone(result)
    fresh = st.session_state.get("files-added", 0)            # a new count after each addition empties the chooser
    picked = st.file_uploader("The new file" + ("s" if many else ""), accept_multiple_files=many, key=f"{key}-{fresh}",
                              label_visibility="collapsed")
    picked = [item for item in (picked if many else [picked]) if item is not None]
    note = st.text_area("Explanation *", key=f"{key}-why-{fresh}", height=68, placeholder=(
        "What the file is and where it came from. For example: The full statement, downloaded from the bank's "
        "website.")) if explain else ""
    if gone:
        st.caption(FILES_MISSING)
    busy = processing()
    if not st.button(button, key=f"{key}-go", type="primary", icon=":material/upload_file:",
                     disabled=gone or busy or not picked):
        return
    if explain and not note.strip():
        st.error("Write an explanation first. It is kept with the file, in the workbook's Run notes.",
                 icon=":material/error:")
        return
    try:
        run_id, source = service.add_files(settings(), result, [(item.name, item.getvalue()) for item in picked],
                                           replaces=replaces, user=user(), note=note)
    except ValueError as error:
        st.error(str(error), icon=":material/error:")
        return
    except OSError as error:      # the month's files gone (said in the service's words), or a copy that failed
        gone_now = isinstance(error, FileNotFoundError) and error.errno is None
        st.error(str(error) if gone_now else cannot_copy(error), icon=":material/error:")
        return
    if leave_out and not saved(lambda: service.exclude_document(settings(), result, leave_out, note, user=user()),
                               icon=":material/error:"):
        return
    names = ", ".join(item.name for item in picked)
    instead = document_name(leave_out) if leave_out else replaces
    process_files(result, service.start_run(settings(), source, run_id=run_id),
                  f"{names} in place of {instead}" if instead else f"Added {names}")


def process_files(result: MonthResult, run_id: str, what: str) -> None:
    """Follow a run of the month on the Add files page, then say on Exceptions what it cleared."""
    st.session_state["file_change"] = {"month": (result.clinic_key, result.month), "what": what,
                                       "before": {f.identity: f.title for f in result.report.exceptions}}
    st.session_state["run"] = run_id
    st.session_state["files-added"] = st.session_state.get("files-added", 0) + 1
    st.switch_page(pages()["run"])


def go_to(identity: str, position: int | None = None) -> None:
    """A button's callback: show this exception (the one at ``position`` in the list, when two share an identity)."""
    st.session_state["exceptions-focus"] = identity
    st.session_state["exceptions-at"] = position


def on_show(exceptions: list) -> int:
    """Where the exception on show is in the list. By its identity, so a change that re-sorts the list keeps it; and
    by its place when two share one (two identical bank fees on one day), so each can be opened and Next moves on."""
    identities = [f.identity for f in exceptions]
    focus = st.session_state.get("exceptions-focus")
    if focus not in identities:
        focus = next((f.identity for f in exceptions if f.status == TO_LOOK_AT), identities[0])
    at = st.session_state.get("exceptions-at")
    return at if isinstance(at, int) and 0 <= at < len(identities) and identities[at] == focus else identities.index(focus)


def one_at_a_time(result: MonthResult, exceptions: list):
    """The exception on show: what was found, the suggested step and its document, then what happens next.

    It opens on the first one still to look at. Previous and Next go through them all, in the
    workbook's order and with its numbers.
    """
    identities = [f.identity for f in exceptions]
    index = on_show(exceptions)
    finding = exceptions[index]
    with st.container(border=True, key="current-exception"):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.button("Previous", key="previous", icon=":material/arrow_back:", disabled=index == 0,
                      on_click=go_to, args=(identities[max(index - 1, 0)], max(index - 1, 0)))
            st.markdown(f"**No. {index + 1}** of {len(exceptions)}", width="content")
            st.button("Next", key="next", icon=":material/arrow_forward:", icon_position="right",
                      disabled=index == len(exceptions) - 1, on_click=go_to,
                      args=(identities[min(index + 1, len(identities) - 1)], min(index + 1, len(identities) - 1)))
        st.markdown(f"#### {md(finding.title)}")
        with st.container(horizontal=True, gap="small"):
            st.badge(status_label(finding.status), color=STATE_COLOUR.get(finding.status, "gray"),
                     icon=STATE_ICON.get(finding.status))
            if finding.first_seen and finding.first_seen != result.month:
                st.badge(f"First raised {_month_name(finding.first_seen)}", color="gray", icon=":material/history:")
            if finding.for_marcus:
                st.badge("On Marcus's report", color="gray", icon=":material/summarize:")
        if finding.back_because:
            st.warning(f"{md(finding.back_because)} It needs a fresh look.", icon=":material/update:")
        left, right = st.columns([3, 2], gap="large")
        with left:
            if finding.detail:
                st.markdown(md(finding.detail))
            if finding.suggestion:
                st.info(md(finding.suggestion), title="Suggested step", icon=":material/lightbulb:")
            if finding.entry:
                st.markdown(f"**Suggested entry**, dated {day_text(finding.entry.date)}: {md(finding.entry.memo)}")
                st.dataframe([{"Account": name, "Debit": number(debit) or None, "Credit": number(credit) or None}
                              for name, debit, credit in finding.entry.lines], hide_index=True, placeholder="",
                             column_config={"Debit": money_column("Debit"), "Credit": money_column("Credit")})
                st.caption("The tool never posts to the ledger. Book the entry yourself only if you agree with it.")
            if finding.sources:
                st.caption("Source: " + md(finding.source_text()))
            what_next(result, finding, exceptions, index)
        with right:
            show_source(result, finding.sources, key=finding.identity)
    return finding


def what_next(result: MonthResult, finding, exceptions: list, index: int) -> None:
    """What happens to the exception: fixed, waiting on someone, or accepted as it is. Each needs an explanation.

    "Fix it" is offered only when something here can change what the month shows; it is chosen to
    start with when a file is known to clear the exception, or a fix is already in place.
    """
    fixable = can_fix(result, finding)
    options = ([FIX] if fixable else []) + [WAIT, ACCEPT]
    key = f"what-next-{finding.identity}"
    if st.session_state.get(key) not in options:
        st.session_state[key] = {WAITING: WAIT, ACCEPTED: ACCEPT}.get(
            finding.status, FIX if fixable and (fix_for(finding) is not None or fix_in_place(result, finding)) else None)
    with st.container(border=True, key="what-next"):
        st.markdown("**What happens next?**")
        choice = st.segmented_control("What happens next?", options, key=key, label_visibility="collapsed",
                                      format_func=lambda option: f"{CHOICE_ICON[option]} {option}")
        if choice is None:
            st.caption(("Fix it if a document is the problem. " if fixable else "No file clears this one. ")
                       + "Otherwise say who you are waiting on, or accept it as it is. Each needs an explanation.")
        elif choice == FIX:
            fix_it(result, finding)
        else:
            decide(result, finding, exceptions, index, WAITING if choice == WAIT else ACCEPTED)


def decide(result: MonthResult, finding, exceptions: list, index: int, status: str) -> None:
    """Record the exception as Waiting or Accepted, with the controller's explanation, which is required. Saving opens
    the next one still to look at."""
    order = list(range(index + 1, len(exceptions))) + list(range(index))
    at = next((position for position in order if exceptions[position].status == TO_LOOK_AT), None)
    following = exceptions[at] if at is not None else None
    gone = files_gone(result)
    waiting = status == WAITING
    with st.form(f"decide-{status}-{finding.identity}", border=False):
        note = st.text_area("Explanation *", value=finding.note, placeholder=(
            "Who or what you are waiting for, and when you expect it. For example: Asked the vendor for the invoice "
            "on Oct 2." if waiting else "Why it is right as it is. For example: The vendor confirmed two separate "
            "deliveries."))
        st.caption(what_it_does(finding, status))
        if gone:
            st.caption(":orange[:material/warning:] Saving is off until the month's files are added again.")
        busy = processing()
        if st.form_submit_button("Mark as waiting on someone" if waiting else "Accept as is", type="primary",
                                 disabled=gone or busy,
                                 icon=CHOICE_ICON[WAIT if waiting else ACCEPT], key=f"save-{status.lower()}"):
            if not saved(lambda: service.save_review(settings(), result, finding.identity, status, note, user=user()),
                         what="Your decision", icon=":material/error:"):
                return
            hold_focus("exceptions", following.identity if following else finding.identity, at if following else index)
            done = "Marked as waiting on someone." if waiting else "Accepted as is."
            update_month(result, f"{done} Next: {short(following.title)}" if following else
                         f"{done} Nothing is left to look at.")


def what_it_does(finding, status: str) -> str:
    """What saving the exception as Waiting or Accepted does, in a sentence or two."""
    if status == WAITING:
        fix = fix_for(finding)
        then = f" When {fix.what} comes, add it under Fix it." if fix is not None else ""
        return ("It stays on your list and comes back next month with your explanation, until the files clear it."
                + then)
    text = "It moves down your list, and your explanation prints with it in the workbook and on the report."
    if finding.rule in ABOVE_CONTRACT:
        text += (" It stays at the top of Marcus's report all the same: only an amendment signed by both parties clears "
                 "a price rise.")
    elif finding.for_marcus:
        text += " It stays on Marcus's report, with your explanation."
    return text + " If its figures change, it comes back to look at."


def can_fix(result: MonthResult, finding) -> bool:
    """Whether anything here can change what the month shows for this exception: a file to add or replace, a document
    to leave out or put back, an invoice's figures to correct, or the contract's own controls."""
    return (fix_for(finding) is not None or bool(finding_documents(result, finding)) or unread_file(finding) is not None
            or (finding.rule == "contract_left_out" and bool(finding.sources))
            or (finding.family == "contracts" and finding.rule != "contract_left_out"
                and getattr(finding_contract(result, finding), "sha", "")))


def fix_in_place(result: MonthResult, finding) -> bool:
    """Whether one of this exception's documents is already left out, or has the controller's own figures."""
    documents = set(finding_documents(result, finding))
    return bool(documents & (set(service.excluded_files(settings(), result))
                             | set(service.corrected_files(settings(), result))))


def unread_file(finding) -> str | None:
    """For an invoice the tool could not read: its file, so the controller can enter its figures."""
    if finding.rule in {"document_unreadable", "document_failed"} and finding.sources and finding.sources[0].file:
        return finding.sources[0].file
    return None


def fix_it(result: MonthResult, finding) -> None:
    """Every way to fix the exception here: the file that clears it first, when one does, then what can be done to
    the documents it is about. Each asks for an explanation or a reason, and processes the month again."""
    focus = ("exceptions", finding.identity)
    asked = fix_controls(result, finding)
    documents = finding_documents(result, finding)
    contract = finding_contract(result, finding) if finding.family == "contracts" else None
    unread = unread_file(finding)
    if asked and (documents or unread or contract is not None or finding.rule == "contract_left_out"):
        st.caption("Or, if a document itself is the problem:")
    for position, document in enumerate(documents):
        exclusion_controls(result, document, key=f"x{position}-{finding.identity}", focus=focus)
    if documents:
        correction_controls(result, documents[0], key=f"c-{finding.identity}", focus=focus,
                            document=document_read(result, documents[0]))
    elif unread is not None:
        failed = next((d for d in result.failed_documents if d.ref().file == unread
                       and d.ref().page == (finding.sources[0].page or 1)), None)
        correction_controls(result, failed.file if failed is not None else unread, key=f"c-{finding.identity}",
                            focus=focus, document=failed)
    elif finding.rule == "contract_left_out" and finding.sources:
        exclusion_controls(result, finding.sources[0].file, key=f"cx-{finding.identity}", focus=focus)
    # An invoice above its contract may be the invoice read wrong, or the contract: both can be put right here.
    if contract is not None and finding.rule != "contract_left_out":
        contract_controls(result, contract, key=f"k-{finding.identity}", focus=focus)


def finding_contract(result: MonthResult, finding):
    """The contract an exception is about, when one of its sources is the contract's file or an amendment to it."""
    for ref in finding.sources:
        for contract in result.contracts:
            if ref.file and (ref.file == contract.file or any(term.file == ref.file for term in contract.terms)):
                return contract
    return None


def finding_document(result: MonthResult, finding) -> str | None:
    """The document an exception is about, as the month names it, for leaving it out.

    A file holding several invoices names the later ones "file#p<page>" after the page each
    starts on, and their exceptions point at a page of the file. The invoice is the one that
    starts last at or before that page (one may run over two pages). Taken by the file name
    alone, leaving one out would leave out the file's first invoice instead, and change the
    wrong figures.
    """
    names = {doc.file for doc in result.documents}
    return next(filter(None, (_document_at(names, ref) for ref in finding.sources)), None)


def finding_documents(result: MonthResult, finding) -> list[str]:
    """Every document the exception is about, as the month names them, in the order its sources give: both copies of a
    likely duplicate, for one, so the one left out is the one the controller chooses."""
    names = {doc.file for doc in result.documents}
    return list(dict.fromkeys(filter(None, (_document_at(names, ref) for ref in finding.sources))))


def _document_at(names: set[str], ref) -> str | None:
    """The document one source points at, among the month's documents ``names`` (see ``finding_document``)."""
    if not ref.file:
        return None
    starts = [int(name[len(ref.file) + 2:]) for name in names
              if name.startswith(f"{ref.file}#p") and name[len(ref.file) + 2:].isdigit()]
    before = [start for start in starts if start <= (ref.page or 1)]
    if before:
        return f"{ref.file}#p{max(before)}"
    return ref.file if ref.file in names else None


def exception_list(exceptions: list, current) -> None:
    """Every exception in one list, numbered as in the workbook, with the one on show selected. A click on any row
    opens it."""
    identities = [f.identity for f in exceptions]
    version = st.session_state.get("exception-list", 0)
    shown = on_show(exceptions)
    key = f"exception-list-{shown}-{current.identity}-{version}"

    def opened() -> None:
        selection = st.session_state[key]["selection"]
        rows = [cell[0] for cell in selection.get("cells", [])] or selection.get("rows", [])
        if rows:
            go_to(identities[rows[0]], rows[0])
        st.session_state["exception-list"] = version + 1       # a fresh list, with the one now on show selected

    st.markdown(f"**All {plural(len(exceptions), 'exception')}**")
    st.dataframe(
        [{"No.": position, "Status": f"{STATE_MARK.get(f.status, '')} {status_label(f.status)}".strip(), "Exception": f.title,
          "Amount": number(f.amount), "Explanation": f.note}
         for position, f in enumerate(exceptions, 1)],
        hide_index=True, width="stretch", placeholder="", key=key, on_select=opened,
        selection_mode=["single-row-required", "single-cell"],
        selection_default={"selection": {"rows": [shown]}},
        column_config={"No.": st.column_config.NumberColumn(width=44), "Status": st.column_config.TextColumn(width=150),
                       "Exception": st.column_config.TextColumn(width=560), "Amount": money_column("Amount"),
                       "Explanation": st.column_config.TextColumn(width=320)})
    st.caption("Click a row to open it.")


def for_information(result: MonthResult) -> None:
    """Notes worth knowing, numbered after the exceptions as in the workbook. Nothing to do about them here."""
    notes = result.report.notes
    if not notes:
        return
    first = len(result.report.exceptions) + 1
    with st.expander(f"For information ({len(notes)})", icon=":material/info:"):
        st.caption("Worth knowing, but none of these is an exception. They are listed in the workbook too.")
        for number, note in enumerate(notes, first):
            if number > first:
                st.divider()
            marcus = "  :gray-badge[:material/summarize: On Marcus's report]" if note.for_marcus else ""
            st.markdown(f"**{number}. {md(note.title)}**{marcus}")
            if note.detail:
                st.markdown(md(note.detail))
            if note.suggestion:
                st.markdown(f"*Suggested step:* {md(note.suggestion)}")
            if note.sources:
                st.caption("Source: " + md(note.source_text()))


def for_reference(result: MonthResult) -> None:
    """What came with the files, and what has gone since last month. To consult; nothing to act on."""
    for name, text in result.cover_notes:
        with st.expander(f"Cover note that came with the files: {name}", icon=":material/mail:"):
            st.caption("Shown for reference only. Nothing in it changes a figure: put what it tells you in the "
                       "explanation of the exception it explains.")
            st.text(text)
    if result.resolved:
        with st.expander(f"Cleared since {_month_name(result.previous_month)} ({len(result.resolved)})",
                         icon=":material/task_alt:"):
            st.caption("Last month's exceptions that this month's files no longer show.")
            for memo in result.resolved:
                st.markdown(f":green[:material/check:] {md(memo.title)}")


# --------------------------------------------------------------------------- Step 3: Review and send


def review_page() -> None:
    result = need_month("Review and send", "review")
    if result is None:
        return
    heading(result, "Review and send", step="review")
    exceptions = result.report.exceptions
    still = to_look_at(result)
    reconciled, accounts = result.reconciled_count, result.bank_accounts_count
    stale = service.is_stale(settings(), result)

    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(border=True):
            st.markdown("**Before you send**")
            check(result.all_reconciled, f"Bank accounts reconciled: {reconciled} of {accounts}.",
                  f"Bank accounts reconciled: {reconciled} of {accounts}.", "bank", "See why", "fix-bank")
            check(not still, f"No exception left to look at ({len(exceptions)} in all)." if exceptions else
                  "There are no exceptions this month.", f"{plural(len(still), 'exception')} still to look at.",
                  "exceptions", "Work through them", "fix-exceptions")
            check(not stale, "The month is up to date.",
                  "An earlier month has changed since this one was processed, so it needs updating.")
            busy = stale and processing()
            if stale and st.button("Update this month", key="stale-review", icon=":material/refresh:",
                                   disabled=files_gone(result) or busy):
                update_month(result, "The month has been brought up to date.", recorded=False)
    with right:
        st.markdown("**Download**")
        downloads(result, "review", primary=True)
        st.caption("The report is for the fund's operating partner: his layout, with the contract renewals to decide "
                   "on top, and every number naming its source. The workbook is your tracking workbook, filled in, "
                   "with the same report as its report tab and added tabs for the exceptions, the entries to book and "
                   "how the report ties to the ledger.")

    st.subheader("The report")
    report_sheet(result)

    with st.expander(f"The {plural(len(result.inventory), 'file')} read, and how they were processed",
                     icon=":material/folder_open:"):
        built_on = f"building on {_month_name(result.previous_month)}" if result.previous_month else \
            "the first month for this clinic, so nothing was carried forward"
        once = sum(1 for doc in result.documents if doc.reader.startswith("ocr") and "ai" not in doc.reader.split("+"))
        ai = "No AI reading was needed."
        if result.ai_calls or result.ai_from_saved:
            cost = f", about ${result.ai_cost:.2f}" if result.ai_cost else ""
            ai = f"AI readings: {result.ai_calls} new{cost}; {result.ai_from_saved} reused from saved readings."
        elif once:
            ai = f"No AI reading: {plural(once, 'scan or photo', 'scans and photos')} read once, on this computer."
        st.markdown(f"Processed {day_text(result.run_at)} at {result.run_at:%H:%M}, in {result.seconds} seconds, {built_on}. {ai}")
        for note in result.ai_notes:
            st.caption(md(note))
        kinds = Counter(row.kind for row in result.inventory)
        st.caption(", ".join(plural(kinds[kind], KIND_LABELS.get(kind, kind).lower(), KINDS_PLURAL.get(kind))
                             for kind in KIND_LABELS if kinds[kind]).capitalize() + ".")
        st.dataframe([{"File": row.name, "Recognised as": KIND_LABELS.get(row.kind, row.kind), "Read by": how_read(row.read_by),
                       "Note": row.note} for row in result.inventory], hide_index=True, width="stretch",
                     column_config={"Read by": st.column_config.TextColumn(help=READ_BY_HELP),
                                    "Note": st.column_config.TextColumn(width="large")})
        if result.skipped_files:
            st.caption("Skipped system files: " + md(", ".join(result.skipped_files)))


def money_text(amount) -> str:
    """An amount as the workbook shows it: 1,234.50, (170.00) below zero, and a dash for zero."""
    if amount is None:
        return ""
    return "-" if amount == 0 else fmt(amount)


def report_sheet(result: MonthResult) -> None:
    """The report as it is sent: the sections, rows and wording of the Excel sheet, from the same figures."""
    report = result.report
    figure = st.column_config.TextColumn(alignment="right")
    wide = st.column_config.TextColumn(width="large")
    st.markdown(f"**{md(report.title)}**")
    if report.subtitle:
        st.caption(md(report.subtitle))
    st.markdown(f"**Upcoming renewals (notice due in the next {RENEWAL_DAYS} days)**")
    due = sheet.renewals(result)
    if due is None:
        st.warning(sheet.RENEWALS_NOT_CHECKED, icon=":material/warning:")
    elif not due:
        st.caption(f"None in the next {RENEWAL_DAYS} days.")
    else:
        st.dataframe(
            [{"Vendor": renewal.vendor, "Decide by": day_text(renewal.deadline),
              "Current term ends": day_text(renewal.term_end),
              "A year at the contract price": money_text(renewal.yearly),
              "What to decide": decide} for renewal, decide in due],
            hide_index=True, width="stretch", row_height=56,
            column_config={"A year at the contract price": figure, "What to decide": wide})
    if not result.contracts_checked:
        st.warning(sheet.CONTRACTS_NOT_CHECKED, icon=":material/warning:")
    elif report.contract_rows:
        contracts = report.contract_rows
        st.dataframe(
            [{"Contract vendor": row.vendor, "Monthly amount per contract": money_text(row.contract_amount),
              "Invoiced this month": money_text(row.invoiced),
              "Above / (below) contract": sheet.NOT_CHECKED if row.flag == "not_checked" else money_text(row.variance),
              "Paid this month (including HST)": money_text(row.paid),
              "Source (file and page, or GL entry)": sheet.sources(row.sources, row.contract_file),
              "Note": sheet.contract_note(row, report)} for row in contracts],
            hide_index=True, width="stretch", row_height=72, height=72 * len(contracts) + 38,
            column_config={"Monthly amount per contract": figure, "Invoiced this month": figure,
                           "Above / (below) contract": figure, "Paid this month (including HST)": figure,
                           "Source (file and page, or GL entry)": wide, "Note": wide})
        if set_aside := sheet.contracts_set_aside(result):
            st.caption(set_aside)
    categories = [{"Other spend by category": row.label, "Invoiced this month": money_text(row.invoiced),
                   "Number of invoices": row.count, "Largest vendor": row.largest_vendor,
                   "Source": sheet.category_source(row), "Note": row.note} for row in report.category_rows]
    categories.append({"Other spend by category": "Total vendor spend this month (before HST)",
                       "Invoiced this month": money_text(report.report_spend), "Number of invoices": None,
                       "Largest vendor": "", "Source": "Contract vendors and the categories above",
                       "Note": "Ties to the ledger: see the Bridge tab of the tracking workbook."})
    st.dataframe(categories, hide_index=True, width="stretch", height=35 * len(categories) + 38, placeholder="",
                 column_config={"Invoiced this month": figure, "Source": wide, "Note": wide})
    st.markdown("**Exceptions the controller needs to look at**")
    lines = [{"No.": str(number), "Exception": finding.title, "Source": sheet.sources(finding.sources),
              "Notes": sheet.exception_notes(finding)} for number, finding in enumerate(report.exceptions, 1)]
    lines += [{"No.": "i", "Exception": f"For information: {finding.title}", "Source": sheet.sources(finding.sources),
               "Notes": sheet.exception_notes(finding)} for finding in sheet.for_information(result)]
    if not lines:
        st.caption("None this month.")
        return
    st.dataframe(lines, hide_index=True, width="stretch", row_height=72, height=72 * len(lines) + 38,
                 column_config={"No.": st.column_config.TextColumn(width="small"), "Exception": wide, "Source": wide,
                                "Notes": wide})
    st.caption("Notes are yours, from the exceptions screen: the report shows them as you wrote them. A suggested step "
               "stays in the workbook's Exceptions tab.")


def check(ok: bool, good: str, bad: str, page: str | None = None, label: str = "", key: str = "") -> None:
    """One line of a checklist: a tick, or what is still to do and a button to go and do it."""
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown(f":green[:material/check_circle:] {good}" if ok else f":orange[:material/error:] {bad}", width="stretch")
        if not ok and page:
            go_button(label, page, key=key, primary=False)


# --------------------------------------------------------------------------- Bank reconciliation


def bank_page() -> None:
    result = need_month("Bank reconciliation")
    if result is None:
        return
    heading(result, "Bank reconciliation")
    for name in result.unreconciled_accounts:
        st.error(f"**Ledger account {md(name)} was not reconciled this month.** The Exceptions page says why.",
                 icon=":material/error:")
    if not result.accounts:
        if not result.unreconciled_accounts:
            st.warning("No bank account was reconciled this month. The Exceptions page says why.", icon=":material/warning:")
        return
    labels = [(":green[:material/check_circle:] " if account.reconciled else ":red[:material/error:] ") + md(account.title)
              for account in result.accounts]
    for tab, account in zip(st.tabs(labels), result.accounts):
        with tab:
            confirmed = sum(1 for row in account.rows if row.status == "Confirmed in total")
            if account.reconciled:
                st.success(f"**Reconciled.** Statement {md(account.statement_file)}, {read_phrase(account.reader)}; "
                           f"ledger account {account.ledger_account} {md(account.ledger_account_name)}.",
                           icon=":material/check_circle:")
            else:
                st.error(f"**Not reconciled:** a difference of {fmt(account.difference, '?')} is unexplained. "
                         f"Statement {md(account.statement_file)}.", icon=":material/error:")
            a, b, c, d = st.columns(4)
            stat(a, "Bank lines", account.bank_line_count)
            stat(b, "Matched to the ledger", account.matched_count)
            stat(c, "On the bank only", len(account.open_bank), tone="warn" if account.open_bank else "")
            stat(d, "In the ledger only", len(account.open_ledger) + confirmed,
                 help="Includes entries that fall on a missing statement page and are confirmed in total only.")

            st.markdown("**Proof**")
            proof = [("Balance per ledger", account.ledger_closing)]
            proof += [(f"On the bank, not in the ledger: {line.description} ({tidy(f'{line.date:%b %d}')})", line.amount)
                      for line in account.open_bank]
            proof += [("Adjusted ledger balance", account.adjusted_ledger), ("Balance per bank statement", account.bank_closing)]
            proof += [(f"In the ledger, not on the bank: {line.entry} {line.payee} ({tidy(f'{line.date:%b %d}')})", line.amount)
                      for line in account.open_ledger]
            proof += [("Adjusted bank balance", account.adjusted_bank), ("Difference", account.difference)]
            st.dataframe([{"Line": label, "Amount": number(amount)} for label, amount in proof], hide_index=True,
                         width="stretch", height=35 * len(proof) + 38, placeholder="",
                         column_config={"Amount": money_column("Amount"), "Line": st.column_config.TextColumn(width="large")})

            every = st.toggle("Show every row", value=False, key=f"all-{account.bank_account}",
                              help="Off: only the rows that need a look, and matches that carry a note.")
            rows = account.rows if every else [row for row in account.rows if row.status != "Matched" or row.reason]
            st.markdown("**Every bank line and ledger entry**" if every else "**Rows needing a look, and matches with a note**")
            st.dataframe(
                [{"Side": row.side.capitalize(), "Date": row.date, "Description": row.description,
                  "Withdrawal": number(row.withdrawal) or None, "Deposit": number(row.deposit) or None,
                  "Ledger entry": ", ".join(row.ledger_entries), "Status": row.status, "Why": row.reason,
                  "Page": row.page} for row in rows],
                hide_index=True, width="stretch", placeholder="",
                column_config={"Withdrawal": money_column("Withdrawal"), "Deposit": money_column("Deposit"),
                               "Date": st.column_config.DateColumn(format="MMM D"),
                               "Why": st.column_config.TextColumn(width="large")},
            )


# --------------------------------------------------------------------------- Invoice log


def invoices_page() -> None:
    result = need_month("Invoice log")
    if result is None:
        return
    heading(result, "Invoice log")
    payables = result.payables
    records = list(payables.records) + list(payables.set_aside)
    if not records:
        st.info("No invoices were found this month.", icon=":material/info:")
        return
    a, b, c, d = st.columns(4)
    stat(a, "Invoices logged", len(payables.records))
    stat(b, "Set aside, not counted", len(payables.set_aside), tone="warn" if payables.set_aside else "")
    stat(c, "Unpaid at month-end", fmt(payables.documents_closing))
    stat(d, "Unexplained in payables", fmt(payables.unexplained), tone="bad" if payables.unexplained else "good",
         help="Opening unpaid invoices, plus invoices entered, less payments, should equal the closing list.")

    groups = {
        "All": records,
        "Still owed": [r for r in records if r.counts_this_month and r.outstanding],
        "Not counted": [r for r in records if not r.counts_this_month or r.set_aside],
        "Contract vendors": [r for r in records if r.is_contract],
    }
    with st.container(horizontal=True, vertical_alignment="bottom"):
        group = st.segmented_control("Show", list(groups), format_func=lambda name: f"{name} ({len(groups[name])})",
                                     default="All", key="invoice-group", required=True) or "All"
        query = st.text_input("Find", key="invoice-find", placeholder="Vendor or invoice number", type="search",
                              icon=":material/search:", width=320)
    query = (query or "").strip().lower()
    shown = [r for r in groups[group] if not query or query in f"{r.vendor} {r.number}".lower()]
    if not shown:
        st.info("No invoice matches.", icon=":material/search_off:")
        return

    version = st.session_state.get("invoice-version", 0)
    focus = st.session_state.get("invoice-focus")
    first = next((index for index, r in enumerate(shown) if r.key == focus), 0)
    table = st.dataframe(
        [{"Vendor": r.vendor, "Invoice no.": r.number, "Date": r.date, "Account": ", ".join(r.gl_accounts),
          "Before tax": number(r.subtotal), "HST": number(r.hst) or None, "Other tax": number(r.other_tax) or None,
          "Total": number(r.total), "Paid": number(r.paid) or None, "Still owed": number(r.outstanding) or None,
          "Counted": "No: " + r.set_aside if r.set_aside else "Yes",
          "Amounts from": "the invoice" if r.amounts_from == "document" else "the ledger (no invoice on file)",
          "Read by": how_read(r.reader) if r.doc_file else ""} for r in shown],
        hide_index=True, width="stretch", height=min(35 * len(shown) + 38, 330), on_select="rerun",
        selection_mode="single-row-required", placeholder="",
        key=f"invoice-table-{result.clinic_key}-{result.month}-{group}-{query}-{version}",
        selection_default={"selection": {"rows": [first]}},
        column_config={name: money_column(name) for name in ("Before tax", "HST", "Other tax", "Total", "Paid", "Still owed")}
        | {"Date": st.column_config.DateColumn(format="MMM D, YYYY"),
           "Read by": st.column_config.TextColumn(help=READ_BY_HELP)},
    )
    rows = table.selection.rows if table and table.selection else []
    record = shown[rows[0]] if rows and rows[0] < len(shown) else shown[first]
    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(horizontal=True, gap="small"):
            if record.set_aside or not record.counts_this_month:
                st.badge("Not counted this month", color="orange", icon=":material/block:")
            elif record.outstanding and record.paid:
                st.badge(f"Part paid; {fmt(record.outstanding)} still owed", color="orange")
            elif record.outstanding:
                st.badge(f"Unpaid: {fmt(record.outstanding)}", color="orange")
            else:
                st.badge("Paid", color="green", icon=":material/check:")
            if record.is_contract:
                st.badge("Contract vendor", color="blue", icon=":material/handshake:")
            if record.amounts_from != "document":
                st.badge("No invoice on file", color="red", icon=":material/description:")
        st.markdown(f"#### {md(record.vendor)} {md(record.number)}".strip())
        if record.set_aside:
            st.warning(f"Not counted this month: {md(record.set_aside)}", icon=":material/block:")
        if record.lines:
            st.dataframe([{"Description": line.description, "Quantity": number(line.quantity), "Unit price": number(line.unit_price),
                           "Amount": number(line.amount)} for line in record.lines], hide_index=True, width="stretch",
                         placeholder="",
                         column_config={"Unit price": money_column("Unit price"), "Amount": money_column("Amount")})
        facts = []
        if record.posting_entry:
            facts.append(f"Entered in the ledger as {record.posting_entry}"
                         + (f" on {tidy(f'{record.posting_date:%b %d}')}" if record.posting_date else "") + ".")
        for payment in record.payments:
            when = payment.bank_date or payment.ledger_date
            facts.append(f"Paid {fmt(payment.amount)} by {payment.payment_entry}"
                         + (f", on the bank {tidy(f'{when:%b %d}')}" if payment.bank_date else
                            f", ledger date {tidy(f'{when:%b %d}')}" if when else "") + ".")
        if record.is_contract and record.contract_amount is not None:
            facts.append(f"Contract price in force: {fmt(record.contract_amount)}"
                         + (f"; difference {fmt(record.contract_variance)}." if record.contract_variance else "; no difference."))
        for fact in facts + list(record.notes):
            st.markdown(f"- {md(fact)}")
    with right:
        show_source(result, record.sources(), key=record.key)
        if record.doc_file:
            exclusion_controls(result, record.doc_file, key=f"inv-{record.key}", focus=("invoice", record.key))
            correction_controls(result, record.doc_file, key=f"inc-{record.key}", focus=("invoice", record.key),
                                document=document_read(result, record.doc_file))


# --------------------------------------------------------------------------- Contracts and spend


def contracts_page() -> None:
    result = need_month("Contracts and spend")
    if result is None:
        return
    heading(result, "Contracts and spend")
    report = result.report
    st.caption("What the vendor spend report is built from: each contract vendor against its contract, everything else by "
               "category, and how the report's total ties to the ledger.")

    st.subheader("Contract vendors")
    st.dataframe(
        [{"Vendor": row.vendor, "Term in force": row.term_label, "Per contract": number(row.contract_amount),
          "Invoiced": number(row.invoiced), "Difference": number(row.variance),
          "Running difference": number(row.running_variance), "Months tracked": row.months_tracked,
          "Invoices": ", ".join(row.invoice_numbers), "Note": row.note, "Covers": row.covers} for row in report.contract_rows],
        hide_index=True, width="stretch", placeholder="",
        column_config={name: money_column(name) for name in ("Per contract", "Invoiced", "Difference")}
        | {"Running difference": money_column("Running difference", help="Invoiced less contract price, added up over every "
                                              "month tracked. A catch-up bill brings an earlier shortfall back to nil."),
           "Note": st.column_config.TextColumn(width="large")},
    )
    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("Other spend by category")
        st.dataframe(
            [{"Category": row.label, "Before HST": number(row.invoiced), "Invoices": row.count,
              "Largest vendor": row.largest_vendor} for row in report.category_rows],
            hide_index=True, width="stretch", height=35 * len(report.category_rows) + 38, placeholder="",
            column_config={"Before HST": money_column("Before HST")})
    with right:
        st.subheader("How the report ties to the ledger")
        st.dataframe([{"Line": line.label, "Amount": number(line.amount), "Note": line.note} for line in report.bridge],
                     hide_index=True, width="stretch", placeholder="", column_config={"Amount": money_column("Amount")})
    contracts = [c for c in result.contracts if c.file]
    if contracts:
        st.subheader("The contracts on file")
        picked, preview = st.columns([2, 3], gap="large")
        with picked:
            vendor = st.selectbox("Contract", [c.vendor for c in contracts], key="contract-choice")
            chosen = next(c for c in contracts if c.vendor == vendor)
            if chosen.covers:
                st.markdown(f"**Covers:** {md(chosen.covers)}")
            for term in chosen.terms:
                st.markdown(f"- {md(term.label)}: {fmt(term.amount)} a month from {day_text(term.effective)}")
            if chosen.reading_note:
                st.caption(md(chosen.reading_note))
            contract_controls(result, chosen, key=f"contract-{slug(chosen.vendor)}", focus=("contract", chosen.vendor))
        with preview:
            show_source(result, [SourceRef(kind="file", file=chosen.file)], key=f"contract-{chosen.vendor}")


# --------------------------------------------------------------------------- Set up


def keep_choice(name: str, box: str) -> None:
    """Keep what a box on the Set up page says, for the runs started from the Add files page."""
    st.session_state[name] = st.session_state[box]


def save_switch(name: str, box: str, what: str) -> None:
    """Save a reading switch on the Set up page as a setting of this computer: it holds for every run until changed."""
    on = bool(st.session_state[box])
    try:
        service.save_switch(name, on)
    except OSError:
        st.session_state[box] = not on              # the switch shows what still holds
        st.session_state["notice"] = cannot_save("The switch")
        return
    notify(f"{what} switched {'on' if on else 'off'}. This holds for every run on this computer until it is changed here.")


def save_currency() -> None:
    """Save the Default currency chosen on the Set up page as a setting of this computer."""
    code = st.session_state["currency-box"]
    try:
        service.save_currency(code)
    except OSError:
        st.session_state["currency-box"] = settings().currency      # the box shows what still holds
        st.session_state["notice"] = cannot_save("The default currency")
        return
    notify(f"The default currency is now {code} ({currency.name(code)}). It holds for every run on this computer until it "
           "is changed here; a month already processed changes when it is processed again.", long=True)


def setup_page() -> None:
    heading(None, "Set up")
    config = settings()
    st.caption(f"Month-end tool, version {__version__}")

    checks = service.environment(config)
    left, right = st.columns([3, 2], gap="large")
    with left:
        st.subheader("Is this computer ready?")
        # The AI checks are optional (the tool runs without them, and says which documents were read once).
        if all(item.ok or not item.needed or item.optional for item in checks):
            st.success("This computer is ready.", icon=":material/check_circle:")
        else:
            st.warning("Something below needs attention before a month's files can be processed.", icon=":material/warning:")
        for item in checks:
            if item.ok:
                mark, state = ":green[:material/check_circle:]", ""
            elif item.optional:
                mark, state = ":gray[:material/radio_button_unchecked:]", " :gray-badge[optional]"
            elif item.needed:
                mark, state = ":orange[:material/error:]", " :orange-badge[needs attention]"
            else:
                mark, state = ":gray[:material/remove_circle:]", " :gray-badge[not needed]"
            st.markdown(f"{mark} **{md(item.label)}**{state}  \n:gray[{md(item.value)}]")

    with right:
        st.subheader("AI key")
        if config.api_key_present:
            st.success("An AI key is saved on this computer.", icon=":material/key:")
        else:
            st.info("No AI key is saved on this computer yet.", icon=":material/key:")
        st.write("Scanned and photographed invoices, and contracts, are read twice: once on this computer and once by an "
                 "AI model, and the two readings are compared. (A scanned bank statement is read on this computer and "
                 "checked line by line against its own running balance; only if it does not add up is it read again "
                 "by AI.) The AI reading needs a key from Anthropic. Without one the tool still runs, and marks those "
                 "documents as read once.")
        with st.form("key"):
            key = st.text_input("Anthropic API key", type="password", placeholder="sk-ant-...",
                                help="Paste the key you were given. It replaces any key saved before.")
            if st.form_submit_button("Save the key on this computer", type="primary", icon=":material/save:"):
                try:
                    path = service.save_api_key(key)
                except ValueError as error:
                    st.error(str(error))
                except OSError:
                    st.error(cannot_save("The key"))
                else:
                    notify(f"Saved to {path}. It stays on this computer and is never written to a workbook or a report.",
                           long=True)
                    st.rerun()

        st.subheader("How files are read")
        # The two switches are settings of this computer, kept with the AI key: they hold for
        # every run until they are changed here.
        st.toggle("AI reader: read scanned invoices, photos and contracts with AI as well as on this computer "
                  "(recommended)", value=config.ai_enabled, key="ai-switch", on_change=save_switch,
                  args=(AI_SWITCH, "ai-switch", "The AI reader"),
                  help=("Off: no document is sent to the AI service, and no AI reading saved on an earlier run is used. "
                        "Scans and photos are then read once, on this computer, and say so."))
        if config.ai_enabled and not config.api_key_present:
            st.caption("No AI key is saved yet, so nothing is sent to the AI service until one is.")
        st.toggle("Text recognition (OCR): read scans and photos on this computer (recommended)",
                  value=config.ocr_enabled, key="ocr-switch", on_change=save_switch,
                  args=(OCR_SWITCH, "ocr-switch", "Text recognition on this computer"),
                  help=("Off: no scan or photo is read on this computer. Typed PDFs and spreadsheets are still read "
                        "exactly. Scans and photos are then read by the AI reader alone, if it is on."))
        if not config.ai_enabled and not config.ocr_enabled:
            st.warning("With both switched off, scans and photos are not read at all: each is listed for you to enter by "
                       "hand. Typed PDFs and spreadsheets are still read.", icon=":material/warning:")
        st.checkbox("Read every file again on the next run, ignoring saved readings",
                    value=st.session_state.get("refresh_next", False), key="refresh-box", on_change=keep_choice,
                    args=("refresh_next", "refresh-box"),
                    help="Only needed if a file was replaced by a different one with the same content.")

        st.subheader("Currency")
        codes = list(currency.NAMES) + ([config.currency] if config.currency not in currency.NAMES else [])
        st.selectbox("Default currency", codes, index=codes.index(config.currency), key="currency-box",
                     format_func=lambda code: f"{code} · {currency.name(code)}", on_change=save_currency,
                     help=("The currency the ledger is kept in. An invoice that names no currency, or shows only \"$\", "
                           "is read as this one. An invoice billed in any other currency is flagged and counted at what "
                           "the ledger paid for it."))

        help_page.assistant_settings(config.ai_enabled)

    st.subheader("Where things are kept")
    st.markdown(
        f"- **The tool's memory:** `{config.workspace}`. Every month's close, your decisions and explanations, each month's "
        "files as you gave them and what was produced, and saved readings of documents. It is the same whichever copy "
        "of the tool is started, so the tool's own folder can be moved, replaced by a newer version or deleted. Back "
        "this folder up; it is what lets next month pick up where this one ended.\n"
        f"- **The AI key, the reading switches and the default currency:** `{settings_file()}`, on this computer only.\n"
        f"- **What happened when the tool started, and while it ran:** `{launcher.logs_folder()}`. Send these to "
        "whoever supports the tool if it will not start or stops by itself.\n"
        "- **Your own files are never changed.** The tool works on its own copy, and the workbook it fills in is a copy.")


# --------------------------------------------------------------------------- closing the tool


def where_to_start_again() -> str:
    if sys.platform == "win32":
        return "the Month-end tool icon on your desktop"
    if sys.platform == "darwin":
        return "Month-end tool in Launchpad or your Applications folder"
    return "Start month-end tool"


# Built with DOM calls: Streamlit's sanitiser removes a script whose text holds an HTML tag.
CLOSED_PAGE = """<script>
(function () {
  function line(tag, text, style) {
    var element = document.createElement(tag);
    element.textContent = text;
    element.setAttribute("style", style);
    return element;
  }
  var page = document.createElement("div");
  page.setAttribute("style", "font-family: -apple-system, 'Segoe UI', Roboto, sans-serif; max-width: 34rem; "
    + "margin: 16vh auto; padding: 0 1.5rem; color: #1f2933; line-height: 1.5; font-size: 1.05rem;");
  page.appendChild(line("h1", "The month-end tool is closed", "font-size: 1.6rem; color: #1F4E79; margin: 0 0 0.6rem 0;"));
  page.appendChild(line("p", "Your work is saved. You can close this tab.", "margin: 0 0 0.6rem 0;"));
  page.appendChild(line("p", "To start the tool again, use WHERE.", "margin: 0;"));
  page.id = "monthend-closed";
  // Streamlit adds its "Connection error" box to the page once the tool has stopped: keep it hidden.
  var hide = document.createElement("style");
  hide.textContent = "body > :not(#monthend-closed) { display: none !important; } "
    + "body { background: #ffffff !important; overflow: auto !important; }";
  document.head.appendChild(hide);
  document.body.replaceChildren(page);
  document.title = "Month-end tool (closed)";
})();
</script>"""


def month_being_processed() -> bool:
    """A month is being processed in this tool (``service.start_run`` names its thread so)."""
    return any(thread.name.startswith("month-end-run:") and thread.is_alive() for thread in threading.enumerate())


def exit_tool() -> None:
    """End the tool: its web server and everything in it. In the tests, only say that it would have."""
    if os.environ.get("MONTHEND_KEEP_RUNNING"):
        launcher.state_folder().mkdir(parents=True, exist_ok=True)
        (launcher.state_folder() / "closed").write_text("closed", encoding="utf-8")
        return
    os._exit(0)


def close_tool_button() -> None:
    """Close the tool, unless a month is being processed. The page then says it is closed, and how to start it."""
    where = where_to_start_again()
    if not st.button("Close the tool", icon=":material/power_settings_new:", width="stretch",
                     help=f"Your work is saved as you go. To start the tool again, use {where}."):
        return
    if month_being_processed():
        st.warning("A month is being processed. Close the tool when it has finished.", icon=":material/hourglass:")
        return
    launcher.forget_running(os.getpid())
    st.html(CLOSED_PAGE.replace("WHERE", where.replace("\\", "\\\\").replace('"', "\\\"")),
            unsafe_allow_javascript=True)
    threading.Timer(1.5, exit_tool).start()
    st.stop()


# --------------------------------------------------------------------------- the app


PAGES: dict[str, st.Page] = {}


def pages() -> dict[str, st.Page]:
    """The screens. The first three are the month's steps, in order."""
    if not PAGES:
        PAGES.update({
            "run": st.Page(run_page, title="Add files", icon=":material/counter_1:", default=True),
            "exceptions": st.Page(exceptions_page, title="Exceptions", icon=":material/counter_2:", url_path="exceptions"),
            "review": st.Page(review_page, title="Review and send", icon=":material/counter_3:", url_path="review"),
            "bank": st.Page(bank_page, title="Bank reconciliation", icon=":material/account_balance:", url_path="bank"),
            "invoices": st.Page(invoices_page, title="Invoice log", icon=":material/receipt_long:", url_path="invoices"),
            "contracts": st.Page(contracts_page, title="Contracts and spend", icon=":material/handshake:",
                                 url_path="contracts"),
            "setup": st.Page(setup_page, title="Set up", icon=":material/settings:", url_path="setup"),
            # Not in the menu's list: opened from Help, at the foot of the menu.
            "help": st.Page(help_page.help_page, title="Help", icon=":material/help:", url_path="help",
                            visibility="hidden"),
        })
    return PAGES


def main() -> None:
    st.set_page_config(page_title="Month-end close", page_icon=":material/fact_check:", layout="wide")
    st.html(STYLE)
    links = pages()
    page = st.navigation({
        "Close the month, step by step": [links["run"], links["exceptions"], links["review"]],
        "Look closer": [links["bank"], links["invoices"], links["contracts"]],
        "Settings": [links["setup"], links["help"]],
    })

    # What survives a browser refresh: the month being looked at and the run being followed.
    params = st.query_params
    if "run" not in st.session_state and params.get("run") \
            and params["run"] not in st.session_state.get("finished_runs", set()):
        st.session_state["run"] = params["run"]
    months = service.list_months(settings())
    choices = [(m.clinic_key, m.month) for m in months]
    if "month_wanted" in st.session_state:
        st.session_state["month_choice"] = st.session_state.pop("month_wanted")
    if "month_choice" not in st.session_state and (params.get("clinic"), params.get("month")) in choices:
        st.session_state["month_choice"] = (params["clinic"], params["month"])
    if st.session_state.get("month_choice") not in choices:
        st.session_state.pop("month_choice", None)

    with st.sidebar:
        if choices:
            stale = {(m.clinic_key, m.month) for m in months if m.stale}
            st.selectbox("Month you are working on", choices, key="month_choice",
                         format_func=lambda c: f"{clinic_name(c[0])}, {_month_name(c[1])}"
                                               + (" (needs updating)" if c in stale else ""),
                         help="Every page shows this month. A new run opens its own month.")
            if st.session_state.get("month_choice") in stale:
                st.caption(":orange[:material/warning:] An earlier month has changed since this one was processed. "
                           "Update it from its Exceptions page.")
        st.text_input("Your name", value=service.current_user(), key="user",
                      help="Recorded with every decision and explanation you save.")
        st.space("small")
        close_tool_button()
        help_page.help_corner(links["help"])
    chosen = st.session_state.get("month_choice")
    wanted = {"clinic": chosen[0], "month": chosen[1]} if chosen else {}
    if st.session_state.get("run"):
        wanted["run"] = st.session_state["run"]
    for name in ("clinic", "month", "run"):
        if name in wanted and params.get(name) != wanted[name]:
            params[name] = wanted[name]
        elif name not in wanted and name in params:
            del params[name]
    page.run()


if __name__ == "__main__":
    main()
