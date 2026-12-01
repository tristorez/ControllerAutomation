"""Build the handover zips: one ready to run on a Mac, one on Windows, and the source as before.

    uv run python tools/package.py                  # from the commit checked out (HEAD)
    uv run python tools/package.py --ref main       # from another commit
    uv run python tools/package.py --source DIR     # from a folder, for trying a change before it is committed

They are written to ``scratch/`` (``--out`` to change it):

- ``Month-end tool for Mac.zip`` and ``Month-end tool for Windows.zip``. At the top: the one
  Start file for that system and a short read-me. Everything else is in ``Tool files``, with
  the uv that installs the rest. Both systems unzip into a folder named after the zip, so the
  zip has no folder of its own at the top (paths stay short enough for Windows).
- ``ControllerAutomation_handover.zip``: ``git archive --format=zip --prefix=ControllerAutomation/``,
  exactly as before, for anyone reading the code.

The files come from ``git archive``, so nothing uncommitted or ignored gets in. uv itself is
never in the repository: it is downloaded from its release on GitHub, once, and each download
must match the SHA-256 written below or the build stops.
"""

from __future__ import annotations

import argparse
import hashlib
import io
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

The full guide is in Tool files/docs/HANDOVER.md.
""",
    "windows": """Month-end tool

1. Unzip this first: right-click the zip and choose Extract All. Then double-click
   "Start month-end tool" in the folder that opens.
   If Windows says "Windows protected your PC", choose More info, then Run anyway.
2. The first start installs the tool, which takes a few minutes, then your browser opens on it.
3. From then on, start it from the Month-end tool icon on your desktop or in the Start menu.
   This folder can be deleted.

The full guide is in Tool files\\docs\\HANDOVER.md.
""",
}

UV_NOTICE = """uv {version}, the installer the month-end tool uses to install Python and its own parts.
Made by Astral, https://github.com/astral-sh/uv, under the MIT or Apache 2.0 licence (either):
https://github.com/astral-sh/uv/blob/{version}/LICENSE-MIT
https://github.com/astral-sh/uv/blob/{version}/LICENSE-APACHE
Downloaded unchanged from {url}
"""


class Entry:
    """One file for a zip: its path inside, its bytes, and whether it may be run."""

    def __init__(self, name: str, data: bytes, executable: bool = False):
        self.name = name
        self.data = data
        self.executable = executable


def files_from_git(ref: str) -> list[Entry]:
    done = subprocess.run(["git", "archive", "--format=tar", ref], cwd=REPO, capture_output=True, check=True)
    entries = []
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        for member in archive.getmembers():
            if member.isfile():
                data = archive.extractfile(member).read()
                entries.append(Entry(member.name, data, bool(member.mode & 0o111)))
    return entries


SKIPPED = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "workspace", "scratch", ".DS_Store", ".env"}


def files_from_folder(folder: Path) -> list[Entry]:
    entries = []
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        if not path.is_file() or any(part in SKIPPED for part in relative.parts):
            continue
        entries.append(Entry(relative.as_posix(), path.read_bytes(), bool(path.stat().st_mode & 0o111)))
    return entries


def fetch_uv(name: str, cache: Path) -> bytes:
    """The uv program for one system: downloaded once into the cache, and checked against its pinned hash."""
    release_file, expected, inside, _ = UV_DOWNLOADS[name]
    saved = cache / f"uv-{UV_VERSION}" / release_file
    if not saved.exists():
        saved.parent.mkdir(parents=True, exist_ok=True)
        url = UV_RELEASE.format(version=UV_VERSION, file=release_file)
        print(f"Downloading {url}")
        with urllib.request.urlopen(url, timeout=120) as reply:
            saved.write_bytes(reply.read())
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


def system_entries(system: str, files: list[Entry], cache: Path) -> list[Entry]:
    """What one system's zip holds: its Start file and the read-me at the top, everything else in Tool files."""
    spec = SYSTEMS[system]
    by_name = {entry.name: entry for entry in files}
    if spec["start"] not in by_name:
        raise SystemExit(f"{spec['start']} is not in the files: nothing was built.")
    start = with_newlines(by_name[spec["start"]].data, spec["newline"])
    entries = [Entry(spec["start"], start, executable=True),
               Entry("Read me first.txt", READ_ME[system].replace("\n", spec["newline"]).encode("utf-8"))]
    for entry in files:
        if entry.name == spec["other"]:
            continue
        data = start if entry.name == spec["start"] else entry.data
        executable = entry.executable or entry.name == spec["start"]
        entries.append(Entry(f"{TOOL_FOLDER}/{entry.name}", data, executable))
    for name in spec["uv"]:
        release_file, _, _, target = UV_DOWNLOADS[name]
        entries.append(Entry(f"{TOOL_FOLDER}/{target}", fetch_uv(name, cache), executable=True))
    url = UV_RELEASE.format(version=UV_VERSION, file="")
    notice = UV_NOTICE.format(version=UV_VERSION, url=url).replace("\n", spec["newline"])
    entries.append(Entry(f"{TOOL_FOLDER}/uv/NOTICE.txt", notice.encode("utf-8")))
    return entries


def write_zip(path: Path, entries: list[Entry]) -> None:
    """Write a zip whose files keep their permissions on a Mac (the Start file and uv must stay runnable)."""
    stamp = time.localtime()[:6]
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".partial")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for entry in entries:
            info = zipfile.ZipInfo(entry.name, date_time=stamp)
            info.create_system = 3                                  # Unix, so the permissions below are read
            mode = 0o755 if entry.executable else 0o644
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, entry.data)
    temporary.replace(path)


def build(out: Path, ref: str | None = None, source: Path | None = None, cache: Path | None = None,
          systems: list[str] | None = None, source_zip: bool = True) -> list[Path]:
    files = files_from_folder(source) if source else files_from_git(ref or "HEAD")
    cache = cache or out
    made = []
    for system in systems or list(SYSTEMS):
        entries = system_entries(system, files, cache)
        longest = max(entries, key=lambda e: len(e.name))
        if len(longest.name) > LONGEST_INSIDE:
            raise SystemExit(f"{longest.name} is {len(longest.name)} characters long; Windows cannot unzip a path "
                             f"that long from a typical folder. Keep paths in the tool under {LONGEST_INSIDE}.")
        target = out / SYSTEMS[system]["zip"]
        write_zip(target, entries)
        made.append(target)
    if source_zip and not source:
        target = out / SOURCE_ZIP
        subprocess.run(["git", "archive", "--format=zip", f"--prefix={SOURCE_PREFIX}", "-o", str(target),
                        ref or "HEAD"], cwd=REPO, check=True)
        made.append(target)
    return made


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ref", default="HEAD", help="The commit to build from (default: HEAD).")
    parser.add_argument("--source", type=Path, help="Build from this folder instead of a commit (no source zip).")
    parser.add_argument("--out", type=Path, default=REPO / "scratch", help="Where the zips go (default: scratch/).")
    parser.add_argument("--system", choices=list(SYSTEMS), action="append",
                        help="Only this system's zip (may be given twice). Default: both, and the source zip.")
    args = parser.parse_args(argv)
    made = build(args.out, ref=args.ref, source=args.source, systems=args.system,
                 source_zip=args.system is None)
    for path in made:
        print(f"{path}  ({path.stat().st_size / 1_000_000:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
