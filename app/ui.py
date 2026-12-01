"""The web app: screens for running a month and working through its results.

Screens only. Everything that reads a file, matches a line or records a decision happens in
``monthend.service``, the same functions the command line uses. A hosted version would put
those functions behind a web address and keep these screens (or replace them) unchanged.

A month is closed in four steps, and the first four screens are those steps, in order: run
the month, read the summary, work through the exceptions, download and send. Each of them
shows where the month is in those steps and what to do next. The other screens are for
looking closer at a figure.

Run it with ``Start.command`` (Mac) or ``Start.cmd`` (Windows), or:

    uv run streamlit run app/ui.py
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import html
import io
import itertools
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `monthend` is found however this is started

from monthend import __version__, service  # noqa: E402
from monthend.dates import month_label  # noqa: E402
from monthend.intake import KIND_LABELS, is_system_file  # noqa: E402
from monthend.models import SourceRef  # noqa: E402
from monthend.money import fmt  # noqa: E402
from monthend.outputs import previews  # noqa: E402
from monthend.readers.ocr import IMAGE_SUFFIXES  # noqa: E402
from monthend.results import MonthResult  # noqa: E402
from monthend.settings import PROJECT_ROOT, get_settings  # noqa: E402

WAITING = {"New", "Changed", "Review due"}          # not yet looked at by the controller
LEDGER_TYPES = {".xlsx", ".xlsm", ".csv"}           # what a ledger export can be
MOST_FILES = 5000                                    # more than this in one choice is not a month's files

# The month's four steps, in order: (screen, what the step is).
STEPS = [("run", "Run the month"), ("summary", "Read the summary"), ("exceptions", "Work through the exceptions"),
         ("report", "Download and send")]

# What a status says about an exception, in the controller's words. docs/HANDOVER.md has the full table.
STATUS_MEANING = {
    "New": "Not looked at yet.",
    "Changed": "The figures behind it have changed since your last decision, so it needs a fresh look.",
    "Review due": "Accepted a while ago. Confirm that it still stands.",
    "Open": "Seen, and still to fix. It comes back every month, with your note, until it is cleared.",
    "Disputed": "Being argued with the vendor. It comes back every month, like Open.",
    "Accepted": "Known and agreed. It stays on the list, lower down, with your note.",
    "Resolved": "Dealt with outside the tool. It is not carried forward.",
}
CHOICE_CAPTIONS = {
    "Open": "Seen, still to fix",
    "Accepted": "Known and agreed",
    "Disputed": "Arguing it with the vendor",
    "Resolved": "Dealt with outside the tool",
}
KINDS_PLURAL = {"invoice": "invoices or bills", "info": "read-mes or notes", "other": "not used"}
STATUS_COLOUR = {"New": "orange", "Changed": "orange", "Review due": "orange", "Open": "blue", "Disputed": "violet",
                 "Accepted": "green", "Resolved": "gray"}

# How a month's run reports its progress (monthend.engine), in the order the stages come.
RUN_STAGES = ["Looking at files", "Reconciling the bank accounts", "Reading invoices and contracts",
              "Tying invoices to the ledger and to payments", "Checking contracts and building the report"]
STAGE_PART_OF = {"Second reading by AI": "Reading invoices and contracts"}

# The tool's own folders, never offered as a month's files.
TOOL_FOLDERS = {"app", "monthend", "tests", "docs", "workspace", "deliverables", "scratch", "readings", "runs"}

STYLE = """
<style>
.block-container, [data-testid="stMainBlockContainer"] {padding: 1.4rem 2rem 3rem 2rem; max-width: 100%;}
h1 {font-size: 1.9rem !important;}
/* A figure in a box */
[data-testid="stMarkdownContainer"] p.figure {font-size: 1.6rem; font-weight: 600; line-height: 1.2; margin: 0;}
[data-testid="stMarkdownContainer"] p.figure.good {color: #1b7f3b;}
[data-testid="stMarkdownContainer"] p.figure.warn {color: #b25e09;}
[data-testid="stMarkdownContainer"] p.figure.bad {color: #c02a2a;}
/* The month's four steps */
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
        return month_label(dt.date.fromisoformat(key + "-01"))
    except ValueError:
        return key


def _short_month(key: str) -> str:
    try:
        return f"{dt.date.fromisoformat(key + '-01'):%b %Y}"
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
            "text": "typed text", "spreadsheet": "spreadsheet", "scan": "scanned pages", "ai": "AI"}.get(part, part)
        if word and word not in words:
            words.append(word)
    return " and ".join(words)


def how_read(read_by: str) -> str:
    """For a table: "Typed text", "Text recognition and AI", "Not read"."""
    text = _reading(read_by) or "not read"
    return text[:1].upper() + text[1:]


READ_BY_HELP = ("Typed text and spreadsheets are read exactly. Text recognition (OCR) reads a scan or photo on this "
                "computer. AI is a second reading by the AI model, compared with the first.")


def waiting_in(result: MonthResult | None) -> list:
    return [f for f in result.report.exceptions if f.status in WAITING] if result else []


def stat(column, label: str, value, help: str | None = None, tone: str = "") -> None:
    """A figure with its label, in a box. Wraps rather than cutting off on a narrow screen.

    ``tone`` colours the figure: "good", "warn" or "bad".
    """
    with column.container(border=True):
        st.caption(label, help=help)
        st.markdown(f'<p class="figure {tone}">{html.escape(str(value))}</p>', unsafe_allow_html=True)


def money_column(label: str, help: str | None = None):
    return st.column_config.NumberColumn(label, format="accounting", help=help)


@st.cache_resource(max_entries=12, show_spinner=False)
def _load(workspace: str, clinic_key: str, month: str, stamp: int) -> MonthResult | None:
    return service.load_result(get_settings(workspace=workspace), clinic_key, month)


def load(clinic_key: str, month: str) -> MonthResult | None:
    path = settings().workspace / "clinics" / clinic_key / "months" / month / "result.json"
    stamp = path.stat().st_mtime_ns if path.exists() else 0
    return _load(str(settings().workspace), clinic_key, month, stamp)


def current() -> MonthResult | None:
    choice = st.session_state.get("month_choice")
    return load(*choice) if choice else None


def need_month(title: str, step: str | None = None) -> MonthResult | None:
    """The month chosen in the sidebar; or, when nothing has been run yet, a pointer to step 1."""
    result = current()
    if result is None:
        heading(None, title, step)
        st.info("No month has been run on this computer yet. Start with step 1: give the tool a month's files.",
                icon=":material/info:")
        go_button("Go to step 1: Run a month", "run", key="go-run")
    return result


def go_button(label: str, page: str, key: str, primary: bool = True) -> None:
    """A button that opens another screen."""
    if st.button(label, type="primary" if primary else "secondary", icon=":material/arrow_forward:",
                 icon_position="right", key=key):
        st.switch_page(pages()[page])


def open_exception(identity: str) -> None:
    """Open one exception on the Exceptions screen, whichever list it is in."""
    st.session_state["exceptions-focus"] = identity
    st.session_state["exceptions-version"] = st.session_state.get("exceptions-version", 0) + 1
    st.session_state["exceptions-view"] = "All exceptions"
    st.switch_page(pages()["exceptions"])


@st.cache_data(max_entries=64, show_spinner=False)
def _page_png(path: str, stamp: int, page: int) -> bytes | None:
    image = previews.page_image(Path(path), page)
    return previews.png_bytes(image) if image is not None else None


def show_source(result: MonthResult, refs, key: str) -> None:
    """The source document for a row, beside it."""
    files: list[tuple[str, int | None]] = []
    for ref in refs:
        if ref.file and ref.file not in [name for name, _ in files]:
            files.append((ref.file, ref.page))
    if not files:
        st.caption("There is no document to show for this row.")
        return
    name, page = files[0]
    if len(files) > 1:
        name = st.radio("Document", [name for name, _ in files], horizontal=True, key=f"doc-{key}")
        page = dict(files)[name]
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


def update_month(result: MonthResult, done: str) -> None:
    """Run the month again from the same files so the change shows in its figures and outputs."""
    try:
        with st.spinner("Updating the month..."):
            service.rerun(settings(), result)
        st.session_state["saved"] = done
    except FileNotFoundError as error:
        st.session_state["notice"] = f"{done} It will show the next time the month is run. {error}"
    st.rerun()


def exclusion_controls(result: MonthResult, file: str, key: str) -> None:
    """Leave a document out of the month (the one action that changes a figure), or put it back."""
    excluded = service.excluded_files(settings(), result)
    if file in excluded:
        st.warning(f"This document is left out of the month. Reason: {md(excluded[file])}", icon=":material/block:")
        if st.button("Put it back", key=f"include-{key}", icon=":material/undo:"):
            service.include_document(settings(), result, file, user=user())
            update_month(result, "The document is back in the month.")
        return
    with st.expander("Leave this document out of the month", icon=":material/block:"):
        st.caption("For a document that should not count: a true duplicate, or one sent by mistake. This is the one "
                   "thing in the tool that changes a figure, so it needs a reason, and the reason prints on the report. "
                   "You can put the document back at any time.")
        with st.form(f"exclude-{key}"):
            reason = st.text_input("Reason", placeholder="e.g. The vendor sent this invoice twice.")
            if st.form_submit_button("Leave it out and update the month"):
                try:
                    service.exclude_document(settings(), result, file, reason, user=user())
                except ValueError as error:
                    st.error(str(error))
                else:
                    update_month(result, "The document has been left out.")


def downloads(result: MonthResult, key: str, primary: bool = False) -> None:
    """The month's one-page report and completed workbook, as last produced."""
    names = service.output_names(result)
    report = service.month_output(settings(), result, "report")
    workbook = service.month_output(settings(), result, "workbook")
    if not workbook and not report:
        st.caption("Run the month again to produce its workbook and report.")
        return
    left, right = st.columns(2)
    if report:
        left.download_button("Report (PDF)", report, file_name=names["report"], mime="application/pdf",
                             help="The one-page vendor spend report.", icon=":material/picture_as_pdf:",
                             type="primary" if primary else "secondary", on_click="ignore", key=f"pdf-{key}",
                             width="stretch")
    if workbook:
        right.download_button("Workbook (Excel)", workbook, file_name=names["workbook"],
                              mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              help="Your tracking workbook, filled in for the month.", icon=":material/table_view:",
                              on_click="ignore", key=f"wb-{key}", width="stretch")


def stepper(current_step: str, result: MonthResult | None) -> None:
    """The month's four steps in a row, the current one marked. Each is a link to its screen."""
    links = pages()
    waiting = len(waiting_in(result))
    with st.container(horizontal=True, gap="small", vertical_alignment="center", key="stepper"):
        for index, (name, label) in enumerate(STEPS, 1):
            if index > 1:
                st.markdown(":gray[:material/chevron_right:]", width="content")
            done = result is not None and (name == "run" or (name == "exceptions" and not waiting))
            state = "current" if name == current_step else ("done" if done else "todo")
            if name == "exceptions" and waiting:
                label = f"{label} ({waiting} to go)"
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
    saved = st.session_state.pop("saved", None)
    if saved:
        st.success(saved, icon=":material/check_circle:")
    toast = st.session_state.pop("toast", None)
    if toast:
        st.toast(toast, icon=":material/check_circle:")


def next_bar(text: str, label: str, page: str, key: str) -> None:
    """What to do next, with a button that goes there."""
    with st.container(border=True, horizontal=True, vertical_alignment="center"):
        st.markdown(text, width="stretch")
        go_button(label, page, key=key)


def stale_warning(result: MonthResult, key: str) -> None:
    if service.is_stale(settings(), result):
        with st.container(border=True, horizontal=True, vertical_alignment="center"):
            st.markdown(":orange[:material/warning:] **An earlier month has been run again since this one**, so what it "
                        "carried forward may have changed. Run this month again to bring it up to date.", width="stretch")
            if st.button("Run this month again", key=f"stale-{key}", icon=":material/refresh:"):
                update_month(result, "The month has been brought up to date.")


# --------------------------------------------------------------------------- Step 1: Run a month


def run_page() -> None:
    if st.session_state.pop("just_ran", None):
        st.switch_page(pages()["summary"])
    heading(current(), "Run a month", step="run", show_month=False)
    run_id = st.session_state.get("run")
    if run_id:
        follow_run(run_id)
        return

    config = settings()
    months = service.list_months(config)
    st.markdown("Give the tool this month's files, as they arrived. It reconciles the bank accounts to the ledger, logs "
                "every invoice, checks the contract vendors against their contracts, and fills in the workbook and "
                "the one-page report.")
    if not months:
        getting_started(config)

    left, right = st.columns([3, 2], gap="large")
    with right:
        with st.container(border=True):
            st.markdown("**What to put in**")
            st.markdown(
                "- **The ledger export** (.xlsx or .csv). The one file the tool cannot do without.\n"
                "- **The bank statements** for the month. Typed or scanned are both fine.\n"
                "- **The invoices and bills**: PDFs, scans and phone photos.\n"
                "- **Contracts and your tracking workbook**, only when they have changed. The tool remembers them "
                "from last time.\n"
                "- Anything else that came in, such as a cover email. It is shown for reference and changes no figure.")
            st.caption("File names and folders do not matter: the tool looks inside each file to see what it is. "
                       "Subfolders and zips are fine.")
        if months:
            already_run(months)

    with left:
        st.subheader("Choose the month's files")
        source, uploads, problem = choose_files()
        names = chosen_files(source, uploads)
        if problem:
            st.error(problem, icon=":material/error:")
        elif names:
            summary, has_ledger = file_mix(names)
            if len(names) >= MOST_FILES:
                st.warning(f"This folder holds more than {MOST_FILES:,} files, far more than a month's. Check that it is "
                           "the month's folder and not, say, the whole Desktop.", icon=":material/warning:")
            elif has_ledger:
                st.success(f"{summary}.", icon=":material/check_circle:")
            else:
                st.warning(f"{summary}. None of them is a spreadsheet, so the ledger export (an .xlsx or .csv file) "
                           "seems to be missing. The month cannot be run without it.", icon=":material/warning:")
            with st.expander(f"See the {plural(len(names), 'file')}"):
                st.text("\n".join(sorted(names)[:300]) + (f"\n... and {len(names) - 300} more" if len(names) > 300 else ""))

        with st.expander("Options", icon=":material/tune:"):
            use_ai = st.checkbox("Read scanned invoices, photos and contracts with AI as well as on this computer "
                                 "(recommended)", value=config.api_key_present, disabled=not config.api_key_present,
                                 help=None if config.api_key_present else "Add an AI key on the Set up screen first.")
            refresh = st.checkbox("Read every file again, ignoring saved readings", value=False,
                                  help="Only needed if a file was replaced by a different one with the same content.")
        if not config.api_key_present:
            st.caption(":material/info: No AI key is set, so scanned invoices, photos and contracts get one reading, on "
                       "this computer, and the results say which ones. The key can be added on the **Set up** screen.")

        ready = (source is not None or bool(uploads)) and not problem
        if st.button("Run the month", type="primary", icon=":material/play_arrow:", disabled=not ready, key="run-month"):
            start(config, source, uploads, use_ai=use_ai, refresh=refresh)
        st.caption("A first run of a month reads every document and can take a minute or two. Running the same month "
                   "again takes seconds." if ready else "Choose the month's files above, then run the month.")


def getting_started(config) -> None:
    """The first time on a computer: what to do once, before the first month."""
    with st.container(border=True):
        st.markdown("#### Getting started on this computer")
        key_line = (":green[:material/check_circle:] **The AI key is saved.** Scans and photos get a second reading."
                    if config.api_key_present else
                    "**Add the AI key** on the **Set up** screen. It is optional: without it, scans and photos are read "
                    "once, on this computer, and marked as such.")
        st.markdown(
            f"1. {key_line}\n"
            "2. **Run the earliest month first.** On a new computer the tool remembers nothing, and each month carries "
            "forward from the one before it: unpaid invoices, bank items not yet booked, your decisions. If you are "
            "picking up from an earlier close, run that month first.\n"
            "3. **Then run each month in order**, as its files arrive.")
        folders = starter_folders()
        if folders:
            st.markdown("These month folders are beside the tool:")
            for folder in folders:
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.markdown(f":material/folder: **{md(folder.name)}**", width="content")
                    if st.button(f"Run {md(folder.name)}", key=f"starter-{folder.name}", icon=":material/play_arrow:"):
                        start(config, folder, [], use_ai=config.api_key_present, refresh=False)


def already_run(months) -> None:
    """The months this computer has run, newest first, each a click away."""
    st.markdown("**Months already run on this computer**")
    for item in months[:8]:
        with st.container(horizontal=True, vertical_alignment="center"):
            label = f"{clinic_name(item.clinic_key)}, {_month_name(item.month)}"
            st.markdown(label + (" :orange-badge[needs running again]" if item.stale else ""), width="stretch")
            if st.button("Open", key=f"open-{item.clinic_key}-{item.month}", type="tertiary",
                         icon=":material/arrow_forward:", icon_position="right"):
                st.session_state["month_wanted"] = (item.clinic_key, item.month)
                st.switch_page(pages()["summary"])
    if len(months) > 8:
        st.caption(f"And {len(months) - 8} more: choose any month in the sidebar.")


def choose_files() -> tuple[Path | None, list, str]:
    """Where the month's files are: (a folder or zip on this computer, uploaded files, what is wrong with the choice)."""
    how = st.segmented_control("Where are the files?", ["Upload a folder", "Upload files or a zip", "A folder on this computer"],
                               default="Upload a folder", key="how", required=True)
    if how == "A folder on this computer":
        typed = st.text_input("Folder or zip file", key="folder-path", placeholder="e.g. C:\\Close\\October_2026_Lakeshore",
                              help="The full location of the month's folder, or of a zip of it.")
        st.caption("To copy a folder's location: on a Mac, select it in Finder and press Option-Command-C. On Windows, "
                   "hold Shift, right-click the folder and choose Copy as path.")
        nearby = starter_folders()
        if nearby:
            with st.container(horizontal=True, vertical_alignment="center"):
                st.caption("Or use a folder beside the tool:", width="content")
                for folder in nearby:
                    st.button(md(folder.name), key=f"pick-{folder.name}", icon=":material/folder:", type="tertiary",
                              on_click=st.session_state.__setitem__, args=("folder-path", str(folder)))
        typed = (typed or "").strip().strip('"').strip("'")
        if not typed:
            return None, [], ""
        source = Path(typed).expanduser()
        if not source.exists():
            return None, [], f"Nothing was found at {source}. Check the location and try again."
        if source.is_file() and source.suffix.lower() != ".zip":
            return None, [], f"{source.name} is a single file. Give the folder that holds the month's files, or a zip of it."
        return source, [], ""
    if how == "Upload files or a zip":
        uploads = st.file_uploader("The month's files, or one zip of them", accept_multiple_files=True, key="upload-files",
                                   help="Select all the files at once, or drop a zip of the month's folder.")
    else:
        uploads = st.file_uploader("The month's folder", accept_multiple_files="directory", key="upload-folder",
                                   help="Choose the folder that holds the month's files. Your browser may ask you to "
                                        "confirm the upload.")
    return None, list(uploads or []), ""


def starter_folders() -> list[Path]:
    """Folders beside the tool that hold a month's files (a spreadsheet at the top), other than the tool's own."""
    found: list[Path] = []
    try:
        for folder in sorted(PROJECT_ROOT.iterdir()):
            if not folder.is_dir() or folder.name.startswith((".", "_")) or folder.name.lower() in TOOL_FOLDERS:
                continue
            if any(path.is_file() and path.suffix.lower() in LEDGER_TYPES for path in folder.iterdir()):
                found.append(folder)
    except OSError:
        return []
    return found[:4]


def chosen_files(source: Path | None, uploads) -> list[str]:
    """The names of the files chosen, looking inside a zip. Only to tell the controller what she chose."""
    names: list[str] = []
    try:
        if source is not None and source.is_dir():
            names = [path.relative_to(source).as_posix()
                     for path in itertools.islice((p for p in source.rglob("*") if p.is_file()), MOST_FILES)]
        elif source is not None:
            with zipfile.ZipFile(source) as bundle:
                names = [name for name in bundle.namelist() if not name.endswith("/")]
        for item in uploads:
            if item.name.lower().endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(item.getvalue())) as bundle:
                    names += [name for name in bundle.namelist() if not name.endswith("/")]
            else:
                names.append(item.name)
    except (OSError, zipfile.BadZipFile, ValueError):
        pass
    return [name for name in names if not is_system_file(PurePosixPath(name.replace("\\", "/")))]


def file_mix(names: list[str]) -> tuple[str, bool]:
    """What was chosen, in a line ("33 files: 2 spreadsheets, 27 PDFs, 4 photos"), and whether a ledger export can be among them."""
    kinds = Counter()
    for name in names:
        suffix = Path(name).suffix.lower()
        if suffix in LEDGER_TYPES:
            kinds["spreadsheet"] += 1
        elif suffix == ".pdf":
            kinds["PDF"] += 1
        elif suffix in IMAGE_SUFFIXES:
            kinds["photo"] += 1
        elif suffix == ".zip":
            kinds["zip file"] += 1
        else:
            kinds["other file"] += 1
    parts = [plural(kinds[kind], kind) for kind in ("spreadsheet", "PDF", "photo", "zip file", "other file") if kinds[kind]]
    return f"{plural(len(names), 'file')}: {', '.join(parts)}", bool(kinds["spreadsheet"] or kinds["zip file"])


def start(config, source: Path | None, uploads, use_ai: bool, refresh: bool) -> None:
    """Start a run in the background and follow it on this screen."""
    chosen = dataclasses.replace(config, use_ai=use_ai and config.api_key_present)
    if source is None:
        run_id, source = service.stash_uploads(config, [(item.name, item.getvalue()) for item in uploads])
        service.start_run(chosen, source, run_id=run_id, refresh=refresh)
    else:
        run_id = service.start_run(chosen, source, refresh=refresh)
    st.session_state["run"] = run_id
    st.rerun()


def forget_run(run_id: str) -> None:
    """Stop following a run, so the Run a month page is free for the next one (also after a browser refresh)."""
    st.session_state.pop("run", None)
    st.session_state.setdefault("finished_runs", set()).add(run_id)
    if "run" in st.query_params:
        del st.query_params["run"]


@st.fragment(run_every=1.0)
def follow_run(run_id: str) -> None:
    """Follow a run from its folder. A refresh or a second tab just reads the same folder again."""
    status = service.get_status(settings(), run_id)
    if status is None:
        st.warning("That run is not on this computer.", icon=":material/warning:")
        if st.button("Start another", type="primary"):
            forget_run(run_id)
            st.rerun()
        return
    if status.state == "running":
        started = dt.datetime.strptime(status.started, "%Y-%m-%d %H:%M:%S") if status.started else dt.datetime.now()
        elapsed = int((dt.datetime.now() - started).total_seconds())
        stage = STAGE_PART_OF.get(status.stage, status.stage)
        at = RUN_STAGES.index(stage) if stage in RUN_STAGES else (0 if status.stage == "Starting" else None)
        with st.container(border=True):
            st.markdown(f"**Running the month** :gray[({plural(elapsed, 'second')} so far)]")
            if at is None:                  # a stage this screen does not know: say what it is doing
                st.markdown(f":blue[:material/autorenew:] {status.stage}")
            for index, label in enumerate(RUN_STAGES if at is not None else []):
                if index < at:
                    st.markdown(f":green[:material/check_circle:] {label}")
                elif index == at:
                    also = f": {status.stage[:1].lower() + status.stage[1:]}" if status.stage not in (label, "Starting") else ""
                    st.markdown(f":blue[:material/autorenew:] **{label}**{also}")
                else:
                    st.markdown(f":gray[:material/radio_button_unchecked: {label}]")
            if status.total > 1:
                fraction = min(max(status.done / status.total, 0.0), 1.0)
                st.progress(fraction, text=f"{status.stage}: {status.done} of {status.total}")
        st.caption("A first run of a month reads every document, which takes up to a minute or two; after that it "
                   "takes seconds. This page can be refreshed or closed without stopping the run.")
        return
    if status.state == "failed":
        st.error(f"**The run stopped.** {md(status.error)}", icon=":material/error:")
        st.markdown("Nothing was changed: earlier months and your decisions are as they were. The usual cause is that "
                    "the ledger export was not among the files. Add it and run the month again.")
        if st.button("Start again", type="primary", icon=":material/restart_alt:"):
            forget_run(run_id)
            st.rerun()
        return
    # The month picker in the sidebar is already drawn in this pass, so the new month is handed
    # to the next pass, which sets the picker before drawing it.
    st.session_state["month_wanted"] = (status.clinic_key, status.month)
    st.session_state["just_ran"] = run_id
    forget_run(run_id)
    st.rerun()


# --------------------------------------------------------------------------- Step 2: Summary


def summary_page() -> None:
    result = need_month("Summary", "summary")
    if result is None:
        return
    heading(result, "Summary", step="summary")
    stale_warning(result, "summary")

    exceptions = result.report.exceptions
    waiting = waiting_in(result)
    if waiting:
        next_bar(f"**Next:** work through the {plural(len(waiting), 'exception')} not looked at yet. For each, set a "
                 "status and write a note.", "Work through the exceptions", "exceptions", key="next-summary")
    else:
        next_bar("**Every exception has been looked at.** Next: download the workbook and the report.",
                 "Download and send", "report", key="next-summary")

    reconciled = sum(1 for account in result.accounts if account.reconciled)
    accounts = len(result.accounts)
    above = sum((f.amount for f in exceptions if f.rule == "above_contract" and f.amount), start=0)
    a, b, c, d = st.columns(4)
    stat(a, "Bank accounts reconciled", f"{reconciled} of {accounts}",
         tone="good" if accounts and reconciled == accounts else "bad")
    stat(b, "Exceptions not yet looked at", f"{len(waiting)} of {len(exceptions)}", tone="warn" if waiting else "good")
    stat(c, "Invoices logged", len(result.payables.records))
    stat(d, "Billed above contract", fmt(above) if above else "0.00", tone="warn" if above else "",
         help="This month's invoices from contract vendors, over the contract price in force, with no signed amendment.")

    left, right = st.columns([3, 2], gap="large")
    with left:
        st.subheader("What needs you first")
        if not waiting:
            st.success("Every exception has been looked at.", icon=":material/task_alt:")
        for finding in waiting[:6]:
            with st.container(border=True):
                with st.container(horizontal=True, vertical_alignment="center", wrap=False):
                    badges = f":gray-badge[No. {exceptions.index(finding) + 1}]"
                    if finding.status != "New":
                        badges += f" :{STATUS_COLOUR.get(finding.status, 'gray')}-badge[{finding.status}]"
                    st.markdown(f"{badges} **{md(finding.title)}**", width="stretch")
                    if st.button("Open", key=f"open-{finding.identity}", type="tertiary", icon=":material/arrow_forward:",
                                 icon_position="right", help="Open it on the Exceptions screen, with its source document."):
                        open_exception(finding.identity)
                if finding.suggestion:
                    st.caption(f"What to do: {md(finding.suggestion)}")
        if len(waiting) > 6:
            st.caption(f"And {len(waiting) - 6} more on the Exceptions screen.")
    with right:
        st.subheader("Download")
        downloads(result, "summary")
        st.subheader("About this run")
        built_on = f"Built on {_month_name(result.previous_month)}." if result.previous_month else \
            "The first month run for this clinic: nothing is carried forward."
        once = sum(1 for doc in result.documents if doc.reader.startswith("ocr") and "ai" not in doc.reader.split("+"))
        ai = "No AI reading was needed."
        if result.ai_calls or result.ai_from_saved:
            cost = f", about ${result.ai_cost:.2f}" if result.ai_cost else ""
            ai = f"AI readings: {result.ai_calls} new{cost}; {result.ai_from_saved} reused from saved readings."
        elif once:
            ai = f"No AI reading: {plural(once, 'scan or photo', 'scans and photos')} read once, on this computer."
        st.markdown(f"Run {result.run_at:%b %d, %Y at %H:%M}, in {result.seconds} seconds. {built_on}  \n{ai}")
        for note in result.ai_notes:
            st.caption(md(note))
        if result.resolved:
            st.subheader(f"Cleared since {_month_name(result.previous_month)}")
            st.caption("Last month's exceptions that this month's files no longer show.")
            for memo in result.resolved:
                st.markdown(f":green[:material/check:] {md(memo.title)}")

    for name, text in result.cover_notes:
        with st.expander(f"Cover note that came with the files: {name}", icon=":material/mail:"):
            st.caption("Shown for reference only. Nothing in it changes a figure: record what it tells you as a note "
                       "on the exception it explains.")
            st.text(text)
    kinds = Counter(row.kind for row in result.inventory)
    mix = ", ".join(plural(kinds[kind], KIND_LABELS.get(kind, kind).lower(), KINDS_PLURAL.get(kind))
                    for kind in KIND_LABELS if kinds[kind])
    with st.expander(f"Files read ({len(result.inventory)}): {mix}", icon=":material/folder_open:"):
        st.dataframe([{"File": row.name, "Recognised as": KIND_LABELS.get(row.kind, row.kind), "Read by": how_read(row.read_by),
                       "Note": row.note} for row in result.inventory], hide_index=True, width="stretch",
                     column_config={"Read by": st.column_config.TextColumn(help=READ_BY_HELP),
                                    "Note": st.column_config.TextColumn(width="large")})
        if result.skipped_files:
            st.caption("Skipped system files: " + md(", ".join(result.skipped_files)))


# --------------------------------------------------------------------------- Step 3: Exceptions


def exceptions_page() -> None:
    result = need_month("Exceptions", "exceptions")
    if result is None:
        return
    heading(result, "Exceptions", step="exceptions")
    exceptions = list(result.report.exceptions)
    notes = list(result.report.notes)
    listed = exceptions + notes                     # numbered as in the workbook and on the report
    waiting = [f for f in exceptions if f.status in WAITING]
    if exceptions:
        looked = len(exceptions) - len(waiting)
        st.progress(looked / len(exceptions), text=f"{looked} of {plural(len(exceptions), 'exception')} looked at")
    if not waiting:
        next_bar(("**Every exception has been looked at.**" if exceptions else "**There are no exceptions this month.**")
                 + " Next: download the workbook and the report.", "Download and send", "report", key="next-exceptions")
    st.caption("Click a row to see it in full, with its source document beside it. For each exception, choose a status, "
               "write a note in your own words, and save.")

    views = {"To look at": waiting, "All exceptions": exceptions, "For information": notes}
    st.session_state.setdefault("exceptions-view", "To look at" if waiting else "All exceptions")
    view = st.segmented_control("Show", list(views), format_func=lambda name: f"{name} ({len(views[name])})",
                                key="exceptions-view", required=True) or "All exceptions"
    shown = views[view]
    if not shown:
        st.success("Nothing left to look at." if view == "To look at" else "Nothing here.", icon=":material/task_alt:")
        return

    # After a save the list is re-sorted (looked-at items move down, or off the "To look at" list),
    # so the row just saved is found again by what it is, or the list starts at the top.
    version = st.session_state.get("exceptions-version", 0)
    focus = st.session_state.get("exceptions-focus")
    first = next((index for index, f in enumerate(shown) if f.identity == focus), 0)
    table = st.dataframe(
        [{"No.": listed.index(f) + 1, "Status": f.status, "Exception": f.title, "Amount": number(f.amount),
          "First raised": _short_month(f.first_seen), "Your note": f.note} for f in shown],
        hide_index=True, width="stretch", height=min(35 * len(shown) + 38, 330), on_select="rerun",
        selection_mode="single-row-required", key=f"exceptions-table-{view}-{version}",
        selection_default={"selection": {"rows": [first]}}, placeholder="",
        column_config={"Amount": money_column("Amount"), "Exception": st.column_config.TextColumn(width="large"),
                       "No.": st.column_config.NumberColumn(width="small")},
    )
    rows = table.selection.rows if table and table.selection else []
    finding = shown[rows[0]] if rows and rows[0] < len(shown) else shown[first]
    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(horizontal=True, gap="small"):
            st.badge(f"No. {listed.index(finding) + 1}", color="gray")
            st.badge(finding.status, color=STATUS_COLOUR.get(finding.status, "gray"))
            if finding.first_seen and finding.first_seen != result.month:
                st.badge(f"First raised {_month_name(finding.first_seen)}", color="gray", icon=":material/history:")
            if finding in notes:
                st.badge("For information", color="gray", icon=":material/info:")
        st.markdown(f"#### {md(finding.title)}")
        if finding.status in STATUS_MEANING and finding.status != "New":
            st.caption(f"{finding.status}: {STATUS_MEANING[finding.status]}")
        if finding.detail:
            st.markdown(md(finding.detail))
        if finding.suggestion:
            st.info(md(finding.suggestion), title="What to do", icon=":material/lightbulb:")
        if finding.entry:
            st.markdown(f"**Suggested entry**, dated {finding.entry.date:%b %d, %Y}: {md(finding.entry.memo)}")
            st.dataframe([{"Account": name, "Debit": number(debit) or None, "Credit": number(credit) or None}
                          for name, debit, credit in finding.entry.lines], hide_index=True, placeholder="",
                         column_config={"Debit": money_column("Debit"), "Credit": money_column("Credit")})
            st.caption("The tool never posts to the ledger: book the entry yourself once you have confirmed it.")
        if finding.sources:
            st.caption("Source: " + md(finding.source_text()))

        with st.form(f"decide-{finding.identity}"):
            st.markdown("**Your decision**")
            st.caption("Remembered from month to month. Your note prints beside the exception in the workbook and on the "
                       "report.")
            options = service.ALLOWED_STATUSES
            status = st.radio("Status", options, index=options.index(finding.status) if finding.status in options else 0,
                              horizontal=True, captions=[CHOICE_CAPTIONS.get(option, "") for option in options],
                              help="Open: seen, still to fix. Accepted: known and agreed; it stays visible. "
                                   "Disputed: being argued with the vendor. Resolved: dealt with outside the tool.")
            note = st.text_area("Your note", value=finding.note,
                                placeholder="In your own words: what you found out, who you spoke to, what happens next.")
            if st.form_submit_button("Save and update the month", type="primary", icon=":material/save:"):
                service.save_review(settings(), result, finding.identity, status, note, user=user())
                st.session_state["exceptions-focus"] = finding.identity
                st.session_state["exceptions-version"] = version + 1
                # Numbers move when the list is re-sorted after a save, so the next one is named, not numbered.
                after = next((f for f in shown if f.identity != finding.identity), None)
                if view == "To look at":
                    st.session_state["toast"] = f"Saved as {status}. " + (
                        f"Next up: {short(after.title)}" if after else "That was the last one to look at.")
                update_month(result, f"Saved as {status}: {finding.title}")
    with right:
        show_source(result, finding.sources, key=finding.identity)
        document = next((ref.file for ref in finding.sources
                         if ref.file and any(doc.file == ref.file for doc in result.documents)), None)
        if document:
            exclusion_controls(result, document, key=f"x-{finding.identity}")


# --------------------------------------------------------------------------- Step 4: Download and send


def report_page() -> None:
    result = need_month("Download and send", "report")
    if result is None:
        return
    heading(result, "Download and send", step="report")
    exceptions = result.report.exceptions
    waiting = waiting_in(result)
    reconciled = sum(1 for account in result.accounts if account.reconciled)
    stale = service.is_stale(settings(), result)

    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(border=True):
            st.markdown("**Before you send**")
            check(bool(result.accounts) and reconciled == len(result.accounts),
                  f"Bank accounts reconciled: {reconciled} of {len(result.accounts)}.",
                  f"Bank accounts reconciled: {reconciled} of {len(result.accounts)}.", "bank", "See why", "fix-bank")
            check(not waiting, f"Every exception has been looked at ({len(exceptions)}).",
                  f"{plural(len(waiting), 'exception')} not looked at yet.",
                  "exceptions", "Work through them", "fix-exceptions")
            check(not stale, "The month is up to date.",
                  "An earlier month has been run again since this one, so it needs running again.")
            if stale and st.button("Run this month again", key="stale-report", icon=":material/refresh:"):
                update_month(result, "The month has been brought up to date.")
    with right:
        st.markdown("**Download**")
        downloads(result, "report", primary=True)
        st.caption("The one-page report is for the fund's operating partner; every number on it names its source. The "
                   "workbook is your tracking workbook, filled in, with added tabs for the exceptions, the entries to "
                   "book and how the report ties to the ledger.")

    st.subheader("The one-page report, as it prints")
    data = service.month_output(settings(), result, "report")
    image = previews.page_image(data, 1, width=2000) if data else None
    if image is None:
        st.caption("Run the month again to produce the report.")
    else:
        with st.container(border=True):
            st.image(previews.png_bytes(image), width="stretch")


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
    if not result.accounts:
        st.warning("No bank account was reconciled this month. The Exceptions screen says why.", icon=":material/warning:")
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
            proof += [(f"On the bank, not in the ledger: {line.description} ({line.date:%b %d})", line.amount)
                      for line in account.open_bank]
            proof += [("Adjusted ledger balance", account.adjusted_ledger), ("Balance per bank statement", account.bank_closing)]
            proof += [(f"In the ledger, not on the bank: {line.entry} {line.payee} ({line.date:%b %d})", line.amount)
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

    table = st.dataframe(
        [{"Vendor": r.vendor, "Invoice no.": r.number, "Date": r.date, "Account": ", ".join(r.gl_accounts),
          "Before tax": number(r.subtotal), "HST": number(r.hst) or None, "Other tax": number(r.other_tax) or None,
          "Total": number(r.total), "Paid": number(r.paid) or None, "Still owed": number(r.outstanding) or None,
          "Counted": "No: " + r.set_aside if r.set_aside else "Yes",
          "Amounts from": "the invoice" if r.amounts_from == "document" else "the ledger (no invoice on file)",
          "Read by": how_read(r.reader) if r.doc_file else ""} for r in shown],
        hide_index=True, width="stretch", height=min(35 * len(shown) + 38, 330), on_select="rerun",
        selection_mode="single-row-required", key=f"invoice-table-{group}-{query}", placeholder="",
        column_config={name: money_column(name) for name in ("Before tax", "HST", "Other tax", "Total", "Paid", "Still owed")}
        | {"Date": st.column_config.DateColumn(format="MMM D, YYYY"),
           "Read by": st.column_config.TextColumn(help=READ_BY_HELP)},
    )
    rows = table.selection.rows if table and table.selection else []
    record = shown[rows[0]] if rows and rows[0] < len(shown) else shown[0]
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
                         + (f" on {record.posting_date:%b %d}" if record.posting_date else "") + ".")
        for payment in record.payments:
            when = payment.bank_date or payment.ledger_date
            facts.append(f"Paid {fmt(payment.amount)} by {payment.payment_entry}"
                         + (f", on the bank {when:%b %d}" if payment.bank_date else f", ledger date {when:%b %d}" if when else "") + ".")
        if record.is_contract and record.contract_amount is not None:
            facts.append(f"Contract price in force: {fmt(record.contract_amount)}"
                         + (f"; difference {fmt(record.contract_variance)}." if record.contract_variance else "; no difference."))
        for fact in facts + list(record.notes):
            st.markdown(f"- {md(fact)}")
    with right:
        show_source(result, record.sources(), key=record.key)
        if record.doc_file:
            exclusion_controls(result, record.doc_file, key=f"inv-{record.key}")


# --------------------------------------------------------------------------- Contracts and spend


def contracts_page() -> None:
    result = need_month("Contracts and spend")
    if result is None:
        return
    heading(result, "Contracts and spend")
    report = result.report
    st.caption("What the one-page report is built from: each contract vendor against its contract, everything else by "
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
                st.markdown(f"- {md(term.label)}: {fmt(term.amount)} a month from {term.effective:%b %d, %Y}")
            if chosen.reading_note:
                st.caption(md(chosen.reading_note))
        with preview:
            show_source(result, [SourceRef(kind="file", file=chosen.file)], key=f"contract-{chosen.vendor}")


# --------------------------------------------------------------------------- Set up


def setup_page() -> None:
    heading(None, "Set up")
    config = settings()
    st.caption(f"Month-end tool, version {__version__}")

    checks = service.environment(config)
    left, right = st.columns([3, 2], gap="large")
    with left:
        st.subheader("Is this computer ready?")
        if all(item.ok or not item.needed for item in checks):
            st.success("Ready to run a month.", icon=":material/check_circle:")
        else:
            st.warning("Ready to run a month, with the points marked below.", icon=":material/warning:")
        for item in checks:
            if item.ok:
                mark, state = ":green[:material/check_circle:]", ""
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
                 "AI model, and the two readings are compared. (A scanned bank statement is read once and checked line "
                 "by line against its own running balance.) The AI reading needs a key from Anthropic. Without one the "
                 "tool still runs, and marks those documents as read once.")
        with st.form("key"):
            key = st.text_input("Anthropic API key", type="password", placeholder="sk-ant-...",
                                help="Paste the key you were given. It replaces any key saved before.")
            if st.form_submit_button("Save the key on this computer", type="primary", icon=":material/save:"):
                try:
                    path = service.save_api_key(key)
                except ValueError as error:
                    st.error(str(error))
                else:
                    st.session_state["saved"] = (f"Saved to {path}. It stays on this computer and is never written to a "
                                                 "workbook or a report.")
                    st.rerun()

    st.subheader("Where things are kept")
    st.markdown(
        f"- **The tool's memory:** `{config.workspace}`. Last month's close, your decisions and notes, and saved readings "
        "of documents. Back this folder up; it is what lets next month pick up where this one ended.\n"
        "- **Each run:** a folder of its own under `runs` in the same place, holding the files as given and what was produced.\n"
        "- **Your own files are never changed.** The workbook the tool fills in is a copy.")


# --------------------------------------------------------------------------- the app


PAGES: dict[str, st.Page] = {}


def pages() -> dict[str, st.Page]:
    """The screens. The first four are the month's steps, in order."""
    if not PAGES:
        PAGES.update({
            "run": st.Page(run_page, title="Run a month", icon=":material/counter_1:", default=True),
            "summary": st.Page(summary_page, title="Summary", icon=":material/counter_2:", url_path="summary"),
            "exceptions": st.Page(exceptions_page, title="Exceptions", icon=":material/counter_3:", url_path="exceptions"),
            "report": st.Page(report_page, title="Download and send", icon=":material/counter_4:", url_path="report"),
            "bank": st.Page(bank_page, title="Bank reconciliation", icon=":material/account_balance:", url_path="bank"),
            "invoices": st.Page(invoices_page, title="Invoice log", icon=":material/receipt_long:", url_path="invoices"),
            "contracts": st.Page(contracts_page, title="Contracts and spend", icon=":material/handshake:",
                                 url_path="contracts"),
            "setup": st.Page(setup_page, title="Set up", icon=":material/settings:", url_path="setup"),
        })
    return PAGES


def main() -> None:
    st.set_page_config(page_title="Month-end close", page_icon=":material/fact_check:", layout="wide")
    st.html(STYLE)
    links = pages()
    page = st.navigation({
        "Close the month, step by step": [links["run"], links["summary"], links["exceptions"], links["report"]],
        "Look closer": [links["bank"], links["invoices"], links["contracts"]],
        "Settings": [links["setup"]],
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
                                               + (" (needs running again)" if c in stale else ""),
                         help="Every screen shows this month. A new run opens its own month.")
            if st.session_state.get("month_choice") in stale:
                st.caption(":orange[:material/warning:] An earlier month has been run again since this one. Run it again "
                           "from its Summary.")
        st.text_input("Your name", value=service.current_user(), key="user",
                      help="Recorded with every decision and note you save.")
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
