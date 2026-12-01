"""Writing and reading the tool's own files on a computer where something else may be looking at them.

Windows refuses to replace a file that another program, or another part of this one, has
open at that instant: the screen reading a run's progress once a second, a virus scanner,
a folder synced to OneDrive. macOS and Linux do not. Left alone, one glance at the wrong
moment fails the write, and with it the month's run.

So a file is put in place by trying again for a few seconds before giving up, and read the
same way. Nothing here changes what is written: a file is still written whole to a
temporary name beside it and then moved into place, so a reader never sees half of one.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

TRIES = 80          # about four seconds in all
PAUSE = 0.05


def _retrying(action, tries: int | None = None, pause: float | None = None):
    """``action()``, tried again while Windows refuses it (a ``PermissionError``), up to ``tries`` times in all."""
    tries, pause = tries or TRIES, PAUSE if pause is None else pause
    for attempt in range(tries):
        try:
            return action()
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(pause)


def put_in_place(temporary: Path, path: Path, tries: int | None = None, pause: float | None = None) -> None:
    """Move ``temporary`` over ``path`` in one step, waiting out a moment when Windows will not allow it."""
    _retrying(lambda: os.replace(temporary, path), tries, pause)


def _temporary(path: Path) -> Path:
    """A name beside ``path`` for writing it, used by this writer alone.

    Two writers of the same file at once (the same month processed in two tabs) must not share
    one: the second would overwrite the first's half-written file, or find it gone.
    """
    return path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")


def _write(path: Path, write) -> None:
    """Write ``path`` whole through a temporary file of its own, or leave it as it was."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary(path)
    try:
        write(temporary)
        put_in_place(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def write_text(path: Path, text: str) -> None:
    """Write the whole of ``text`` to ``path``, or leave ``path`` as it was."""
    _write(path, lambda temporary: temporary.write_text(text, encoding="utf-8"))


def write_bytes(path: Path, data: bytes) -> None:
    """Write the whole of ``data`` to ``path``, or leave ``path`` as it was."""
    _write(path, lambda temporary: temporary.write_bytes(data))


def _read(path: Path, read, tries: int | None, pause: float | None):
    """``read(path)``, or None if there is no such file. Waits out a moment when it is being replaced."""
    try:
        return _retrying(lambda: read(path), tries, pause)
    except FileNotFoundError:
        return None


def read_text(path: Path, tries: int | None = None, pause: float | None = None) -> str | None:
    """The file's text, or None if there is no such file. Waits out a moment when it is being replaced."""
    return _read(path, lambda file: file.read_text(encoding="utf-8"), tries, pause)


def read_bytes(path: Path, tries: int | None = None, pause: float | None = None) -> bytes | None:
    """The file's bytes, or None if there is no such file. Waits out a moment when it is being replaced."""
    return _read(path, lambda file: file.read_bytes(), tries, pause)
