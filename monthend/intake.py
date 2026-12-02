"""Finds a month's files and works out what each one is.

Files are classified by what is in them, not by their name or the folder they sit in, so a
month that arrives as a flat folder, a zip, or with renamed files still works. Folder names
are only a tie-breaker. Nothing here stops a run: a file that cannot be understood is listed
as not used, with the reason.
"""

from __future__ import annotations

import json
import posixpath
import re
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .cache import ReadingCache, file_hash, pages_to_json
from .readers import office, ocr
from .readers.ledger import looks_like_ledger
from .readers.statement import looks_like_statement
from .readers.words import TYPED_PAGE_WORDS, Page, fit_to_page, has_text_layer, pages_without_text, pdf_pages
from .text import first_line

KIND_LABELS = {
    "ledger": "Ledger export",
    "workbook": "Tracking workbook",
    "statement": "Bank statement",
    "invoice": "Invoice or bill",
    "contract": "Contract",
    "cover_note": "Cover note",
    "info": "Read-me or note",
    "other": "Not used",
}

STATEMENT_IN_OFFICE = "This looks like a bank statement saved as a Word or Excel file"
_SYSTEM_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
# In the tool's copy of a month given as a zip (see ``unzip_safely``): what the zip held that could not be taken out.
NOT_TAKEN_OUT = ".not-taken-out.json"
# How a spreadsheet that cannot be opened at all is noted, so the run can name it if no ledger export is found.
SPREADSHEET_UNOPENED = "This spreadsheet could not be opened"
_SPREADSHEETS = {".xlsx", ".xlsm"}
_OCR_VERSION = "5"   # 4: pages turned the right way up, scanners' hidden OCR set aside, every TIFF page; 5: French amounts (1 234,56) joined and split out


class CannotOpenFiles(RuntimeError):
    """The month's files arrived as one zip, and the zip itself cannot be opened: there is nothing to run."""


@dataclass
class Item:
    path: Path                   # where the file is on disk
    name: str                    # path relative to the month's folder, with forward slashes
    sha: str
    kind: str
    read_by: str = ""            # "text" (a typed PDF, Word or Excel file), "ocr:<engine>", "text+ocr:<engine>", "text+scan",
                                 # "spreadsheet" (a ledger or workbook) or "" (not read)
    pages: list[Page] = field(default_factory=list)
    note: str = ""
    plain: str = ""              # the words of a file that is text already (an email saved as .txt or .eml)

    @property
    def text(self) -> str:
        return self.plain or "\n".join(page.text() for page in self.pages)


@dataclass
class Inventory:
    source: Path
    items: list[Item] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def of(self, kind: str) -> list[Item]:
        return [item for item in self.items if item.kind == kind]


# --------------------------------------------------------------------------- gathering


def is_system_file(relative: PurePosixPath) -> bool:
    name = relative.name.lower()
    return (
        name in _SYSTEM_NAMES
        or name.startswith("~$")          # Office lock files
        or name.startswith("._")          # macOS resource forks
        or name.startswith(".")
        or "__macosx" in (part.lower() for part in relative.parts)
    )


def unzip_safely(archive: Path, destination: Path, refused: list[tuple[str, str]] | None = None,
                 leave_out: str = "", keep_record: bool = False) -> Path:
    """Extract a zip, refusing any entry that would land outside the destination folder.

    A file in it that cannot be taken out (protected with a password, damaged, or named in a way
    this computer does not allow, or not written for want of room) is skipped, and named with the
    reason in ``refused``, so one such file never stops the month. A zip that cannot be opened at
    all raises. ``leave_out``: the name of one file in it not to take out (a file being replaced,
    see ``service.add_files``). ``keep_record``: also write down in ``destination`` what was not
    taken out, and why (``NOT_TAKEN_OUT``), for a copy that is read as a folder from then on: it
    says so each time it is read (``take_inventory``), as the zip itself does.
    """
    skipped: list[tuple[str, str]] = []
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            if member.is_dir():
                continue
            relative = PurePosixPath(member.filename.replace("\\", "/"))
            if is_system_file(relative) or (leave_out and posixpath.normpath(str(relative)) == leave_out):
                continue
            if member.flag_bits & 0x1:
                skipped.append((str(relative), "it is protected with a password"))
                continue
            try:
                target = (destination / Path(*relative.parts)).resolve()
                if root not in target.parents:
                    continue   # an entry trying to escape the folder: ignore it
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(member) as source, open(target, "wb") as sink:
                    sink.write(source.read())
            except (OSError, RuntimeError, ValueError, zipfile.BadZipFile, EOFError) as error:
                skipped.append((str(relative), f"it could not be taken out ({_short(error)})"))
    if refused is not None:
        refused.extend(skipped)
    if keep_record:
        (destination / NOT_TAKEN_OUT).write_text(json.dumps(skipped, indent=1), encoding="utf-8")
    return destination


def _not_taken_out(folder: Path) -> list[Item]:
    """For the tool's copy of a month given as a zip: what the zip held that could not be taken out (see
    ``unzip_safely``), listed as not used, as the zip's own first run lists it."""
    path = folder / NOT_TAKEN_OUT
    try:
        refused = [(str(name), str(why)) for name, why in json.loads(path.read_text(encoding="utf-8"))]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError) as error:     # there, but not readable: said, so nothing is missed in silence
        return [Item(path=path, name=NOT_TAKEN_OUT, sha="", kind="other",
                     note=f"Not read ({_short(error)}): it lists the files the month's zip could not give, so they are "
                          "not named here. Add the month's files again to see them.")]
    return _not_unpacked(path, "", refused)


def _not_unpacked(archive: Path, name: str, refused: list[tuple[str, str]]) -> list[Item]:
    """The files a zip held that could not be taken out of it, listed as not used, with what to do."""
    return [Item(path=archive, name=f"{name}/{inner}" if name else inner, sha="", kind="other",
                 note=f"Not used: {why}. " + (
                     "Ask for a copy without a password, or unzip it yourself (you will be asked for the password) and "
                     "add the files to the month's folder." if "password" in why else
                     "Unzip it yourself and add the file to the month's folder, under a shorter name if need be."))
            for inner, why in refused]


def _unpack_folder(staging: Path | None) -> Path:
    """A new, empty folder for a zip found inside the month's files: beside the run's ``staging`` folder if it has one."""
    if staging is None:
        return Path(tempfile.mkdtemp(prefix="monthend-zip-"))
    beside = staging.with_name(f"{staging.name}-zips")
    beside.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="zip-", dir=beside))


def take_inventory(source: Path, cache: ReadingCache, staging: Path | None = None, progress=None,
                   use_ocr: bool = True, within: str = "") -> Inventory:
    """List and classify every file under ``source`` (a folder or a zip).

    ``use_ocr`` False is local OCR switched off in settings: scans and photos are not read here.
    """
    source = Path(source)
    refused: list[tuple[str, str]] = []
    archive = source
    if source.is_file() and source.suffix.lower() == ".zip":
        if staging is None:
            raise ValueError("A folder to unpack the zip into is needed.")
        try:
            source = unzip_safely(source, staging, refused)
        except (zipfile.BadZipFile, OSError, RuntimeError, ValueError, EOFError) as error:
            raise CannotOpenFiles(
                f"The zip {archive.name} cannot be opened ({_short(error)}). It may be damaged or not finished "
                "downloading. Make the zip again, or give the folder itself.") from error
    if not source.is_dir():
        raise FileNotFoundError(f"Cannot find the month's folder: {source}")

    inventory = Inventory(source=source)
    inventory.items.extend(_not_unpacked(archive, "", refused))     # the month's own zip: named as its files are
    inventory.items.extend(_not_taken_out(source))                   # the tool's copy of one: the same, as recorded
    files = sorted(p for p in source.rglob("*") if p.is_file())
    for index, path in enumerate(files, 1):
        relative = PurePosixPath(path.relative_to(source).as_posix())
        if relative == PurePosixPath(NOT_TAKEN_OUT):
            continue
        if is_system_file(relative):
            inventory.skipped.append(str(relative))
            continue
        if path.suffix.lower() == ".zip":
            # A zip inside the folder: unpack it to a working folder of its own and read its
            # contents too. Never beside Dana's files: that would change her folder, and the
            # next run would read the unpacked copy as well as the zip. A run that has a folder
            # of its own unpacks it there, beside its own copy of the files, so its documents
            # can still be shown later; the computer's temporary folder is emptied now and then.
            inside: list[tuple[str, str]] = []
            try:
                inner = unzip_safely(path, _unpack_folder(staging), inside)
                nested = take_inventory(inner, cache, staging=staging, progress=None, use_ocr=use_ocr,
                                        within=f"{within}/{relative.with_suffix('')}".strip("/"))
            except Exception as error:      # a zip that cannot be opened is one file not used, not the end of the month
                inventory.items.append(Item(path=path, name=str(relative), sha="", kind="other",
                                            note=(f"A zip that could not be opened ({_short(error)}): it may be damaged or "
                                                  "not finished downloading. Ask for it again, or unzip it yourself and "
                                                  "add the files.")))
                continue
            for item in nested.items:
                item.name = f"{relative.with_suffix('')}/{item.name}"
                inventory.items.append(item)
            inventory.items.extend(_not_unpacked(path, str(relative.with_suffix("")), inside))
            inventory.skipped.extend(nested.skipped)
            continue
        if progress:
            progress("Looking at files", index, len(files), str(relative))
        try:
            inventory.items.append(_classify(path, str(relative), cache, use_ocr, folder=within))
        except Exception as error:   # one unreadable file must never stop the month
            inventory.items.append(Item(path=path, name=str(relative), sha="", kind="other",
                                        note=f"Could not be opened: {error}"))
    return inventory


# --------------------------------------------------------------------------- classifying


def _classify(path: Path, name: str, cache: ReadingCache, use_ocr: bool = True, folder: str = "") -> Item:
    """What one file is. ``folder``: where the zip it came out of sits ("invoices/photos" for invoices/photos.zip)."""
    suffix = path.suffix.lower()
    sha = file_hash(path)
    hint = _folder_hint(f"{folder}/{name}" if folder else name)

    if suffix in _SPREADSHEETS:
        unopened = _cannot_open(path)
        if unopened:
            return Item(path, name, sha, "other",
                        note=(f"{SPREADSHEET_UNOPENED} ({unopened}): it may be damaged, or protected with a password. "
                              "If it matters, save or export it again and add the new copy."))
        # The workbook first: one the tool completed has a tab of entries to book, headed like a ledger.
        if _looks_like_tracking_workbook(path):
            return Item(path, name, sha, "workbook", read_by="spreadsheet")
        if looks_like_ledger(path):
            return Item(path, name, sha, "ledger", read_by="spreadsheet")
        # A vendor may send its invoice as a spreadsheet: it is read like a typed PDF, if it says it is one.
        sent = _office_item(path, name, sha, cache, use_ocr)
        if sent.kind in {"invoice", "contract"}:
            return sent
        return Item(path, name, sha, "other", read_by="spreadsheet",
                    note=sent.note or "A spreadsheet, but not a ledger export, the tracking workbook or an invoice.")

    if suffix in office.WORD:
        return _office_item(path, name, sha, cache, use_ocr)

    if suffix in {".txt", ".md"}:
        # A covering email saved as text is shown beside the results, like one saved as a PDF.
        text = _plain_text(path)
        if classify_text(text)[0] == "cover_note":
            return Item(path, name, sha, "cover_note", read_by="text", plain=text.strip(),
                        note="An email or memo: shown for reference only; it does not change any figure.")
        return Item(path, name, sha, "info", read_by="text", note="Read-me text; not part of the figures.")

    if suffix == ".eml":
        text, attached = _email_text(path)
        note = "An email: shown for reference only; it does not change any figure."
        if attached:
            note += (f" It carries {len(attached)} attachment{'s' if len(attached) != 1 else ''} ({', '.join(attached[:6])}"
                     f"{', ...' if len(attached) > 6 else ''}) that the tool has not opened: save them into the month's folder.")
        return Item(path, name, sha, "cover_note", read_by="text", plain=text.strip(), note=note)

    if suffix == ".pdf" or suffix in ocr.IMAGE_SUFFIXES:
        read_by, pages, problem = read_words(path, sha, cache, use_ocr=use_ocr)
        text = "\n".join(page.text() for page in pages)
        kind, why = classify_text(text, hint)
        if problem and not pages and kind == "other":
            # With no words there is nothing to tell an invoice from a statement by; a folder name is.
            problem += (" Without its words the tool cannot tell what it is: put it in a folder named invoices, "
                        "contracts or bank statements, and it will be read by AI.")
        note = problem or why
        return Item(path, name, sha, kind, read_by=read_by, pages=pages, note=note)

    if suffix == ".csv":
        # Ledger exports often come as CSV. The bank's download of an account's activity is used to check the items
        # in transit. Any other CSV is listed, not used.
        if _looks_like_bank_download(path):
            return Item(path, name, sha, "other", read_by="spreadsheet", note=BANK_DOWNLOAD)
        if looks_like_ledger(path):
            return Item(path, name, sha, "ledger", read_by="spreadsheet")
        return Item(path, name, sha, "other", read_by="spreadsheet",
                    note="A CSV file, but not a ledger export (no Date, Account, Debit and Credit columns).")

    if suffix in office.SAVE_AS:
        better = ".xlsx" if suffix in {".xls", ".ods", ".numbers"} else ".docx"
        return Item(path, name, sha, "other",
                    note=f"This is {office.SAVE_AS[suffix]}, which the tool does not read. Open it, save it as {better} "
                         "or as a PDF, add that to the month's files, and process the month again.")

    if suffix in {".msg", ".html", ".htm"}:
        return Item(path, name, sha, "other", note=f"{suffix} files are not read yet; open it and enter it by hand if it matters.")
    return Item(path, name, sha, "other", note="Not a kind of file this tool reads.")


def _office_item(path: Path, name: str, sha: str, cache: ReadingCache, use_ocr: bool) -> Item:
    """A Word or Excel file: its words, laid out as on a page, and what it is.

    Its words are exact, like a typed PDF's. A file whose content is a scan or photo pasted in
    is read from its pictures by OCR, like a scan. It is an invoice or a contract only if its own
    words say so (see ``office.why_not_one_invoice``), whatever folder it is in. A bank statement
    is read from the bank's own PDF, never from a copy made in Word or Excel.
    """
    try:
        layout = office.read(path)
    except office.NotReadable as error:
        return Item(path, name, sha, "other", note=str(error))
    read_by, pages, problem = read_words(path, sha, cache, use_ocr=use_ocr, layout=layout)
    text = "\n".join(page.text() for page in pages)
    # What it is comes from its own words, never from its folder: a spreadsheet or a Word file in the
    # month's folder is more often a working paper than a bill, and what is not shown to be a bill is
    # never read as one, nor offered to the AI reader.
    kind, why = classify_text(text)
    if office.is_pictures(layout):
        if not pages:
            return Item(path, name, sha, "other", read_by=read_by, note=(
                (problem or "A scan or photo pasted into this file, and nothing could be read from it.")
                + " Save the scan itself, or this file as a PDF, into the month's invoices folder to have it read."))
    elif kind in {"invoice", "other"}:
        not_one = office.why_not_one_invoice(layout)
        kind, why = ("other", not_one) if not_one else ("invoice", "")
    if kind == "statement":
        return Item(path, name, sha, "other", read_by=read_by,
                    note=f"{STATEMENT_IN_OFFICE}. Statements are read from the bank's own PDF statement: add that to the "
                         "month's files.")
    if kind == "cover_note":
        return Item(path, name, sha, kind, read_by=read_by, plain=layout.text.strip(), note=why)
    if kind == "other":
        if office.is_pictures(layout):
            why += " If it is a bill, save the scan itself, or this file as a PDF, into the month's invoices folder."
        return Item(path, name, sha, kind, read_by=read_by, note=problem or why)    # its words are not kept: not used
    return Item(path, name, sha, kind, read_by=read_by, pages=pages, note=problem or why)


def _plain_text(path: Path, limit: int = 200_000) -> str:
    """A text file's words, whatever it was saved as (Notepad on Windows writes UTF-16 or the local code page)."""
    raw = path.read_bytes()[:limit]
    # UTF-16 only when the file says so with its opening mark: almost any bytes "decode" as UTF-16.
    order = ("utf-16",) if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252")
    text = None
    for encoding in order:
        try:
            text = raw.decode(encoding)
            break
        except UnicodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")     # a file saved on Windows ends its lines with two characters


def _email_text(path: Path) -> tuple[str, list[str]]:
    """An .eml file as the text a reader would see (who, when, subject, body) and the names of its attachments."""
    import email
    import email.policy

    message = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    head = [f"{label}: {message[label]}" for label in ("From", "To", "Cc", "Date", "Subject") if message[label]]
    part, body = None, ""
    try:
        part = message.get_body(preferencelist=("plain", "html"))
        body = part.get_content() if part is not None else ""
    except Exception:
        body = ""
    if part is not None and part.get_content_type() == "text/html":
        body = re.sub(r"(?is)<(script|style).*?</\1>", "", body)
        body = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", body)
        body = re.sub(r"<[^>]+>", "", body)
        import html

        body = html.unescape(body)
    attached = [part.get_filename() for part in message.iter_attachments() if part.get_filename()]
    body = str(body).replace("\r\n", "\n").replace("\r", "\n").strip()
    return "\n".join(head) + "\n\n" + body, attached


def read_words(path: Path, sha: str, cache: ReadingCache, use_ocr: bool = True,
               layout: office.Layout | None = None) -> tuple[str, list[Page], str]:
    """Words with positions for a PDF, a picture, or a Word or Excel file: each page's text layer where it has one,
    otherwise OCR.

    Returns (how it was read, pages, problem). How it was read is "text", "ocr:<engine>",
    "text+ocr:<engine>" for a PDF with typed pages and scanned ones, "text+scan" for such a
    PDF when no OCR is installed (the scanned pages are then left to the AI reader), or ""
    when nothing could be read here. "ocr:scanner" is a scan whose scanner left its own OCR
    in it, used only when this computer cannot read the scan itself. OCR results are cached
    by file hash. With ``use_ocr`` False (local OCR switched off in settings) no OCR is run
    and no saved OCR reading is used.

    A Word or Excel file is read as "text" from its own words, laid out as on a page; one whose
    content is a scan or photo pasted in is read by OCR from its pictures, like a scan. ``layout``
    is the file already laid out, when the caller has it.
    """
    engine = ocr.default_engine() if use_ocr else None
    no_engine = "no local OCR is installed" if use_ocr else "local OCR is switched off in settings"
    typed: list[Page] = []
    if path.suffix.lower() in office.SUFFIXES:
        try:
            layout = layout or office.read(path)
        except office.NotReadable as error:
            return "", [], str(error)
        if not office.is_pictures(layout):
            return "text", layout.pages, layout.note
        if engine is None:
            return "", [], f"A scan or photo pasted into this file, and {no_engine}; it needs the AI reader."
    if path.suffix.lower() == ".pdf":
        try:
            typed = pdf_pages(path)
        except Exception as error:
            return "", [], f"The PDF could not be opened ({_short(error)}). It may be password-protected or damaged."
        _mark_hidden_text(path, typed)
        short = pages_without_text(typed)
        if not short:
            return "text", typed, ""
        if len(short) < len(typed):
            return _typed_and_scanned(path, sha, cache, typed, short, engine, no_engine)

    # Every page is a picture (or the file is one): read all of it by OCR.
    if engine is None:
        if has_text_layer(typed):
            return "text", typed, ""
        return _scanners_own_reading(typed, no_engine) or (
            "", [], f"A scan or photo, and {no_engine}; it needs the AI reader.")
    cached = cache.get_pages(sha, f"ocr-{engine}", _OCR_VERSION)
    if cached is not None:
        pages, used = cached, engine
    else:
        try:
            pages, used = ocr.ocr_file(path, engine)
        except Exception as error:
            if has_text_layer(typed):
                return "text", typed, ""
            return _scanners_own_reading(typed, f"OCR could not read it ({_short(error)})") or (
                "", [], f"OCR could not read this file ({_short(error)}).")
        cache.put(sha, f"ocr-{used}", _OCR_VERSION, pages_to_json(pages))
    if has_text_layer(typed) and not _says_more(sum(len(p.words) for p in pages), sum(len(p.words) for p in typed)):
        return "text", typed, ""      # a typed file whose pages are all short: its own text is the exact reading
    return f"ocr:{used}", pages, ""


def _mark_hidden_text(path: Path, pages: list[Page]) -> None:
    """Mark the pages whose words are a scanner's hidden OCR over a scan (see ``ocr.pages_with_hidden_text``).

    Only a page that carries a picture and has words can be one, so a typed PDF is not opened a second time.
    """
    if not any(page.picture and page.words for page in pages):
        return
    try:
        hidden = ocr.pages_with_hidden_text(path)
    except Exception:
        return
    for page in pages:
        page.hidden = page.number in hidden and bool(page.words)


def _scanners_own_reading(typed: list[Page], why: str) -> tuple[str, list[Page], str] | None:
    """A scan this computer cannot read, but whose scanner left its own OCR in it: better than nothing.

    It is not typed text, so it is not called that: it is read once, and the AI reader is asked for a second reading.
    """
    if not any(page.hidden for page in typed):
        return None
    return "ocr:scanner", typed, (f"A scan; {why}, so the text its scanner recognised was used. "
                                  "It is a single reading until the AI reader checks it.")


def _says_more(in_picture: int, in_text: int) -> bool:
    """Does the picture of a page hold clearly more words than its text layer? Then the page is a scan."""
    return in_picture >= TYPED_PAGE_WORDS and in_picture > 2 * in_text


def _typed_and_scanned(path: Path, sha: str, cache: ReadingCache, typed: list[Page], short: list[int],
                       engine: str | None, no_engine: str) -> tuple[str, list[Page], str]:
    """A PDF with typed pages and pages that are pictures: a signed amendment scanned onto the end
    of a contract, or a statement page scanned in. The typed pages stay exact; the others are read by OCR.

    A page that is short because it is short (a signature page, a last page with two lines)
    reads the same either way and is left as it is.
    """
    # Without OCR, only a page that carries a picture is called a scan; a short typed page is not.
    pictures_on = [page.number for page in typed if page.number in short and page.picture]
    listed = ", ".join(str(number) for number in pictures_on)
    if engine is None:
        if pictures_on:
            return "text+scan", typed, (f"Page {listed} of this file is a scan and {no_engine}, "
                                        "so only the typed pages were read on this computer.")
        return "text", typed, ""
    key = f"ocr-pages-{engine}"
    read = cache.get_pages(sha, key, _OCR_VERSION)
    if read is None:
        try:
            read, _ = ocr.ocr_pdf_pages(path, short, engine)
        except Exception as error:
            if pictures_on:
                return "text+scan", typed, (f"Page {listed} of this file is a scan that OCR could not read "
                                            f"({_short(error)}), so only the typed pages were read on this computer.")
            return "text", typed, ""
        cache.put(sha, key, _OCR_VERSION, pages_to_json(read))
    pictures = {page.number: page for page in read}
    pages: list[Page] = []
    filled = kept_hidden = False
    for page in typed:
        picture = pictures.get(page.number)
        # A page whose only words are its scanner's hidden OCR takes this computer's reading of it.
        if picture is not None and ((page.hidden and picture.words) or _says_more(len(picture.words), len(page.words))):
            pages.append(fit_to_page(picture, page.width, page.height))
            filled = True
        else:
            pages.append(page)
            kept_hidden = kept_hidden or page.hidden
    if filled:
        return f"text+ocr:{engine}", pages, ""
    return ("text+ocr:scanner", pages, "") if kept_hidden else ("text", typed, "")


def classify_text(text: str, hint: str = "") -> tuple[str, str]:
    """Decide what a document is from its words. Returns (kind, short reason or note)."""
    lowered = text.lower()
    head = "\n".join(text.splitlines()[:12]).lower()

    if re.search(r"^\s*from:", head, re.MULTILINE) and re.search(r"^\s*(to|subject):", head, re.MULTILINE):
        return "cover_note", "An email or memo: shown for reference only; it does not change any figure."
    if looks_like_statement(text):
        return "statement", ""
    contract_heading = re.search(r"\b(agreement|lease|contract|amendment|amending)\b", head)
    if contract_heading and re.search(r"\bbetween\b", lowered) and re.search(
        r"effective date|commencement date|\bterm\b|/s/|signed by|takes effect|is amended|amending their|for the \w+:", lowered
    ):
        return "contract", ""
    invoice_words = re.search(r"\binvoice\b|\bbill number\b|\byour bill\b|amount due|balance due|total due|credit note|credit memo", lowered)
    has_amount = re.search(r"\d\.\d{2}\b", text) is not None
    if invoice_words and has_amount:
        return "invoice", ""

    if hint in {"invoice", "contract", "statement"}:
        return hint, f"Could not tell what this is from its text; treated as a {KIND_LABELS[hint].lower()} because of the folder it is in."
    if not text.strip():
        return "other", "No text could be read from this file."
    return "other", "Not recognised as a statement, invoice or contract."


def _folder_hint(name: str) -> str:
    folders = " ".join(PurePosixPath(name).parts[:-1]).lower()
    if re.search(r"invoice|bill|payable", folders):
        return "invoice"
    if re.search(r"contract|agreement|lease", folders):
        return "contract"
    if re.search(r"statement|bank", folders):
        return "statement"
    return ""


BANK_DOWNLOAD = "The bank's download of an account's activity: used to say which items in transit went through."


def _looks_like_bank_download(path: Path) -> bool:
    """The bank's download of one account's activity, with the balance after each line.

    Its columns can be named as a ledger's are (Date, Account Number, Debit, Credit), but every
    row is for the one bank account, it carries a running balance, and no account is named.
    """
    import csv

    from .reconcile.bank import read_later_activity

    try:
        with open(path, newline="", encoding="utf-8-sig") as handle:
            headings = [(heading or "").strip().lower() for heading in next(csv.reader(handle), [])]
    except (OSError, UnicodeDecodeError, csv.Error):
        return False
    named = any("account" in heading and ("name" in heading or "description" in heading) for heading in headings)
    if named or not any("balance" in heading for heading in headings):
        return False
    accounts = {account for account, *_ in read_later_activity(path)}
    return len(accounts) == 1 and "" not in accounts


def _cannot_open(path: Path) -> str:
    """Why a spreadsheet cannot be opened at all, in a few words; "" when it opens."""
    import openpyxl

    try:
        openpyxl.load_workbook(str(path), read_only=True).close()
    except Exception as error:
        return _short(error)
    return ""


def _looks_like_tracking_workbook(path: Path) -> bool:
    """Dana's workbook is recognised by the headings its tabs carry, whatever the tabs are called."""
    import openpyxl

    try:
        workbook = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    except Exception:
        return False
    signals = 0
    try:
        for sheet in workbook.worksheets:
            seen = " | ".join(
                str(value).strip().lower()
                for row in sheet.iter_rows(min_row=1, max_row=30, values_only=True)
                for value in row
                if value not in (None, "")
            )
            if "invoice no" in seen and "subtotal" in seen:
                signals += 1
            if "monthly amount per contract" in seen:
                signals += 1
            if "bank date" in seen and "status" in seen:
                signals += 1
            if "other spend by category" in seen or "vendor spend report" in seen:
                signals += 1
    finally:
        workbook.close()
    return signals >= 2


def _short(error: Exception) -> str:
    return first_line(error, 120) or type(error).__name__
