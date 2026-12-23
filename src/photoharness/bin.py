# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""Deleting, in two steps.

Delete moves files into a "photoharness deleted" folder on the same drive, where they can be put back.
Only "Delete for good" removes them. This doesn't lean on the Windows Recycle Bin, because Windows skips
the bin without a word on many USB sticks and network drives.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .db import DB
from .organize import file_sha

FOLDER = "photoharness deleted"


def _bin_for(file: Path) -> Path:
    """The highest folder on the same drive that we may write to."""
    dev = file.stat().st_dev
    for top in reversed(file.parents):
        try:
            if top.stat().st_dev != dev:
                continue
            spot = top / FOLDER
            spot.mkdir(exist_ok=True)
            if spot.stat().st_dev == dev and os.access(spot, os.W_OK):
                return spot
        except OSError:
            continue
    raise OSError("There's nowhere on this drive to move it. The drive may be read-only.")


def _free(path: Path) -> Path:
    n, out = 1, path
    while out.exists():
        out = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return out


def targets(db: DB, sha: str) -> tuple[list[dict], list[str]]:
    """The files that would move, and the copies inside zips that can't."""
    files, zips = [], []
    for c in db.q("SELECT * FROM copies WHERE sha=?", (sha,)):
        loc = json.loads(c["loc"])
        if len(loc) > 1:
            zips.append(" > ".join(loc))
        else:
            files.append({"src": loc[0], "copy": dict(c), "dest": None, "rel": None})
    known = {os.path.normcase(f["src"]) for f in files}
    for p in db.q("SELECT dest,rel FROM placed WHERE sha=?", (sha,)):
        src = str(Path(p["dest"]) / p["rel"])
        if os.path.normcase(src) not in known:
            files.append({"src": src, "copy": None, "dest": p["dest"], "rel": p["rel"]})
    return files, zips


def preview(db: DB, shas: list[str]) -> dict:
    files = zips = size = 0
    for s in shas:
        f, z = targets(db, s)
        f = [x for x in f if os.path.exists(x["src"])]
        files += len(f)
        zips += len(z)
        size += len(f) * (db.one("SELECT size FROM photos WHERE sha=?", (s,)) or 0)
    return {"photos": len(shas), "files": files, "zips": zips, "bytes": size}


def delete(db: DB, shas: list[str], progress=lambda done, total, now: None, stopped=lambda: False) -> dict:
    batch = 1 + max(db.one("SELECT coalesce(max(batch),0) FROM deleted"), db.one("SELECT coalesce(max(batch),0) FROM moved"))
    stamp = time.strftime("%Y-%m-%d %H%M%S")
    out = {"batch": batch, "photos": 0, "files": 0, "zips": 0, "back": 0, "failed": []}
    going = set(shas)
    for i, sha in enumerate(dict.fromkeys(shas)):
        if stopped():
            break
        files, zips = targets(db, sha)
        bad = False
        for f in files:
            src = Path(f["src"])
            progress(i, len(going), str(src))
            try:
                if not src.is_file():
                    if src.parent.is_dir():      # already gone
                        _unlist(db, f, sha)
                        continue
                    raise OSError("Its drive or folder isn't connected.")
                if file_sha(src) != sha:
                    raise OSError("It has changed since the search, so it was left alone. Search again.")
                _move(db, src, f, sha, batch, stamp)
                out["files"] += 1
            except OSError as e:
                bad = True
                out["failed"].append({"name": str(src), "reason": e.strerror or str(e)})
        if bad:
            continue
        with db.tx() as c:
            c.execute("INSERT OR REPLACE INTO deleted VALUES(?,?)", (sha, batch))
            for d in c.execute("SELECT sha FROM dropped WHERE keeper=?", (sha,)).fetchall():
                c.execute("DELETE FROM dropped WHERE sha=?", (d[0],))  # its look-alikes were set aside in its favor
                out["back"] += d[0] not in going
        out["photos"] += 1
        out["zips"] += len(zips)
    return out


def _unlist(db: DB, f: dict, sha: str) -> None:
    with db.tx() as c:
        if f["copy"]:
            c.execute("DELETE FROM copies WHERE id=?", (f["copy"]["id"],))
            c.execute("DELETE FROM scanned WHERE file=?", (f["src"],))
        else:
            c.execute("DELETE FROM placed WHERE sha=? AND dest=?", (sha, f["dest"]))


def _move(db: DB, src: Path, f: dict, sha: str, batch: int, stamp: str) -> None:
    st = src.stat()
    spot = _bin_for(src) / stamp
    inside = spot / src.parent.relative_to(src.anchor)  # keeps the old folder names, so you can see where it came from
    now = _free((inside if len(str(inside)) + len(src.name) < 235 else spot) / src.name)
    now.parent.mkdir(parents=True, exist_ok=True)
    with db.tx() as c:  # written down first, so a crash in between can't lose track of the file
        row = c.execute("INSERT INTO moved(sha,batch,src,now,size,mtime,copy,dest,rel) VALUES(?,?,?,?,?,?,?,?,?)",
                        (sha, batch, str(src), str(now), st.st_size, st.st_mtime, json.dumps(f["copy"]), f["dest"], f["rel"])).lastrowid
    try:
        os.rename(src, now)
    except OSError:
        with db.tx() as c:
            c.execute("DELETE FROM moved WHERE id=?", (row,))
        raise
    _unlist(db, f, sha)


def put_back(db: DB, shas: list[str]) -> dict:
    out = {"files": 0, "failed": []}
    for sha in shas:
        for m in db.q("SELECT * FROM moved WHERE sha=?", (sha,)):
            now, src = Path(m["now"]), Path(m["src"])
            try:
                if now.exists():
                    src.parent.mkdir(parents=True, exist_ok=True)
                    src = _free(src)
                    os.rename(now, src)
                    _prune(now.parent)
                elif not src.exists():
                    raise OSError(f"It isn't in the \"{FOLDER}\" folder. Its drive may not be connected.")
            except OSError as e:
                out["failed"].append({"name": m["src"], "reason": e.strerror or str(e)})
                continue
            with db.tx() as c:
                k = json.loads(m["copy"])
                if k:
                    c.execute("INSERT OR REPLACE INTO copies(sha,file,loc,name,scope,mtime) VALUES(?,?,?,?,?,?)",
                              (sha, str(src), json.dumps([str(src)]), src.name, k["scope"], k["mtime"]))
                    c.execute("INSERT OR REPLACE INTO scanned VALUES(?,?,?,?,?)", (str(src), m["size"], m["mtime"], "photo", int(db.get("run", "0"))))
                elif m["dest"]:
                    c.execute("INSERT OR REPLACE INTO placed VALUES(?,?,?)", (sha, m["dest"], src.relative_to(m["dest"]).as_posix()))
                c.execute("DELETE FROM moved WHERE id=?", (m["id"],))
            out["files"] += 1
        if not db.one("SELECT 1 FROM moved WHERE sha=?", (sha,)):
            with db.tx() as c:
                c.execute("DELETE FROM deleted WHERE sha=?", (sha,))
    return out


def _prune(folder: Path) -> None:
    """Removes folders this left empty, never climbing out of our own folder."""
    while FOLDER in folder.parts:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def empty(db: DB, progress=lambda done, total, now: None, stopped=lambda: False) -> dict:
    """The only place in photoharness that removes a photo for good, and only from our own folder."""
    out = {"files": 0, "bytes": 0, "failed": []}
    rows = db.q("SELECT * FROM moved")
    for i, m in enumerate(rows):
        if stopped():
            break
        now = Path(m["now"])
        progress(i, len(rows), str(now))
        try:
            if FOLDER not in now.parts[:-1]:
                raise OSError("It isn't in the deleted folder, so it was left alone.")
            if now.exists():
                now.unlink()
                out["files"] += 1
                out["bytes"] += m["size"]
                _prune(now.parent)
            elif not Path(m["now"].split(FOLDER)[0]).exists():
                raise OSError("Its drive isn't connected.")
        except OSError as e:
            out["failed"].append({"name": m["src"], "reason": e.strerror or str(e)})
            continue
        with db.tx() as c:
            c.execute("DELETE FROM moved WHERE id=?", (m["id"],))
    return out
