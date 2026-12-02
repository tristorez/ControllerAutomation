"""The zips handed over: the same commit always makes the same zip, and a uv download that was cut
short is never kept to stop the next build.

Everything is built in temporary folders, with stand-in uv downloads: nothing is fetched.
"""

from __future__ import annotations

import errno
import hashlib
import io
import os
import pathlib
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

import pytest

import monthend

REPO = Path(monthend.__file__).resolve().parent.parent           # the tool's folder the tests run against
sys.path.insert(0, str(REPO / "tools"))
import package  # noqa: E402


def stand_in_uv(tmp_path, monkeypatch) -> tuple[Path, dict[str, bytes]]:
    """uv release files laid out as the real ones, pinned to their own hashes; returns the cache and the files."""
    cache = tmp_path / "cache"
    folder = cache / f"uv-{package.UV_VERSION}"
    folder.mkdir(parents=True)
    pinned, release = {}, {}
    for name, (release_file, _, inside, target) in package.UV_DOWNLOADS.items():
        program = f"uv for {name}".encode()
        buffer = io.BytesIO()
        if release_file.endswith(".zip"):
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr(inside, program)
        else:
            with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
                info = tarfile.TarInfo(inside)
                info.size = len(program)
                archive.addfile(info, io.BytesIO(program))
        release[release_file] = buffer.getvalue()
        (folder / release_file).write_bytes(release[release_file])
        pinned[name] = (release_file, hashlib.sha256(release[release_file]).hexdigest(), inside, target)
    monkeypatch.setattr(package, "UV_DOWNLOADS", pinned)
    return cache, release


def a_small_tool(folder: Path) -> Path:
    folder.mkdir(parents=True)
    (folder / "Start month-end tool.command").write_text("#!/bin/bash\necho start\n")
    (folder / "Start month-end tool.cmd").write_text("@echo off\r\necho start\r\n")
    (folder / "pyproject.toml").write_text("[project]\nname = 'monthend'\n")
    return folder


def a_commit(tmp_path, monkeypatch) -> Path:
    """A small repository with one commit, made 2026-11-30 15:04:06 UTC, that the build is made from."""
    repository = a_small_tool(tmp_path / "repository")
    quiet = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                 GIT_AUTHOR_DATE="2026-11-30T15:04:06+00:00", GIT_COMMITTER_DATE="2026-11-30T15:04:06+00:00")
    for command in (["init", "-q"], ["add", "-A"],
                    ["-c", "user.name=Build", "-c", "user.email=build@example.com", "-c", "commit.gpgsign=false",
                     "commit", "-q", "-m", "A release"]):
        subprocess.run(["git", *command], cwd=repository, env=quiet, check=True, capture_output=True)
    monkeypatch.setattr(package, "REPO", repository)
    return repository


def test_building_the_same_commit_twice_gives_the_same_zip(tmp_path, monkeypatch):
    """A rebuilt release zip can be checked against the one that was tested, byte for byte."""
    cache, _ = stand_in_uv(tmp_path, monkeypatch)
    a_commit(tmp_path, monkeypatch)
    first = package.build(tmp_path / "one", ref="HEAD", cache=cache, systems=["mac"], source_zip=False)[0]
    time.sleep(2.1)                                  # a zip's clock counts in steps of two seconds
    second = package.build(tmp_path / "two", ref="HEAD", cache=cache, systems=["mac"], source_zip=False)[0]
    assert first.read_bytes() == second.read_bytes()


def test_a_zip_built_from_a_commit_is_dated_at_the_commit(tmp_path, monkeypatch):
    cache, _ = stand_in_uv(tmp_path, monkeypatch)
    a_commit(tmp_path, monkeypatch)
    made = package.build(tmp_path / "out", ref="HEAD", cache=cache, systems=["mac"], source_zip=False)
    with zipfile.ZipFile(made[0]) as archive:
        assert {info.date_time for info in archive.infolist()} == {(2026, 11, 30, 15, 4, 6)}


def test_a_uv_download_cut_short_is_not_kept_to_stop_the_next_build(tmp_path, monkeypatch):
    """The disk filled while the download was being saved: the next build downloads it again and goes on."""
    cache, release = stand_in_uv(tmp_path, monkeypatch)
    release_file = package.UV_DOWNLOADS["windows"][0]
    (cache / f"uv-{package.UV_VERSION}" / release_file).unlink()      # not downloaded yet

    class Reply(io.BytesIO):
        pass

    monkeypatch.setattr(package.urllib.request, "urlopen", lambda url, timeout=None: Reply(release[release_file]))
    real_write = pathlib.Path.write_bytes

    def disk_fills(self, data):
        if cache in self.parents:
            real_write(self, data[: len(data) // 2])
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_write(self, data)

    monkeypatch.setattr(pathlib.Path, "write_bytes", disk_fills)
    with pytest.raises(OSError):
        package.fetch_uv("windows", cache)
    monkeypatch.setattr(pathlib.Path, "write_bytes", real_write)
    assert not list((cache / f"uv-{package.UV_VERSION}").glob(f"{release_file}*")), "half a download was kept"
    assert package.fetch_uv("windows", cache) == b"uv for windows"
