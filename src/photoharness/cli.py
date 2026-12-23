# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""The `ph` command."""
from __future__ import annotations

import argparse
import json
import os
import sys
import webbrowser
from pathlib import Path

from . import __version__, kinds, organize, similar
from .db import DB
from .scan import MIN_PX, Scanner


def data_folder() -> Path:
    if os.environ.get("PH_DATA"):
        return Path(os.environ["PH_DATA"])
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "photoharness"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "photoharness"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ph", description="Gather, de-duplicate and sort your photos. Nothing is deleted unless you ask.")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--data", type=Path, default=data_folder(), help="where the index and thumbnails are kept")
    sub = ap.add_subparsers(dest="cmd")
    w = sub.add_parser("web", help="open the app in your browser (the default)")
    w.add_argument("--port", type=int, default=8790)
    w.add_argument("--no-browser", action="store_true")
    s = sub.add_parser("scan", help="find photos in these drives, folders and the zips inside them")
    s.add_argument("folders", nargs="+")
    s.add_argument("--min-px", type=int, default=MIN_PX, help="skip pictures whose longest side is smaller (icons, web clutter)")
    c = sub.add_parser("copy", help="copy one of each photo into DEST/year/month/day")
    c.add_argument("dest")
    c.add_argument("--yes", action="store_true", help="really copy; without it you only see the plan")
    a = ap.parse_args(argv)
    db = DB(a.data)
    try:
        if a.cmd == "scan":
            sc = Scanner(db, a.folders, [db.get("dest"), *json.loads(db.get("ignore", "[]"))], a.min_px,
                         allow=json.loads(db.get("allow", "[]")), system=db.get("system", "1") == "1")
            try:
                sc.run()
            except KeyboardInterrupt:
                print("Stopped. Run it again to pick up where it left off.")
                return 1
            kinds.settle(db)
            similar.find_pairs(db)
            n, d = db.one("SELECT count(*) FROM copies"), db.one("SELECT count(DISTINCT sha) FROM copies")
            print(f"{n} photo files, {d} different photos, {n - d} exact duplicates.")
            print(f"{db.one('SELECT count(*) FROM problems')} things couldn't be read. Look-alikes to check: {len(similar.groups(db, 90))} groups (run `ph web`).")
        elif a.cmd == "copy":
            dest = organize.check_dest(os.path.abspath(a.dest))
            p = organize.plan(db, dest)
            print(f"{p['count']} photos ({p['bytes'] / 1e9:.2f} GB) into {p['folders']} folders. {p['already']} are already there.")
            if not a.yes:
                print("Nothing copied. Add --yes to go ahead.")
                return 0
            db.put("dest", dest)
            r = organize.copy_all(db, dest)
            print(f"Copied and checked {r['copied']}. Failed: {len(r['failed'])}.")
            for f in r["failed"]:
                print(f"  {f['name']}: {f['reason']}")
            return 1 if r["failed"] else 0
        else:
            from .web import serve
            port = getattr(a, "port", 8790)
            try:
                server, url, app = serve(db, port)
            except OSError:
                print(f"Port {port} is busy. photoharness may already be running; otherwise try: ph web --port {port + 1}")
                return 1
            print(f"photoharness is open at:\n\n  {url}\n\nKeep this window open. Press Ctrl+C to stop.", flush=True)
            if not getattr(a, "no_browser", False):
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                app.stop()
    except ValueError as e:
        print(e)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
