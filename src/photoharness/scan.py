# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""Finding every photo in the places you chose. Only ever reads."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tarfile
import threading
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import archives, photo
from .db import DB

MIN_PX = 256
SKIP_ANYWHERE = {
    # Windows, also when it's inside an old drive's backup
    "system volume information", "program files", "program files (x86)", "program files (arm)", "programdata", "appdata",
    "application data", "local settings", "temporary internet files", "windowsapps", "winsxs", "system32", "syswow64",
    "msocache", "perflogs", "config.msi",
    # programs, games and code
    "node_modules", "__pycache__", "site-packages", "dist-packages", "steamapps",
    # leftovers
    "__macosx", "lost+found", "photoharness deleted"}
SKIP_AT_TOP = {"recovery", "onedrivetemp", "intel", "amd", "nvidia", "esd"}
SKIP_AT_ROOT = {"proc", "sys", "dev", "run", "usr", "lib", "lib64", "bin", "sbin", "boot", "snap", "etc", "var", "system",
                "library", "applications", "private", "opt"}  # Linux and macOS, only directly under /
HIDDEN_SYSTEM = 0x2 | 0x4
IN_APPLE_LIBRARY = {"resources", "private", "database", "scopes", "external", "internal"}
CLOUD_ONLY = 0x400000 | 0x40000 | 0x1000  # Windows: opening the file would download it


class Stopped(Exception):
    pass


def norm(p) -> str:
    return os.path.normcase(os.path.abspath(p))


def under(path: str, folder: str) -> bool:
    path, folder = norm(path), norm(folder).rstrip("\\/")
    return path == folder or path.startswith(folder + os.sep) or not folder


def is_top(path: str) -> bool:
    """The root of a drive, wherever Linux or macOS opened it, including Windows drives seen from WSL (/mnt/c)."""
    p = Path(path)
    return p.parent == p or os.path.ismount(p) or bool(re.fullmatch(r"/mnt/[a-z]", str(p)))


# --- Google Takeout keeps the real date in a small .json beside each photo ---------------------

def photo_key(name: str) -> str:
    stem, ext = os.path.splitext(name.lower())
    m = re.search(r"\(\d+\)$", stem)
    n = m.group() if m else ""
    stem = re.sub(r"-edited$", "", stem[: len(stem) - len(n)])
    return stem[:46] + n + ext


def sidecar_key(filename: str, title: str) -> str:
    m = re.search(r"(\(\d+\))\.json$", filename)
    stem, ext = os.path.splitext(title.lower())
    if not m:  # the title itself can end in "(1)"
        return photo_key(title)
    return stem[:46] + m.group(1) + ext


def maybe_sidecar(name: str) -> bool:
    low = name.lower()
    return low.endswith(".json") and (len(low) >= 45 or any(e in low for e in photo.PHOTOS))


def read_sidecar(data: bytes, name: str) -> tuple[str, str] | None:
    try:
        d = json.loads(data)
        when = datetime.fromtimestamp(int(d["photoTakenTime"]["timestamp"]))
        if not photo.believable(when, photo.FIRST_YEAR):
            return None
        return sidecar_key(name, str(d["title"])), photo.iso(when)
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        return None


def scope_of(file: str, member: str | None) -> str:
    """Photos and sidecars match within one folder. Takeout splits one folder over zips -001, -002..."""
    if member is None:
        return norm(os.path.dirname(file))
    base = re.sub(r"[-_ ]?\d+(?=\.[a-z.]+$)", "", os.path.basename(file).lower())
    return f"{norm(os.path.dirname(file))}|{base}|{str(PurePosixPath(member).parent).lower()}"


def system_folder(name: str, parent: str) -> str:
    """Why a folder is left out by its name alone, or an empty string."""
    low = name.lower()
    if low.startswith((".", "$")):
        return "Hidden folder"
    if low in SKIP_ANYWHERE or (low in SKIP_AT_TOP and parent and is_top(parent)) or (low in SKIP_AT_ROOT and parent == "/"):
        return "System or program folder"
    return ""


def program_folder(path: str, names: set[str]) -> str:
    """Why a folder is left out by what's in it: Windows itself, or an installed program."""
    if "system32" in names and os.path.basename(path).lower().startswith(("windows", "winnt")):
        return "Windows itself"
    if sum(n.endswith(".dll") for n in names) >= 3 and any(n.endswith(".exe") for n in names):
        return "A program's own files"
    return ""


class Scanner:
    def __init__(self, db: DB, roots: list[str], skip: list[str] = (), min_px: int = MIN_PX, workers: int = 0,
                 allow: list[str] = (), system: bool = True):
        self.db, self.min_px = db, min_px
        self.roots = [os.path.abspath(r) for r in roots]
        self.skip = [norm(s) for s in [db.folder, *skip] if s]
        self.system, self.visited, self.left_out = system, set(), []
        self.allow = {norm(a) for a in [*allow, *self.roots]}
        self.count, self.now = Counter(), ""
        self.stop = threading.Event()
        self.known = {r[0] for r in db.q("SELECT sha FROM photos")}
        self.pool = ThreadPoolExecutor(workers or min(8, (os.cpu_count() or 2)))
        self.gate = threading.BoundedSemaphore(24)  # keeps memory flat on huge drives
        self.run_id = int(db.get("run", "0")) + 1
        self.failure: Exception | None = None

    # -- bookkeeping
    def problem(self, loc: list[str], reason: str) -> None:
        self.count["problems"] += 1
        with self.db.tx() as c:
            c.execute("INSERT OR REPLACE INTO problems VALUES(?,?,?)", (json.dumps(loc), loc[0], reason))

    def forget(self, c, file: str) -> None:
        for t in ("copies", "sidecars", "problems"):
            c.execute(f"DELETE FROM {t} WHERE file=?", (file,))

    def done(self, file: str, st, kind: str) -> None:
        with self.db.tx() as c:
            c.execute("INSERT OR REPLACE INTO scanned VALUES(?,?,?,?,?)", (file, st.st_size, st.st_mtime, kind, self.run_id))

    # -- one photo
    def add(self, data: bytes, loc: list[str], mtime: float) -> str:
        name = re.split(r"[\\/]", loc[-1])[-1]
        ext = os.path.splitext(name)[1].lower()
        sha = hashlib.sha256(data).hexdigest()
        info = None
        if sha not in self.known:
            try:
                info = photo.read(data, ext, self.min_px, sha, self.db.thumb(sha))
            except photo.TooSmall:
                self.count["small"] += 1
                return "small"
        with self.db.tx() as c:
            if info:
                c.execute("""INSERT OR IGNORE INTO photos(sha,size,ext,w,h,status,pixel,dhash,color,exif_date,exif_kind,camera,note,same,few)
                             VALUES(:sha,:size,:ext,:w,:h,:status,:pixel,:dhash,:color,:exif_date,:exif_kind,:camera,:note,:same,:few)""", info)
            c.execute("INSERT OR REPLACE INTO copies(sha,file,loc,name,scope,mtime) VALUES(?,?,?,?,?,?)",
                      (sha, loc[0], json.dumps(loc), name, scope_of(loc[0], loc[-1] if len(loc) > 1 else None), mtime))
        self.known.add(sha)
        self.count["photos"] += 1
        return "photo"

    def submit(self, fn, *args):
        self.gate.acquire()

        def go():
            try:
                if not self.stop.is_set():
                    return fn(*args)
            except Exception as e:  # e.g. the index's own disk is full: stop, don't pretend
                self.failure = self.failure or e
                self.stop.set()
            finally:
                self.gate.release()
        return self.pool.submit(go)

    def loose(self, file: str, st) -> None:
        try:
            if st.st_size > archives.MAX_PHOTO:
                raise OSError("It's over 1 GB, too large to be a photo.")
            with open(file, "rb") as f:
                data = f.read()
        except OSError as e:
            return self.problem([file], f"Couldn't read it. {e.strerror or e}")
        kind = self.add(data, [file], st.st_mtime)
        self.done(file, st, f"small{self.min_px}" if kind == "small" else kind)

    # -- one archive
    def archive(self, file: str, st) -> None:
        jobs: list = []
        whole = True
        self.count["archives"] += 1
        try:
            with open(file, "rb") as f:
                self.members(f, [file], jobs)
        except Stopped:
            raise
        except Exception as e:
            whole = not isinstance(e, OSError)  # a drive that dropped out is worth another try next time
            self.problem([file], self.why(e))
        wait(jobs)
        if whole and not self.stop.is_set():
            self.done(file, st, f"archive{self.min_px}")

    @staticmethod
    def why(e: Exception) -> str:
        if isinstance(e, (zipfile.BadZipFile, tarfile.TarError, EOFError)):
            return "The archive is damaged or incomplete."
        return f"Couldn't read it. {getattr(e, 'strerror', None) or e or type(e).__name__}"

    def members(self, f, loc: list[str], jobs: list) -> None:
        with archives.opened(f, loc[-1]) as (rows, op):
            locked = 0
            low_names = [n.replace("\\", "/").lower() for n, *_ in rows]
            windows = {n[:n.index("/system32/") + 1] for n in low_names if "/system32/" in n}
            for name, size, mtime, bad in rows:
                if self.stop.is_set():
                    raise Stopped
                parts = [p.lower() for p in re.split(r"[\\/]", name)]
                if parts[-1].startswith("._") or self.system and (
                        any(system_folder(p, "") for p in parts[:-1] if p not in ("", ".", "..")) or any("/".join(parts).startswith(w) for w in windows)):
                    continue
                ext = os.path.splitext(parts[-1])[1]
                here, inner, side = [*loc, name], archives.is_archive(name), maybe_sidecar(parts[-1])
                if ext in photo.VIDEOS:
                    self.count["videos"] += 1
                if parts[-1].endswith(archives.UNREADABLE):
                    self.problem(here, "7z and rar files can't be opened yet. Unpack it, then scan the folder.")
                if not (ext in photo.PHOTOS or inner or side):
                    continue
                if bad:
                    if "password" in bad:
                        locked += 1
                    else:
                        self.problem(here, bad)
                    continue
                try:
                    if side:
                        if size < 200_000:
                            with op(name) as m:
                                self.sidecar(m.read(), loc[0], name, os.path.basename(name))
                    elif inner:
                        if len(loc) >= archives.MAX_DEPTH or size > archives.MAX_NESTED:
                            self.problem(here, "It's nested too deep or too large. Unpack it, then scan the folder.")
                            continue
                        self.count["archives"] += 1
                        with op(name) as m, archives.nested(m) as tmp:
                            self.members(tmp, here, jobs)
                    elif size > archives.MAX_PHOTO:
                        self.problem(here, "It's over 1 GB, too large to be a photo.")
                    else:
                        self.now = " > ".join(here)
                        with op(name) as m:
                            data = m.read()
                        jobs.append(self.submit(self.add, data, here, mtime))
                except Stopped:
                    raise
                except Exception as e:
                    self.problem(here, self.why(e))
            if locked:
                self.problem(loc, f"{locked} photos inside are password protected. Unzip it yourself, then scan the folder.")

    def sidecar(self, data: bytes, file: str, member: str | None, name: str) -> None:
        got = read_sidecar(data, name)
        if got:
            with self.db.tx() as c:
                c.execute("INSERT OR REPLACE INTO sidecars VALUES(?,?,?,?)", (file, scope_of(file, member), *got))

    # -- walking folders
    def walk(self, root: str):
        stack = [root]
        while stack:
            folder = stack.pop()
            if self.stop.is_set():
                raise Stopped
            try:
                entries = sorted(os.scandir(folder), key=lambda e: e.name)
            except OSError as e:
                self.problem([folder], f"Couldn't open this folder. {e.strerror or e}")
                continue
            here = norm(folder)
            if here in self.visited:
                continue
            self.visited.add(here)
            why = self.system and here not in self.allow and program_folder(folder, {e.name.lower() for e in entries})
            if why:
                self.left_out.append((folder, why))
                continue
            for e in entries:
                low = e.name.lower()
                try:
                    if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
                        continue  # shortcuts to elsewhere would count things twice
                    if e.is_dir(follow_symlinks=False):
                        if norm(e.path) in self.skip or low == "photoharness deleted":
                            continue
                        if self.system and norm(e.path) not in self.allow:
                            why = system_folder(low, folder)
                            if not why and getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0) & HIDDEN_SYSTEM == HIDDEN_SYSTEM:
                                why = "Hidden by Windows"
                            if why:
                                self.left_out.append((e.path, why))
                                continue
                        if folder.lower().endswith(".photoslibrary") and low in IN_APPLE_LIBRARY:
                            continue
                        stack.append(e.path)
                    elif e.is_file(follow_symlinks=False) and not low.startswith("._"):
                        yield e.path, low, e
                except OSError:
                    continue

    def one_file(self, file: str, low: str, entry) -> None:
        ext = os.path.splitext(low)[1]
        if ext in photo.VIDEOS:
            self.count["videos"] += 1
        arch, side = archives.is_archive(low), maybe_sidecar(low)
        locked = low.endswith(archives.UNREADABLE)
        if not (ext in photo.PHOTOS or arch or side or locked):
            return
        st = os.stat(file)
        if getattr(entry.stat(), "st_file_attributes", 0) & CLOUD_ONLY:
            self.count["cloud"] += 1
            return
        self.now = file
        old = self.db.q("SELECT size,mtime,kind FROM scanned WHERE file=?", (file,))
        if old and (old[0]["size"], old[0]["mtime"]) == (st.st_size, st.st_mtime) and \
                old[0]["kind"] in ("photo", "side", f"small{self.min_px}", f"archive{self.min_px}"):
            with self.db.tx() as c:
                c.execute("UPDATE scanned SET run=? WHERE file=?", (self.run_id, file))
            self.count["photos"] += self.db.one("SELECT count(*) FROM copies WHERE file=?", (file,))
            self.count["archives"] += arch
            self.count["small"] += old[0]["kind"].startswith("small")
            return
        with self.db.tx() as c:
            self.forget(c, file)
        if locked:
            self.problem([file], "7z and rar files can't be opened yet. Unpack it, then scan the folder.")
        elif arch:
            self.archive(file, st)
        elif side:
            if st.st_size < 200_000:
                with open(file, "rb") as f:
                    self.sidecar(f.read(), file, None, os.path.basename(file))
            self.done(file, st, "side")
        else:
            self.submit(self.loose, file, st)

    def run(self) -> None:
        self.db.put("run", self.run_id)
        with self.db.tx() as c:
            c.execute("DELETE FROM problems WHERE file NOT IN (SELECT file FROM scanned)")
        roots = list({norm(r): r for r in self.roots}.values())  # one inside another is fine: folders are visited once
        try:
            for root in roots:
                if not os.path.isdir(root):
                    self.problem([root], "This folder or drive isn't connected.")
                    continue
                for file, low, entry in self.walk(root):
                    try:
                        self.one_file(file, low, entry)
                    except OSError as e:
                        self.problem([file], self.why(e))
            self.pool.shutdown(wait=True)
            if self.stop.is_set():
                raise self.failure or Stopped
            self.tidy([r for r in roots if os.path.isdir(r)])
        finally:
            self.stop.set()
            self.pool.shutdown(wait=True)
            revive(self.db)
            settle_dates(self.db)

    def tidy(self, roots: list[str]) -> None:
        """Drops index entries for files that are gone or now ignored (the index only, never a file)."""
        with self.db.tx() as c:
            c.execute("DELETE FROM ignored")
            c.executemany("INSERT OR REPLACE INTO ignored VALUES(?,?)", self.left_out)
            for r in c.execute("SELECT file FROM scanned WHERE run<?", (self.run_id,)).fetchall():
                if any(under(r[0], root) for root in roots):
                    self.forget(c, r[0])
                    c.execute("DELETE FROM scanned WHERE file=?", (r[0],))


def revive(db: DB) -> None:
    """If the photo you kept has vanished from every drive, its set-aside twin comes back."""
    with db.tx() as c:
        while c.execute("DELETE FROM dropped WHERE NOT EXISTS(SELECT 1 FROM copies WHERE copies.sha=dropped.keeper)").rowcount:
            pass


SOURCES = {"taken": "the camera", "takeout": "Google Takeout", "name": "the file name",
           "edited": "when it was last edited", "file": "the file's own date", "": "nothing"}


def settle_dates(db: DB) -> None:
    """Picks one date per photo from the best evidence among all of its copies, best first."""
    side: dict[tuple[str, str], str] = {}
    for r in db.q("SELECT scope,key,taken FROM sidecars"):
        side[r["scope"], r["key"]] = r["taken"]
    copies: dict[str, list] = {}
    for r in db.q("SELECT id,sha,loc,name,scope,mtime FROM copies"):
        copies.setdefault(r["sha"], []).append(r)
    rows = []
    for p in db.q("SELECT sha,exif_date,exif_kind FROM photos"):
        cs = copies.get(p["sha"])
        if not cs:
            continue
        found = []  # (rank, date, source, copy)
        for c in cs:
            if p["exif_kind"] == "taken":
                found.append((0, p["exif_date"], "taken", c))
            t = side.get((c["scope"], photo_key(c["name"])))
            if t:
                found.append((1, t, "takeout", c))
            n = photo.name_date(c["name"])
            if n:
                found.append((2, n, "name", c))
            if p["exif_kind"] == "edited":
                found.append((3, p["exif_date"], "edited", c))
            f = photo.file_date(c["mtime"])
            if f:
                found.append((4, f, "file", c))
        loose_first = lambda c: (c["loc"].count('", "'), len(c["name"]), c["loc"])  # noqa: E731
        if found:
            rank, date, src, _ = min(found, key=lambda x: (x[0], x[1]))
            best = min((x[3] for x in found if (x[0], x[1]) == (rank, date)), key=loose_first)
        else:
            date, src, best = "", "", min(cs, key=loose_first)
        rows.append((date, src, best["id"], best["name"], p["sha"]))
    with db.tx() as c:
        c.executemany("UPDATE photos SET date=?, date_src=?, best=?, name=? WHERE sha=?", rows)
