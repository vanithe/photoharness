# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""Telling photos from screenshots and other pictures. A sorting aid, never a reason to delete anything."""
from __future__ import annotations

import json
import os
import re

from .archives import open_loc
from .db import DB
from .photo import RAW, signals

KINDS = ("photo", "screenshot", "graphic")
FOLDERS = {"screenshot": "Screenshots", "graphic": "Graphics and documents"}
SAME, FEW = 0.65, 0.5   # see tests: photos stay under SAME because real light is never perfectly even
NAMED = re.compile(r"screen[ _-]?(shot|cap|grab|clip)|snagit|^snip(ping)?\b|bildschirmfoto|captura de pantalla|capture d.?.cran|schermafbeelding|skärmbild", re.I)
LOSSLESS = {".png", ".bmp", ".webp", ".gif"}
_PHONES = """640x1136 750x1334 828x1792 1080x1920 1125x2436 1170x2532 1179x2556 1206x2622 1242x2208 1242x2688 1260x2736 1284x2778 1290x2796
1320x2868 720x1280 720x1520 720x1600 1080x2160 1080x2220 1080x2280 1080x2340 1080x2400 1080x2408 1080x2412 1440x2560 1440x2880 1440x2960
1440x3040 1440x3088 1440x3120 1440x3200 1536x2048 1620x2160 1640x2360 1668x2224 1668x2388 2048x2732"""
_DESKTOPS = """768x1366 800x1280 900x1440 900x1600 1050x1680 1080x1920 1200x1920 1080x2560 1440x2560 1600x2560 1440x3440 1600x3840 1080x3840
2160x3840 1800x2880 1600x2560 1664x2560 1964x3024 2234x3456 1824x2736 2000x3000 1504x2256"""
SCREENS = {tuple(map(int, s.split("x"))) for s in (_PHONES + " " + _DESKTOPS).split()}
ALSO_CAMERA_SIZES = {(768, 1024), (600, 800), (1024, 1280), (960, 1280)}


def judge(p, names: list[str], folders: list[str]) -> str:
    """The strongest clue wins: its name, then the camera's own details, then how the picture looks."""
    if any(NAMED.search(n) for n in names) or any(NAMED.search(f) for f in folders) or p["note"] == "screenshot":
        return "screenshot"
    if p["ext"] in RAW or p["camera"] or p["status"] != "ok":
        return "photo"
    if p["note"] == "animation":
        return "graphic"
    size = tuple(sorted((p["w"], p["h"])))
    if (p["same"] or 0) >= SAME and (p["few"] or 0) >= FEW:
        return "screenshot" if size in SCREENS | ALSO_CAMERA_SIZES else "graphic"
    return "screenshot" if p["ext"] in LOSSLESS and size in SCREENS else "photo"


def unread(db: DB) -> list:
    """Photos indexed by version 0.1, before these clues were collected."""
    return db.q("SELECT sha,ext,exif_kind FROM photos p WHERE same IS NULL AND status='ok' AND EXISTS(SELECT 1 FROM copies c WHERE c.sha=p.sha)")


def settle(db: DB, progress=lambda done, total: None, stopped=lambda: False) -> None:
    todo = unread(db)
    for i, p in enumerate(todo):
        if stopped():
            return
        progress(i, len(todo))
        got = None
        if p["ext"] in RAW or (p["exif_kind"] == "taken" and p["ext"] in (".jpg", ".jpeg")):
            got = {"camera": "yes", "note": "", "same": 0, "few": 0}
        else:
            for c in db.q("SELECT loc FROM copies WHERE sha=?", (p["sha"],)):
                try:
                    with open_loc(json.loads(c["loc"])) as f:
                        got = signals(f.read())
                    break
                except Exception:  # noqa: BLE001 - unplugged or damaged: ask again after the next search
                    continue
        if got:
            with db.tx() as c:
                c.execute("UPDATE photos SET camera=:camera,note=:note,same=:same,few=:few WHERE sha=:sha", {**got, "sha": p["sha"]})
    where: dict[str, tuple[list, list]] = {}
    for c in db.q("SELECT sha,name,loc FROM copies"):
        names, folders = where.setdefault(c["sha"], ([], []))
        names.append(c["name"])
        folders.append(os.path.basename(os.path.dirname(json.loads(c["loc"])[-1].replace("\\", "/"))))
    rows = [(judge(p, *where[p["sha"]]), p["sha"]) for p in db.q("SELECT * FROM photos WHERE coalesce(kind_by,'')!='you'") if p["sha"] in where]
    with db.tx() as c:
        c.executemany("UPDATE photos SET kind=? WHERE sha=?", rows)


def choose(db: DB, shas: list[str], kind: str) -> None:
    if kind not in KINDS:
        raise ValueError("No such kind.")
    with db.tx() as c:
        c.executemany("UPDATE photos SET kind=?, kind_by='you' WHERE sha=?", [(kind, s) for s in shas])
