"""Build what is handed over: the tool for each system, the source, and the folder sent to the client.

    uv run --no-sync python tools/package.py --ref main       # everything, from a commit
    uv run --no-sync python tools/package.py                  # everything, from HEAD
    python tools/package.py --system mac --out dist           # one system's zip only (what CI does)
    uv run --no-sync python tools/package.py --source DIR     # from a folder, to try a change before it is committed

The whole build turns ``docs/READ_ME_FIRST.md`` into a PDF, with reportlab and pdfplumber, the
tool's own packages: run it with the tool's Python. ``uv run --no-sync`` (or ``.venv/bin/python``,
``.venv\\Scripts\\python`` on Windows) uses that Python as it is, without re-installing anything.
``--system`` builds one zip and needs only a plain Python.

Where it goes: the handover folder and its zip at the top of the repository, where they are
easy to find, and everything else the build makes in a hidden ``.build/`` beside them (the
system zips, the source zip, the uv downloads). ``--out DIR`` puts all of it in DIR instead, as CI
does. What is built:

- ``Month-end tool for Mac.zip`` and ``Month-end tool for Windows.zip``. At the top: the one
  Start file for that system and a short read-me. Everything else is in ``Tool files``, with
  the uv that installs the rest and ``built.txt``, when that version was made (so the launcher
  never lets an older download replace a newer install). Both systems unzip into a folder
  named after the zip, so the zip has no folder of its own at the top (paths stay short
  enough for Windows).
- ``ControllerAutomation_handover.zip``: the commit's files under ``ControllerAutomation/``, for
  anyone reading the code: all of them but those kept on main only (``ON_MAIN_ONLY``).
- ``Harbourline month-end handover/``, and the same as ``Harbourline month-end handover.zip``: what
  is sent to the client, by link (it is over 50 MB). ``Read me first.pdf``, made from
  ``docs/READ_ME_FIRST.md`` at the commit (the guide is no file here: it is the tool's own Help
  page, ``docs/HELP.md``, by the user's decision of 2026-12-01); ``September 2026 results/``,
  the commit's own ``deliverables/September_2026_Lakeshore/`` files copied byte for byte, except
  the cover note, which is not sent; the two system zips; and ``Source code.zip``, the source zip.
  A document the PDF maker cannot render in full stops the build, naming the line
  (``tools/mdpdf.py``).

The assumptions are kept on main only (the user's decision of 2026-12-02): ``docs/ASSUMPTIONS.md``
and, made from it, ``Assumptions.pdf`` at the top of the repository are left out of everything a
build makes, the handover folder, its zip and every zip in it (``ON_MAIN_ONLY``, in ``to_send``).

The files come from ``git archive``, so nothing uncommitted or ignored gets in. Every file in a
zip is dated at the commit, so building the same commit again, on any computer, gives the same
system zips. uv itself is never in the repository: it is downloaded from its release on GitHub,
once, and each download must match the SHA-256 written below or the build stops.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# The uv the zips carry, and that CI tests with (.github/workflows/tests.yml pins the same version).
# Its macOS builds are signed with a Developer ID and notarized by Apple (checked with spctl).
# The hashes are the ones uv publishes beside each download (<file>.sha256 on the release page,
# https://github.com/astral-sh/uv/releases/tag/0.13.10), taken on 2026-12-01 and checked against
# the files downloaded that day.
UV_VERSION = "0.13.10"
UV_RELEASE = "https://github.com/astral-sh/uv/releases/download/{version}/{file}"
UV_DOWNLOADS = {
    # name: (release file, its sha256, the program inside it, where it goes under Tool files)
    "mac-arm64": ("uv-aarch64-apple-darwin.tar.gz",
                  "e419bf07533bdbf48795fc793601c834dd79db57a8c49ce8e25cfe3a8639958d",
                  "uv-aarch64-apple-darwin/uv", "uv/arm64/uv"),
    "mac-x86_64": ("uv-x86_64-apple-darwin.tar.gz",
                   "153e03197588204c04fc4c81cc4bafbfa4280222a385e4ee36a87aeec0ae63b4",
                   "uv-x86_64-apple-darwin/uv", "uv/x86_64/uv"),
    "windows": ("uv-x86_64-pc-windows-msvc.zip",
                "297b3881fe1adfb922becc2c1613202abb41dc83ea5ff43d472aa087ca1f8683",
                "uv.exe", "uv/uv.exe"),
}

TOOL_FOLDER = "Tool files"
HANDOVER = "Harbourline month-end handover"
HANDOVER_DOCUMENTS = [                      # Markdown at the commit -> PDF in the handover folder
    ("docs/READ_ME_FIRST.md", "Read me first.pdf"),
]
# The assumptions, kept on main only (the user's decision, 2026-12-02: "handover shouldnt include assumptions").
# Both are committed, so GitHub and ``git archive`` have them; every build leaves them out of all it makes (to_send).
# Not an export-ignore, which would take them out of ``git archive`` as well. The PDF is made from the Markdown with
# ``python tools/mdpdf.py docs/ASSUMPTIONS.md Assumptions.pdf``; tests/test_handover.py holds the one to the other.
PDF_ON_MAIN = [("docs/ASSUMPTIONS.md", "Assumptions.pdf")]
ON_MAIN_ONLY = ("Assumptions.pdf", "docs/ASSUMPTIONS.md")
RESULTS_FOLDER = "deliverables/"
NOT_SENT = ("Cover_note",)                  # results files left out of what is sent (the user's decision, 2026-12-01)
MADE = f".{HANDOVER}.made"                 # in the build folder: the files the last build put in the handover
BUILD_FOLDER = ".build"                     # at the top of the repository: all a build makes but the handover
# Files a computer makes by itself in a folder someone opens: never the user's work, never sent, never a reason to stop.
SYSTEM_FILES = {".ds_store", "thumbs.db", "desktop.ini"}


def is_system_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name.lower() in SYSTEM_FILES or name.startswith("._")
SYSTEMS = {
    "mac": {"zip": "Month-end tool for Mac.zip", "start": "Start month-end tool.command",
            "other": "Start month-end tool.cmd", "uv": ["mac-arm64", "mac-x86_64"], "newline": "\n"},
    "windows": {"zip": "Month-end tool for Windows.zip", "start": "Start month-end tool.cmd",
                "other": "Start month-end tool.command", "uv": ["windows"], "newline": "\r\n"},
}
SOURCE_ZIP = "ControllerAutomation_handover.zip"
SOURCE_PREFIX = "ControllerAutomation/"
# Windows' Extract All fails on a path over 260 characters. A typical place to unzip, with a long
# name and OneDrive, is about 95: C:\Users\firstname.lastname\OneDrive - Company Name\Downloads\
# plus the zip's own folder name.
LONGEST_INSIDE = 150

READ_ME = {
    "mac": """Month-end tool

1. Double-click "Start month-end tool".
   The first time, your Mac says it cannot check the file. Choose Done, open System Settings,
   go to Privacy & Security, scroll down to the line about "Start month-end tool", choose
   Open Anyway and confirm with your password. You only do this once.
2. The first start installs the tool, which takes a few minutes, then your browser opens on it.
   If your Mac asks whether the tool may use your Documents folder, choose Allow: that is
   where it keeps its memory of each month.
3. From then on, start it from Month-end tool in Launchpad or your Applications folder.
   This folder can be deleted.

The full guide is Help, at the bottom of the tool's menu. Should the tool not start, the
same text is in Tool files/docs/HELP.md.
""",
    "windows": """Month-end tool

1. Unzip this first: right-click the zip and choose Extract All. Then double-click
   "Start month-end tool" in the folder that opens.
   If Windows says "Windows protected your PC", choose More info, then Run anyway.
2. The first start installs the tool, which takes a few minutes, then your browser opens on it.
3. From then on, start it from the Month-end tool icon on your desktop or in the Start menu.
   This folder can be deleted.

The full guide is Help, at the bottom of the tool's menu. Should the tool not start, the
same text is in Tool files\\docs\\HELP.md.
""",
}

UV_NOTICE = """uv {version}, the installer the month-end tool uses to install Python and its own parts.
Made by Astral, https://github.com/astral-sh/uv, under the MIT or Apache 2.0 licence (either):
https://github.com/astral-sh/uv/blob/{version}/LICENSE-MIT
https://github.com/astral-sh/uv/blob/{version}/LICENSE-APACHE
Downloaded unchanged from {url}
"""


class Entry:
    """One file for a zip: its path inside, its bytes, whether it may be run, and its commit's time if it has one."""

    def __init__(self, name: str, data: bytes, executable: bool = False, committed: float | None = None):
        self.name = name
        self.data = data
        self.executable = executable
        self.committed = committed


# The date every file in a zip carries, so that the same files always make the same zip, on any
# computer: the commit's time (in UTC) for a build from a commit, this fixed date for one from a folder.
FOLDER_STAMP = (1980, 1, 1, 0, 0, 0)


# In Tool files: when this version was made, in seconds, which the launcher reads (``launcher.BUILT_FILE``) so
# that an older download never replaces a newer install. A build from a folder says when it was built.
BUILT_FILE = "built.txt"


def built_time(files: list[Entry]) -> int:
    """When a build's version was made: its commit's time, or now for a build from a folder."""
    times = [entry.committed for entry in files if entry.committed is not None]
    return int(max(times)) if times else int(time.time())


def zip_stamp(files: list[Entry]) -> tuple[int, int, int, int, int, int]:
    """The date for a build's zips, from the files it is made of (see ``FOLDER_STAMP``)."""
    times = [entry.committed for entry in files if entry.committed is not None]
    return tuple(time.gmtime(max(times))[:6]) if times else FOLDER_STAMP


def files_from_git(ref: str) -> list[Entry]:
    done = subprocess.run(["git", "archive", "--format=tar", ref], cwd=REPO, capture_output=True, check=True)
    entries = []
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        for member in archive.getmembers():
            if member.isfile():
                data = archive.extractfile(member).read()
                entries.append(Entry(member.name, data, bool(member.mode & 0o111), committed=member.mtime))
    return entries


SKIPPED = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "workspace", "scratch", ".DS_Store", ".env",
           BUILD_FOLDER, HANDOVER, f"{HANDOVER}.zip"}       # a build from a folder never takes in an earlier build


def to_send(files: list[Entry]) -> list[Entry]:
    """The files a build may put in what it makes: every one but those kept on main only (``ON_MAIN_ONLY``)."""
    return [entry for entry in files if entry.name not in ON_MAIN_ONLY]


def files_from_folder(folder: Path) -> list[Entry]:
    found = []
    for top, names, files in os.walk(folder):
        names[:] = [name for name in names if name not in SKIPPED]       # not walked into at all (.venv, .git)
        found.extend(Path(top) / name for name in files if name not in SKIPPED)
    entries = []
    for path in sorted(found):
        if path.is_file():
            entries.append(Entry(path.relative_to(folder).as_posix(), path.read_bytes(), bool(path.stat().st_mode & 0o111)))
    return entries


def fetch_uv(name: str, cache: Path) -> bytes:
    """The uv program for one system: downloaded once into the cache, and checked against its pinned hash."""
    release_file, expected, inside, _ = UV_DOWNLOADS[name]
    saved = cache / f"uv-{UV_VERSION}" / release_file
    if not saved.exists():
        saved.parent.mkdir(parents=True, exist_ok=True)
        url = UV_RELEASE.format(version=UV_VERSION, file=release_file)
        print(f"Downloading {url}")
        partial = saved.with_name(saved.name + ".partial")
        try:
            with urllib.request.urlopen(url, timeout=120) as reply:
                partial.write_bytes(reply.read())
            partial.replace(saved)                  # only a whole download is kept, never half of one
        finally:
            partial.unlink(missing_ok=True)
    data = saved.read_bytes()
    found = hashlib.sha256(data).hexdigest()
    if found != expected:
        saved.unlink()
        raise SystemExit(f"{release_file} does not match its pinned SHA-256 (expected {expected}, got {found}). "
                         "Nothing was built.")
    if release_file.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return archive.read(inside)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        return archive.extractfile(inside).read()


def with_newlines(data: bytes, newline: str) -> bytes:
    text = data.replace(b"\r\n", b"\n")
    return text.replace(b"\n", b"\r\n") if newline == "\r\n" else text


def system_entries(system: str, files: list[Entry], cache: Path, built: int | None = None) -> list[Entry]:
    """What one system's zip holds: its Start file and the read-me at the top, everything else in Tool files.

    ``built`` is when the version was made (``built_time``), written as ``BUILT_FILE``.
    """
    spec = SYSTEMS[system]
    by_name = {entry.name: entry for entry in files}
    if spec["start"] not in by_name:
        raise SystemExit(f"{spec['start']} is not in the files: nothing was built.")
    start = with_newlines(by_name[spec["start"]].data, spec["newline"])
    entries = [Entry(spec["start"], start, executable=True),
               Entry("Read me first.txt", READ_ME[system].replace("\n", spec["newline"]).encode("utf-8"))]
    for entry in files:
        if entry.name == spec["other"] or entry.name.startswith(RESULTS_FOLDER):
            continue                        # September's results are sent once, in the handover folder
        data = start if entry.name == spec["start"] else entry.data
        executable = entry.executable or entry.name == spec["start"]
        entries.append(Entry(f"{TOOL_FOLDER}/{entry.name}", data, executable))
    for name in spec["uv"]:
        *_, target = UV_DOWNLOADS[name]
        entries.append(Entry(f"{TOOL_FOLDER}/{target}", fetch_uv(name, cache), executable=True))
    url = UV_RELEASE.format(version=UV_VERSION, file="")
    notice = UV_NOTICE.format(version=UV_VERSION, url=url).replace("\n", spec["newline"])
    entries.append(Entry(f"{TOOL_FOLDER}/uv/NOTICE.txt", notice.encode("utf-8")))
    when = built_time(files) if built is None else built
    entries.append(Entry(f"{TOOL_FOLDER}/{BUILT_FILE}", f"{when}{spec['newline']}".encode("ascii")))
    return entries


def write_zip(path: Path, entries: list[Entry], stamp: tuple = FOLDER_STAMP) -> None:
    """Write a zip whose files keep their permissions on a Mac (the Start file and uv must stay runnable).

    Every file is dated ``stamp`` (``zip_stamp``), so the same entries always make the same bytes.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".partial")
    with zipfile.ZipFile(temporary, "w") as archive:          # each entry says how it is compressed
        for entry in entries:
            info = zipfile.ZipInfo(entry.name, date_time=stamp)
            info.create_system = 3                                  # Unix, so the permissions below are read
            mode = 0o755 if entry.executable else 0o644
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, entry.data)
    temporary.replace(path)


def results_folder_name(month_folder: str) -> str:
    """``September_2026_Lakeshore`` -> ``September 2026 results``."""
    parts = month_folder.split("_")
    if len(parts) >= 2 and parts[1].isdigit():
        return f"{parts[0]} {parts[1]} results"
    return month_folder.replace("_", " ") + " results"


def _results(files: list[Entry]) -> list[tuple[str, Entry]]:
    """The month's results to send, by their path in the handover folder: the commit's own files, minus the cover note."""
    sent = []
    for entry in files:
        if not entry.name.startswith(RESULTS_FOLDER):
            continue
        month, *rest = entry.name[len(RESULTS_FOLDER):].split("/")
        if rest and not Path(rest[-1]).name.startswith(NOT_SENT) and not is_system_file(rest[-1]):
            sent.append(((Path(results_folder_name(month)) / Path(*rest)).as_posix(), entry))
    return sent


def handover_names(results: list[tuple[str, Entry]]) -> set[str]:
    """Every file this build puts in the handover folder, by its path in it, given the month's results (``_results``)."""
    return ({pdf for _, pdf in HANDOVER_DOCUMENTS} | {path for path, _ in results}
            | {spec["zip"] for spec in SYSTEMS.values()} | {"Source code.zip"})


def _made_before(out: Path) -> set[str]:
    """The files an earlier build put in the handover folder (kept beside it, never inside it)."""
    try:
        return {line for line in (out / MADE).read_text(encoding="utf-8").splitlines() if line}
    except OSError:
        return set()


def _files_in(folder: Path) -> list[str]:
    """The files in a folder, by their path in it, sorted, leaving out those a computer makes by itself."""
    return sorted(name for name in (path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())
                  if not is_system_file(name))


def _not_ours(folder: Path, ours: set[str]) -> list[str]:
    if not folder.is_dir():
        return []
    return [name for name in _files_in(folder) if name not in ours]


def places(out: Path | None) -> tuple[Path, Path]:
    """Where the handover folder and its zip go, and where everything else a build makes goes.

    By default the handover sits at the top of the repository, the one thing there to open, and
    the rest is out of sight in ``.build/`` beside it (the same disk, so the finished folder is
    moved into place, never copied). Given ``--out``, both are that folder.
    """
    if out is not None:
        return out, out
    return REPO, REPO / BUILD_FOLDER


def start_handover(home: Path, work: Path, files: list[Entry]) -> Path:
    """The handover's PDFs and results, made in a folder of their own beside the real one, before anything else.

    Nothing in ``out`` is changed until every part is made and checked: a build that stops
    leaves the earlier folder and zip as they were. And a file someone put in the folder, which
    no build made, stops the build: it is never deleted, nor carried over.
    """
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import mdpdf
    except ImportError as error:
        raise SystemExit(f"Making the handover's PDFs needs the tool's Python ({error}). Run "
                         "`uv run --no-sync python tools/package.py`, or build one zip with --system.") from error
    folder = home / HANDOVER
    results = _results(files)
    strangers = _not_ours(folder, _made_before(work) | handover_names(results))
    if strangers:
        raise SystemExit(f"{folder} holds files this build did not make: " + ", ".join(strangers)
                         + ". Move them out of the folder, then build again. Nothing was changed.")
    by_name = {entry.name: entry for entry in files}
    if not results:
        raise SystemExit(f"There is nothing in {RESULTS_FOLDER} to send as the month's results. Nothing was changed.")
    work.mkdir(parents=True, exist_ok=True)
    staging = work / f".{HANDOVER}.partial-{os.getpid()}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    try:
        for document, pdf_name in HANDOVER_DOCUMENTS:
            if document not in by_name:
                raise SystemExit(f"{document} is not in the files. Nothing was changed.")
            try:
                mdpdf.make_pdf(by_name[document].data.decode("utf-8"), document, staging / pdf_name)
            except mdpdf.CannotRender as error:
                raise SystemExit(f"The handover was not built. {error} Nothing was changed.") from error
        for path, entry in results:
            target = staging / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(entry.data)                   # copied as committed, never re-made
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return staging


def finish_handover(home: Path, work: Path, staging: Path, system_zips: dict[str, Path],
                    source_zip: Path, stamp: tuple = FOLDER_STAMP) -> list[Path]:
    """Add the zips, make the handover zip, then put the folder and the zip in place of the earlier ones."""
    folder, handover_zip = home / HANDOVER, home / f"{HANDOVER}.zip"
    partial_zip = work / f".{HANDOVER}.zip.partial-{os.getpid()}"
    try:
        for path in system_zips.values():
            shutil.copyfile(path, staging / path.name)
        shutil.copyfile(source_zip, staging / "Source code.zip")
        made = _files_in(staging)
        write_zip(partial_zip, [Entry(name, (staging / name).read_bytes()) for name in made], stamp)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        partial_zip.unlink(missing_ok=True)
        raise
    made_before = _made_before(work)           # read before this build's list replaces it
    earlier = work / f".{HANDOVER}.earlier-{os.getpid()}"
    if folder.exists():
        os.replace(folder, earlier)
    os.replace(staging, folder)
    os.replace(partial_zip, handover_zip)
    (work / MADE).write_text("\n".join(made) + "\n", encoding="utf-8")
    if earlier.exists():
        strangers = _not_ours(earlier, made_before | set(made))
        if strangers:                  # put there while this build ran: kept, and said
            print(f"The earlier handover folder is kept at {earlier}, because it holds: {', '.join(strangers)}")
        else:
            shutil.rmtree(earlier)
    return [folder, handover_zip]


def build(out: Path | None = None, ref: str | None = None, source: Path | None = None, cache: Path | None = None,
          systems: list[str] | None = None, source_zip: bool = True, handover: bool | None = None) -> list[Path]:
    """Build the zips. With no system named (and not from a folder), the source zip and the handover folder too."""
    files = to_send(files_from_folder(source) if source else files_from_git(ref or "HEAD"))
    home, out = places(out)
    stamp, built = zip_stamp(files), built_time(files)
    cache = cache or out
    if handover is None:
        handover = systems is None and source_zip and not source
    out.mkdir(parents=True, exist_ok=True)
    staging = start_handover(home, out, files) if handover else None     # first: what most often stops a build
    made = []
    try:
        for system in (list(SYSTEMS) if handover else (systems or list(SYSTEMS))):
            entries = system_entries(system, files, cache, built)
            longest = max(entries, key=lambda e: len(e.name))
            if len(longest.name) > LONGEST_INSIDE:
                raise SystemExit(f"{longest.name} is {len(longest.name)} characters long; Windows cannot unzip a "
                                 f"path that long from a typical folder. Keep paths in the tool under {LONGEST_INSIDE}.")
            target = out / SYSTEMS[system]["zip"]
            write_zip(target, entries, stamp)
            made.append(target)
        if (source_zip and not source) or (handover and source):     # from the files to send, as the zips are
            target = out / SOURCE_ZIP
            write_zip(target, [Entry(SOURCE_PREFIX + entry.name, entry.data, entry.executable) for entry in files],
                      stamp)
            if not source:                  # from a folder, it is made only to go in the handover folder
                made.append(target)
    except BaseException:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        raise
    if staging is not None:
        system_zips = {system: out / SYSTEMS[system]["zip"] for system in SYSTEMS}
        made.extend(finish_handover(home, out, staging, system_zips, out / SOURCE_ZIP, stamp))
    return made


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ref", default="HEAD", help="The commit to build from (default: HEAD).")
    parser.add_argument("--source", type=Path, help="Build from this folder instead of a commit (no source zip).")
    parser.add_argument("--out", type=Path, default=None,
                        help="Put everything in this folder. Default: the handover folder and its zip at the top of "
                             "the repository, everything else in .build/.")
    parser.add_argument("--system", choices=list(SYSTEMS), action="append",
                        help="Only this system's zip (may be given twice), with a plain Python. Default: everything.")
    parser.add_argument("--handover", action="store_true",
                        help="With --source: build the handover folder too (it is built by default from a commit).")
    args = parser.parse_args(argv)
    made = build(args.out, ref=args.ref, source=args.source, systems=args.system,
                 source_zip=args.system is None, handover=True if args.handover else None)
    for path in made:
        size = sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) if path.is_dir() else path.stat().st_size
        print(f"{path}  ({size / 1_000_000:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
