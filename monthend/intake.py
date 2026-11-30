"""Finds a month's files and works out what each one is.

Files are classified by what is in them, not by their name or the folder they sit in, so a
month that arrives as a flat folder, a zip, or with renamed files still works. Folder names
are only a tie-breaker. Nothing here stops a run: a file that cannot be understood is listed
as not used, with the reason.
"""

from __future__ import annotations

import re
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .cache import ReadingCache, file_hash, pages_from_json, pages_to_json
from .readers import ocr
from .readers.ledger import looks_like_ledger
from .readers.statement import looks_like_statement
from .readers.words import Page, has_text_layer, pdf_pages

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

_SYSTEM_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
_SPREADSHEETS = {".xlsx", ".xlsm"}
_OCR_VERSION = "2"


@dataclass
class Item:
    path: Path                   # where the file is on disk
    name: str                    # path relative to the month's folder, with forward slashes
    sha: str
    kind: str
    read_by: str = ""            # "text", "ocr:tesseract", "ocr:rapidocr", "spreadsheet" or "" (not read)
    pages: list[Page] = field(default_factory=list)
    note: str = ""

    @property
    def text(self) -> str:
        return "\n".join(page.text() for page in self.pages)

    @property
    def is_image_only(self) -> bool:
        return self.read_by.startswith("ocr") or (self.read_by == "" and self.path.suffix.lower() != ".txt")


@dataclass
class Inventory:
    source: Path
    items: list[Item] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def of(self, kind: str) -> list[Item]:
        return [item for item in self.items if item.kind == kind]

    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for item in self.items:
            result[item.kind] = result.get(item.kind, 0) + 1
        return result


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


def unzip_safely(archive: Path, destination: Path) -> Path:
    """Extract a zip, refusing any entry that would land outside the destination folder."""
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            if member.is_dir():
                continue
            relative = PurePosixPath(member.filename.replace("\\", "/"))
            if is_system_file(relative):
                continue
            target = (destination / Path(*relative.parts)).resolve()
            if root not in target.parents:
                continue   # an entry trying to escape the folder: ignore it
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(member) as source, open(target, "wb") as sink:
                sink.write(source.read())
    return destination


def take_inventory(source: Path, cache: ReadingCache, staging: Path | None = None, progress=None) -> Inventory:
    """List and classify every file under ``source`` (a folder or a zip)."""
    source = Path(source)
    if source.is_file() and source.suffix.lower() == ".zip":
        if staging is None:
            raise ValueError("A folder to unpack the zip into is needed.")
        source = unzip_safely(source, staging)
    if not source.is_dir():
        raise FileNotFoundError(f"Cannot find the month's folder: {source}")

    inventory = Inventory(source=source)
    files = sorted(p for p in source.rglob("*") if p.is_file())
    for index, path in enumerate(files, 1):
        relative = PurePosixPath(path.relative_to(source).as_posix())
        if is_system_file(relative):
            inventory.skipped.append(str(relative))
            continue
        if path.suffix.lower() == ".zip":
            # A zip inside the folder: unpack it to a working folder of its own and read its
            # contents too. Never beside Dana's files: that would change her folder, and the
            # next run would read the unpacked copy as well as the zip.
            inner = unzip_safely(path, Path(tempfile.mkdtemp(prefix="monthend-zip-")))
            nested = take_inventory(inner, cache, progress=None)
            for item in nested.items:
                item.name = f"{relative.with_suffix('')}/{item.name}"
                inventory.items.append(item)
            inventory.skipped.extend(nested.skipped)
            continue
        if progress:
            progress("Looking at files", index, len(files), str(relative))
        try:
            inventory.items.append(_classify(path, str(relative), cache))
        except Exception as error:   # one unreadable file must never stop the month
            inventory.items.append(Item(path=path, name=str(relative), sha="", kind="other",
                                        note=f"Could not be opened: {error}"))
    return inventory


# --------------------------------------------------------------------------- classifying


def _classify(path: Path, name: str, cache: ReadingCache) -> Item:
    suffix = path.suffix.lower()
    sha = file_hash(path)
    hint = _folder_hint(name)

    if suffix in _SPREADSHEETS:
        if looks_like_ledger(path):
            return Item(path, name, sha, "ledger", read_by="spreadsheet")
        if _looks_like_tracking_workbook(path):
            return Item(path, name, sha, "workbook", read_by="spreadsheet")
        return Item(path, name, sha, "other", read_by="spreadsheet",
                    note="A spreadsheet, but neither a ledger export nor the tracking workbook.")

    if suffix in {".txt", ".md"}:
        return Item(path, name, sha, "info", read_by="text", note="Read-me text; not part of the figures.")

    if suffix == ".pdf" or suffix in ocr.IMAGE_SUFFIXES:
        read_by, pages, problem = read_words(path, sha, cache)
        text = "\n".join(page.text() for page in pages)
        kind, why = classify_text(text, hint)
        note = problem or why
        return Item(path, name, sha, kind, read_by=read_by, pages=pages, note=note)

    if suffix == ".csv":
        # Ledger exports often come as CSV. Any other CSV is listed, not used.
        if looks_like_ledger(path):
            return Item(path, name, sha, "ledger", read_by="spreadsheet")
        return Item(path, name, sha, "other", read_by="spreadsheet",
                    note="A CSV file, but not a ledger export (no Date, Account, Debit and Credit columns).")

    if suffix == ".xls":
        return Item(path, name, sha, "other",
                    note="An old-format Excel file (.xls). Open it in Excel, save it as .xlsx, and run the month again.")

    if suffix in {".docx", ".doc", ".eml", ".msg", ".rtf", ".html", ".htm"}:
        return Item(path, name, sha, "other", note=f"{suffix} files are not read yet; open it and enter it by hand if it matters.")
    return Item(path, name, sha, "other", note="Not a kind of file this tool reads.")


def read_words(path: Path, sha: str, cache: ReadingCache) -> tuple[str, list[Page], str]:
    """Words with positions for a PDF or picture: the text layer if there is one, otherwise OCR.

    Returns (how it was read, pages, problem). OCR results are cached by file hash.
    """
    if path.suffix.lower() == ".pdf":
        try:
            pages = pdf_pages(path)
        except Exception as error:
            return "", [], f"The PDF could not be opened ({_short(error)}). It may be password-protected or damaged."
        if has_text_layer(pages):
            return "text", pages, ""

    engine = ocr.default_engine()
    if engine is None:
        return "", [], "A scan or photo, and no local OCR is installed; it needs the AI reader."
    cached = cache.get(sha, f"ocr-{engine}", _OCR_VERSION)
    if cached is not None:
        return f"ocr:{engine}", pages_from_json(cached), ""
    try:
        pages, used = ocr.ocr_file(path, engine)
    except Exception as error:
        return "", [], f"OCR could not read this file ({_short(error)})."
    cache.put(sha, f"ocr-{used}", _OCR_VERSION, pages_to_json(pages))
    return f"ocr:{used}", pages, ""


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
        r"effective date|commencement date|\bterm\b|/s/|signed by", lowered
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
    return str(error).strip().splitlines()[0][:120] if str(error).strip() else type(error).__name__
