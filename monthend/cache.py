"""Saved readings, so a file is only read once.

A reading is filed under the file's content hash plus the reader and its version. The same
bytes always give the same answer, which is what makes a re-run take seconds and return
identical results. Changing a reader's version (or passing ``refresh``) reads the file again.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import files
from .readers.words import Page, Word


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class ReadingCache:
    def __init__(self, folder: Path, refresh: bool = False):
        self.folder = folder
        self.refresh = refresh
        self.folder.mkdir(parents=True, exist_ok=True)

    def _path(self, sha: str, reader: str, version: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in f"{reader}.{version}")
        return self.folder / f"{sha[:32]}.{safe}.json"

    def get(self, sha: str, reader: str, version: str):
        """The saved reading, or None: none saved, or one that cannot be read (damaged), which is then read afresh."""
        if self.refresh:
            return None
        path = self._path(sha, reader, version)
        try:
            text = files.read_text(path)
            return json.loads(text) if text is not None else None
        except (OSError, ValueError):       # ValueError: not JSON, or not even text
            return None

    def get_pages(self, sha: str, reader: str, version: str) -> list[Page] | None:
        """A saved OCR reading as pages, or None when there is none or it is not in the shape the tool saves."""
        saved = self.get(sha, reader, version)
        if not isinstance(saved, list):
            return None
        try:
            return pages_from_json(saved)
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    def put(self, sha: str, reader: str, version: str, payload) -> None:
        files.write_text(self._path(sha, reader, version), json.dumps(payload, ensure_ascii=False, default=str))


def pages_to_json(pages: list[Page]) -> list[dict]:
    return [
        {
            "number": page.number, "width": page.width, "height": page.height, "turned": page.turned,
            "words": [[w.text, round(w.x0, 1), round(w.x1, 1), round(w.top, 1), round(w.bottom, 1), round(w.conf, 1), w.line]
                      for w in page.words],
        }
        for page in pages
    ]


def pages_from_json(payload: list[dict]) -> list[Page]:
    return [
        Page(
            number=item["number"], width=item["width"], height=item["height"], turned=item.get("turned", 0),
            words=[Word(text=w[0], x0=w[1], x1=w[2], top=w[3], bottom=w[4], conf=w[5], line=w[6] if len(w) > 6 else -1)
                   for w in item["words"]],
        )
        for item in payload
    ]
