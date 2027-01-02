# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""Copying the keepers into year/month/day. Copies, checks each copy, and never overwrites."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from .archives import open_loc
from .db import DB
from .kinds import FOLDERS
from .similar import LIVE

UNDATED, BROKEN = "Undated", "Could not open"
REPORT = "photoharness report.csv"


def main_only(db: DB) -> str:
    """Which pictures count as the photo library, as a condition on photos p."""
    return "1" if db.get("others", "apart") == "mix" else "coalesce(p.kind,'photo')='photo'"


def folder_for(date: str, status: str, kind: str = "photo") -> str:
    if status == "unreadable":
        return BROKEN
    if kind in FOLDERS:
        return f"{FOLDERS[kind]}/{folder_for(date, status)}"
    return f"{date[:4]}/{date[5:7]}/{date[8:10]}" if date else UNDATED


def safe_name(name: str) -> str:
    """A name that Windows, macOS and Linux all accept."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip()
    stem, ext = os.path.splitext(name)
    stem = stem.rstrip(". ")[:120] or "photo"
    if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", stem):
        stem = "_" + stem
    return stem + ext


def file_sha(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def plan(db: DB, dest: str) -> dict:
    """What copying would do, without doing it."""
    base = Path(dest)
    placed = {r["sha"]: r["rel"] for r in db.q("SELECT sha,rel FROM placed WHERE dest=?", (str(base),))}
    todo, already, taken = [], 0, set()
    others = db.get("others", "apart")
    cond = main_only(db) if others == "out" else "1"
    rows = db.q(f"SELECT sha,size,date,status,name,coalesce(kind,'photo') kind FROM photos p WHERE {LIVE} AND {cond} ORDER BY date,name,sha")
    left_out = db.one(f"SELECT count(*) FROM photos p WHERE {LIVE} AND NOT ({cond})")
    for r in rows:
        rel = placed.get(r["sha"])
        if rel:
            try:
                if (base / rel).stat().st_size == r["size"]:
                    already += 1
                    taken.add(rel.casefold())
                    continue
            except OSError:
                pass
        todo.append(r)
    jobs = []
    for r in todo:
        folder, name = folder_for(r["date"] or "", r["status"], "photo" if others == "mix" else r["kind"]), safe_name(r["name"])
        rel = f"{folder}/{name}"
        if rel.casefold() in taken:
            stem, ext = os.path.splitext(name)
            rel = f"{folder}/{stem}_{r['sha'][:8]}{ext}"
        taken.add(rel.casefold())
        jobs.append((r["sha"], r["size"], rel))
    here = base
    while not here.exists() and here.parent != here:
        here = here.parent
    size = sum(j[1] for j in jobs)
    leftover = sum(1 for r in db.q("SELECT sha,rel FROM placed WHERE dest=? AND sha IN (SELECT sha FROM dropped) AND sha NOT IN (SELECT sha FROM deleted)", (str(base),))
                   if (base / r["rel"]).exists())
    return {"jobs": jobs, "count": len(jobs), "bytes": size, "already": already, "leftover": leftover, "left_out": left_out,
            "free": shutil.disk_usage(here).free, "folders": len({os.path.dirname(j[2]) for j in jobs})}


EXAMPLE = "D:\\Photos" if os.name == "nt" else str(Path.home() / "Photos")


def check_dest(dest: str) -> str:
    if not dest or not os.path.isabs(dest):
        raise ValueError(f"Choose a full folder path, such as {EXAMPLE}.")
    p = Path(os.path.abspath(dest))
    if p.parent == p:
        raise ValueError("Choose a folder on that drive, not the whole drive.")
    if p.exists() and not p.is_dir():
        raise ValueError("That's a file, not a folder.")
    return str(p)


def copy_one(db: DB, base: Path, sha: str, rel: str) -> str:
    """Tries every known copy of the photo until one arrives intact. Returns where it landed."""
    target = base / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if file_sha(target) == sha:
            return rel
        stem, ext = os.path.splitext(rel)
        rel = f"{stem}_{sha[:8]}{ext}" if not stem.endswith("_" + sha[:8]) else f"{stem}_{sha[8:24]}{ext}"
        target = base / rel
        if target.exists():
            if file_sha(target) == sha:
                return rel
            raise OSError(f"Another file is already at {target}.")
    part = target.with_name(target.name + ".part")
    last = "No copy of it could be found."
    best = db.one("SELECT best FROM photos WHERE sha=?", (sha,))
    for c in sorted(db.q("SELECT id,loc,mtime FROM copies WHERE sha=?", (sha,)), key=lambda c: (c["id"] != best, c["loc"].count('", "'))):
        try:
            h = hashlib.sha256()
            with open_loc(json.loads(c["loc"])) as src, open(part, "wb") as out:
                while chunk := src.read(1 << 20):
                    h.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            if h.hexdigest() != sha or file_sha(part) != sha:
                last = "The original changed since the scan. Scan again."
                continue
            if c["mtime"] and c["mtime"] > 0:
                try:
                    os.utime(part, (c["mtime"], c["mtime"]))
                except OSError:
                    pass
            os.rename(part, target)
            return rel
        except Exception as e:  # noqa: BLE001 - a bad zip here must not stop the other photos
            last = getattr(e, "strerror", None) or str(e) or type(e).__name__
        finally:
            part.unlink(missing_ok=True)
    raise OSError(last)


def copy_all(db: DB, dest: str, progress=lambda done, total, now: None, stopped=lambda: False) -> dict:
    dest = check_dest(dest)
    p = plan(db, dest)
    if p["bytes"] * 1.01 > p["free"]:
        raise ValueError("There isn't enough free space at that location.")
    base, done, failed = Path(dest), 0, []
    base.mkdir(parents=True, exist_ok=True)
    for i, (sha, _, rel) in enumerate(p["jobs"]):
        if stopped():
            break
        progress(i, p["count"], rel)
        try:
            rel = copy_one(db, base, sha, rel)
        except OSError as e:
            failed.append({"name": rel, "reason": str(e)})
            if shutil.disk_usage(base).free < 20 << 20:
                raise ValueError("The destination is full. What was copied so far is safe.") from None
            continue
        with db.tx() as c:
            c.execute("INSERT OR REPLACE INTO placed VALUES(?,?,?)", (sha, dest, rel))
        done += 1
    write_report(db, base)
    return {"copied": done, "failed": failed, "already": p["already"], "stopped": done + len(failed) < p["count"]}


def write_report(db: DB, base: Path) -> None:
    """One line per original, saying where it ended up."""
    placed = {r["sha"]: r["rel"] for r in db.q("SELECT sha,rel FROM placed WHERE dest=?", (str(base),))}
    dropped = {r["sha"]: r["keeper"] for r in db.q("SELECT sha,keeper FROM dropped")}
    gone = {r["sha"] for r in db.q("SELECT sha FROM deleted")}
    dates = {r["sha"]: r for r in db.q("SELECT sha,date,date_src FROM photos")}
    tmp = base / (REPORT + ".part")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["original", "result", "copied to", "date", "date from", "sha256"])
        for c in db.q("SELECT sha,loc FROM copies ORDER BY loc"):
            s = c["sha"]
            if s in gone:
                res, to = "deleted by you", ""
            elif s in dropped:
                keeper = dropped[s]
                while keeper in dropped:
                    keeper = dropped[keeper]
                res, to = "set aside by you", placed.get(keeper, "")
            else:
                res, to = ("copied", placed[s]) if s in placed else ("not copied yet", "")
            w.writerow([" > ".join(json.loads(c["loc"])), res, to, dates[s]["date"], dates[s]["date_src"], s])
    try:
        os.replace(tmp, base / REPORT)
    except OSError:  # open in Excel, most likely
        tmp.unlink(missing_ok=True)

