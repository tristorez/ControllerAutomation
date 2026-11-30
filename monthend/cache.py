"""Saved readings, so a file is only read once.

A reading is filed under the file's content hash plus the reader and its version. The same
bytes always give the same answer, which is what makes a re-run take seconds and return
identical results. Changing a reader's version (or passing ``refresh``) reads the file again.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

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
        if self.refresh:
            return None
        path = self._path(sha, reader, version)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def put(self, sha: str, reader: str, version: str, payload) -> None:
        path = self._path(sha, reader, version)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
        temporary.replace(path)


def pages_to_json(pages: list[Page]) -> list[dict]:
    return [
        {
            "number": page.number, "width": page.width, "height": page.height,
            "words": [[w.text, round(w.x0, 1), round(w.x1, 1), round(w.top, 1), round(w.bottom, 1), round(w.conf, 1), w.line]
                      for w in page.words],
        }
        for page in pages
    ]


def pages_from_json(payload: list[dict]) -> list[Page]:
    return [
        Page(
            number=item["number"], width=item["width"], height=item["height"],
            words=[Word(text=w[0], x0=w[1], x1=w[2], top=w[3], bottom=w[4], conf=w[5], line=w[6] if len(w) > 6 else -1)
                   for w in item["words"]],
        )
        for item in payload
    ]
