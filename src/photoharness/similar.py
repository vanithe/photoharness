# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""Finding look-alikes, and remembering what you decided about them.

Identical files never reach this module: they share one SHA-256, so they are already one photo.
What's here is for judgment calls, and nothing is set aside until you say so.
"""
from __future__ import annotations

import os
from collections import defaultdict

import numpy as np

from .db import DB
from .photo import RAW

FLOOR = 80          # the loosest setting of the slider, in percent
COLOR_LIMIT = 28.0  # average color difference (0-255) beyond which two photos are not alike
LIVE = "EXISTS(SELECT 1 FROM copies c WHERE c.sha=p.sha) AND NOT EXISTS(SELECT 1 FROM dropped d WHERE d.sha=p.sha) AND NOT EXISTS(SELECT 1 FROM deleted x WHERE x.sha=p.sha)"


def find_pairs(db: DB, progress=lambda done, total: None, stopped=lambda: False) -> None:
    rows = db.q("SELECT sha,pixel,dhash,color FROM photos p WHERE dhash IS NOT NULL AND EXISTS(SELECT 1 FROM copies c WHERE c.sha=p.sha) ORDER BY sha")
    n = len(rows)
    out: list[tuple[str, str, int]] = []
    if n:
        bits = np.frombuffer(b"".join(r["dhash"] for r in rows), dtype=np.uint64).reshape(n, 4)
        color = np.frombuffer(b"".join(r["color"] for r in rows), dtype=np.uint8).reshape(n, 192).astype(np.int16)
        limit, step = 256 * (100 - FLOOR) // 100, 512
        for i in range(0, n, step):
            if stopped():
                return
            block = bits[i:i + step]
            dist = np.zeros((len(block), n - i), dtype=np.uint16)
            for w in range(4):
                dist += np.bitwise_count(block[:, w, None] ^ bits[None, i:, w])
            for a, b in zip(*np.nonzero(dist <= limit)):
                if b <= a:
                    continue
                ra, rb = rows[i + a], rows[i + b]
                if ra["pixel"] and ra["pixel"] == rb["pixel"]:
                    sim = 100
                elif np.abs(color[i + a] - color[i + b]).mean() > COLOR_LIMIT:
                    continue
                else:  # 100 is reserved for pixel-for-pixel equal
                    sim = min(99, int(100 * (1 - int(dist[a, b]) / 256)))
                out.append((ra["sha"], rb["sha"], sim))
            progress(min(i + step, n), n)
    with db.tx() as c:
        c.execute("DELETE FROM pairs")
        c.executemany("INSERT INTO pairs VALUES(?,?,?)", out)


def _order(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def groups(db: DB, at_least: int, kind: str = "photo") -> list[dict]:
    """Groups around the best picture. Every member resembles that one directly, so no drifting chains.

    Photos: only groups of two or more, because one photo alone needs no decision.
    Screenshots and graphics: everything not yet reviewed, single ones too, biggest groups first.
    """
    at_least = max(FLOOR, min(100, at_least))
    info = {r["sha"]: r for r in db.q(f"SELECT sha,w,h,size,ext,name,date_src FROM photos p WHERE coalesce(kind,'photo')=? AND {LIVE}", (kind,))}
    if kind != "photo":
        for r in db.q("SELECT a FROM seen WHERE a=b"):  # you already chose to keep these
            info.pop(r["a"], None)
    near: dict[str, dict[str, int]] = defaultdict(dict)
    for r in db.q("SELECT a,b,sim FROM pairs p WHERE sim>=? AND NOT EXISTS(SELECT 1 FROM seen s WHERE s.a=p.a AND s.b=p.b)", (at_least,)):
        a, b = info.get(r["a"]), info.get(r["b"])
        if not a or not b:
            continue
        if (a["ext"] in RAW) != (b["ext"] in RAW) and os.path.splitext(a["name"])[0].lower() == os.path.splitext(b["name"])[0].lower():
            continue  # IMG_1.CR2 and IMG_1.JPG are a pair on purpose
        if kind != "photo" and abs(a["w"] * b["h"] - b["w"] * a["h"]) > 0.05 * a["w"] * b["h"]:
            continue  # mostly-blank screens look alike, so at least the shape has to match
        near[a["sha"]][b["sha"]] = near[b["sha"]][a["sha"]] = r["sim"]

    def best(s: str):
        r = info[s]
        return -(r["w"] * r["h"]), r["date_src"] != "taken", -r["size"], s

    out, used = [], set()
    for s in sorted(info if kind != "photo" else near, key=best):
        if s in used:
            continue
        members = sorted((m for m in near.get(s, {}) if m not in used), key=lambda m: (-near[s][m], best(m)))
        if members or kind != "photo":
            used.update([s, *members])
            out.append({"photos": [s, *members], "sims": [None, *(near[s][m] for m in members)]})
    if kind == "photo":
        out.sort(key=lambda g: (-g["sims"][1], g["photos"][0]))
    else:
        out.sort(key=lambda g: (-len(g["photos"]), info[g["photos"][0]]["name"], g["photos"][0]))
    return out


def decide(db: DB, choices: list[tuple[list[str], list[str]]]) -> int:
    """Each choice is (keep, set aside). Returns a batch number that undo() takes back."""
    for keep, drop in choices:
        if not keep:
            raise ValueError("Keep at least one photo from each group.")
        if set(keep) & set(drop):
            raise ValueError("A photo can't be both kept and set aside.")
        for s in [*keep, *drop]:
            if not db.one(f"SELECT 1 FROM photos p WHERE sha=? AND {LIVE}", (s,)):
                raise ValueError("That group has changed. Reload the page and look again.")
    with db.tx() as c:
        batch = 1 + c.execute("SELECT max(coalesce((SELECT max(batch) FROM dropped),0), coalesce((SELECT max(batch) FROM seen),0))").fetchone()[0]
        for keep, drop in choices:
            c.executemany("INSERT OR REPLACE INTO dropped VALUES(?,?,?)", [(d, keep[0], batch) for d in drop])
            c.executemany("INSERT OR IGNORE INTO seen VALUES(?,?,?)",
                          [(*_order(a, b), batch) for i, a in enumerate(keep) for b in keep[i + 1:]])
    return batch


def mark_kept(db: DB, shas: list[str]) -> int:
    """Remembers that these screenshots or graphics stay, so the review doesn't ask again."""
    with db.tx() as c:
        batch = 1 + c.execute("SELECT max(coalesce((SELECT max(batch) FROM dropped),0), coalesce((SELECT max(batch) FROM seen),0))").fetchone()[0]
        c.executemany("INSERT OR IGNORE INTO seen VALUES(?,?,?)", [(s, s, batch) for s in shas])
    return batch


def undo(db: DB, batch: int) -> None:
    with db.tx() as c:
        c.execute("DELETE FROM dropped WHERE batch=?", (batch,))
        c.execute("DELETE FROM seen WHERE batch=?", (batch,))


def restore(db: DB, sha: str) -> None:
    """Brings one photo back and doesn't ask about it and its keeper again."""
    with db.tx() as c:
        r = c.execute("SELECT keeper,batch FROM dropped WHERE sha=?", (sha,)).fetchone()
        if r:
            c.execute("DELETE FROM dropped WHERE sha=?", (sha,))
            c.execute("INSERT OR IGNORE INTO seen VALUES(?,?,?)", (*_order(sha, r["keeper"]), r["batch"]))
