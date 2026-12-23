# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""The index: one SQLite file that remembers what was found and what you decided."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos(
  sha TEXT PRIMARY KEY, size INTEGER, ext TEXT, w INTEGER, h INTEGER,
  status TEXT,               -- ok | noview (kept, can't be shown) | unreadable
  pixel TEXT, dhash BLOB, color BLOB, exif_date TEXT, exif_kind TEXT,
  date TEXT, date_src TEXT, best INTEGER, name TEXT);
CREATE INDEX IF NOT EXISTS photos_date ON photos(date);
CREATE TABLE IF NOT EXISTS copies(
  id INTEGER PRIMARY KEY, sha TEXT, file TEXT, loc TEXT UNIQUE, name TEXT, scope TEXT, mtime REAL);
CREATE INDEX IF NOT EXISTS copies_sha ON copies(sha);
CREATE INDEX IF NOT EXISTS copies_file ON copies(file);
CREATE TABLE IF NOT EXISTS sidecars(file TEXT, scope TEXT, key TEXT, taken TEXT, PRIMARY KEY(file, scope, key));
CREATE TABLE IF NOT EXISTS scanned(file TEXT PRIMARY KEY, size INTEGER, mtime REAL, kind TEXT, run INTEGER);
CREATE TABLE IF NOT EXISTS problems(loc TEXT PRIMARY KEY, file TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS pairs(a TEXT, b TEXT, sim INTEGER, PRIMARY KEY(a, b));
CREATE TABLE IF NOT EXISTS dropped(sha TEXT PRIMARY KEY, keeper TEXT, batch INTEGER);
CREATE TABLE IF NOT EXISTS seen(a TEXT, b TEXT, batch INTEGER, PRIMARY KEY(a, b));
CREATE TABLE IF NOT EXISTS placed(sha TEXT, dest TEXT, rel TEXT, PRIMARY KEY(sha, dest));
CREATE TABLE IF NOT EXISTS deleted(sha TEXT PRIMARY KEY, batch INTEGER);
CREATE TABLE IF NOT EXISTS moved(
  id INTEGER PRIMARY KEY, sha TEXT, batch INTEGER, src TEXT, now TEXT, size INTEGER, mtime REAL, copy TEXT, dest TEXT, rel TEXT);
CREATE TABLE IF NOT EXISTS ignored(path TEXT PRIMARY KEY, why TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


# Columns added after 0.1.0, so an existing index carries on without a new search.
ADDED = {"kind": "TEXT", "kind_by": "TEXT", "camera": "TEXT", "note": "TEXT", "same": "REAL", "few": "REAL"}


class DB:
    """One connection behind a lock, so worker threads can share it."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.thumbs = self.folder / "thumbs"
        self.thumbs.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.con = sqlite3.connect(self.folder / "index.sqlite", check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)
        have = {r["name"] for r in self.con.execute("PRAGMA table_info(photos)")}
        for col, kind in ADDED.items():
            if col not in have:
                self.con.execute(f"ALTER TABLE photos ADD COLUMN {col} {kind}")
        self.con.commit()

    def q(self, sql: str, args=()) -> list[sqlite3.Row]:
        with self.lock:
            return self.con.execute(sql, args).fetchall()

    def one(self, sql: str, args=()):
        rows = self.q(sql, args)
        return rows[0][0] if rows else None

    @contextmanager
    def tx(self):
        """Everything inside happens, or none of it does."""
        with self.lock:
            try:
                yield self.con
                self.con.commit()
            except BaseException:
                self.con.rollback()
                raise

    def get(self, k: str, default: str = "") -> str:
        v = self.one("SELECT v FROM meta WHERE k=?", (k,))
        return default if v is None else v

    def put(self, k: str, v) -> None:
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, str(v)))

    def thumb(self, sha: str) -> Path:
        return self.thumbs / sha[:2] / f"{sha}.jpg"

    def close(self) -> None:
        with self.lock:
            self.con.close()
