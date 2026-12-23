# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""Looking inside zip and tar files, including zips inside zips, without unpacking them to disk."""
from __future__ import annotations

import shutil
import tarfile
import tempfile
import time
import zipfile
from contextlib import contextmanager

READABLE = (".zip", ".tar", ".tgz", ".tar.gz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")
UNREADABLE = (".7z", ".rar")
MAX_DEPTH = 4
MAX_PHOTO = 1 << 30        # no single photo is over 1 GB
MAX_NESTED = 100 << 30
BOMB_RATIO = 500


class Problem(Exception):
    """Something the person should hear about, in plain words."""


def is_archive(name: str) -> bool:
    return name.lower().endswith(READABLE)


def _zip_time(info: zipfile.ZipInfo) -> float:
    try:
        return time.mktime((*info.date_time, 0, 0, -1))
    except (OverflowError, ValueError):
        return 0.0


@contextmanager
def opened(f, name: str):
    """Gives (members, open): members is a list of (name, size, mtime, problem or None)."""
    if name.lower().endswith(".zip"):
        with zipfile.ZipFile(f) as z:
            infos = {}
            for i in z.infolist():
                if not i.is_dir():
                    infos[i.filename] = i
            rows = []
            for i in infos.values():
                bad = None
                if i.flag_bits & 1:
                    bad = "It's password protected. Unzip it yourself, then scan the folder."
                elif i.file_size > (64 << 20) and i.file_size > BOMB_RATIO * max(i.compress_size, 1):
                    bad = "It unpacks to a suspicious size, so it was left alone."
                rows.append((i.filename, i.file_size, _zip_time(i), bad))
            yield rows, lambda n: z.open(infos[n])
    else:
        with tarfile.open(fileobj=f, mode="r:*") as t:
            infos = {i.name: i for i in t if i.isfile()}
            yield [(i.name, i.size, float(i.mtime), None) for i in infos.values()], lambda n: t.extractfile(infos[n])


@contextmanager
def nested(src):
    """A zip inside a zip has to be seekable, so it goes through a temporary file."""
    with tempfile.SpooledTemporaryFile(max_size=64 << 20) as tmp:
        shutil.copyfileobj(src, tmp, 1 << 20)
        tmp.seek(0)
        yield tmp


@contextmanager
def open_loc(loc: list[str]):
    """Opens a photo wherever it lives: [file] or [file, name in zip, name in inner zip...]."""
    with open(loc[0], "rb") as f:
        with _descend(f, loc[0], loc[1:]) as g:
            yield g


@contextmanager
def _descend(f, name: str, rest: list[str]):
    if not rest:
        yield f
        return
    with opened(f, name) as (_, op):
        with op(rest[0]) as member:
            if len(rest) == 1:
                yield member
            else:
                with nested(member) as tmp, _descend(tmp, rest[0], rest[1:]) as g:
                    yield g
