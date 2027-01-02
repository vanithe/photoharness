# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""The app itself: a small web server that only this computer can reach."""
from __future__ import annotations

import json
import os
import re
import secrets
import string
import sys
import threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__, archives, kinds, organize, photo, similar
from . import bin as trash
from .db import DB
from .scan import SOURCES, Scanner, Stopped

LIVE = similar.LIVE
GONE = "(EXISTS(SELECT 1 FROM moved m WHERE m.sha=x.sha) OR EXISTS(SELECT 1 FROM copies c WHERE c.sha=x.sha))"
CSP = "default-src 'none'; img-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


def drives() -> list[dict]:
    """The obvious places to start looking."""
    out = [{"path": str(Path.home()), "name": "Home folder"}]
    if sys.platform == "win32":
        for d in string.ascii_uppercase:
            if os.path.isdir(f"{d}:\\"):
                out.append({"path": f"{d}:\\", "name": f"{d}: drive"})
    else:
        for base in ("/mnt", "/media", f"/media/{os.environ.get('USER', '')}", f"/run/media/{os.environ.get('USER', '')}", "/Volumes"):
            try:
                found = sorted(os.scandir(base), key=lambda e: e.name)
            except OSError:
                continue
            for e in found:
                try:
                    if e.is_dir() and not e.name.startswith(("wsl", ".")) and any(os.scandir(e.path)):
                        name = f"{e.name.upper()}: drive" if base == "/mnt" and len(e.name) == 1 else e.name
                        out.append({"path": e.path, "name": name})
                except OSError:  # one locked folder mustn't hide the drives after it
                    continue
    return list({d["path"]: d for d in out}.values())


class App:
    def __init__(self, db: DB):
        self.db = db
        self.job: dict = {"kind": "", "running": False}
        self.lock = threading.Lock()
        self.scanner: Scanner | None = None
        self.halt = threading.Event()

    # -- long jobs, one at a time
    def start(self, kind: str, fn) -> None:
        with self.lock:
            if self.job["running"]:
                raise ValueError("Something is already running. Let it finish, or stop it first.")
            self.halt.clear()
            self.job = {"kind": kind, "running": True, "phase": kind, "done": 0, "total": 0, "now": ""}

        def go():
            try:
                self.job["result"] = fn()
            except Stopped:
                self.job["stopped"] = True
            except Exception as e:  # noqa: BLE001 - shown to the person
                self.job["error"] = str(e) or type(e).__name__
            finally:
                self.job["running"] = False
                self.scanner = None
        threading.Thread(target=go, daemon=True).start()

    def scan(self, roots: list[str], min_px: int) -> None:
        roots = [r for r in roots if isinstance(r, str) and os.path.isabs(r)]
        if not roots:
            raise ValueError("Choose at least one drive or folder to look in.")

        def work():
            self.db.put("roots", json.dumps(roots))
            self.db.put("min_px", min_px)
            s = self.scanner = Scanner(self.db, roots, [self.db.get("dest"), *self.listed("ignore")], min_px,
                                       allow=self.listed("allow"), system=self.db.get("system", "1") == "1")
            if self.halt.is_set():
                raise Stopped
            s.run()
            counts = dict(s.count)
            self.job.update(phase="kinds", now="")
            kinds.settle(self.db, lambda d, t: self.job.update(done=d, total=t), self.halt.is_set)
            self.job.update(phase="compare", now="")
            similar.find_pairs(self.db, lambda d, t: self.job.update(done=d, total=t), self.halt.is_set)
            if self.halt.is_set():
                raise Stopped
            self.db.put("last_scan", json.dumps(counts))
            return counts
        self.start("scan", work)

    def copy(self, dest: str) -> None:
        dest = organize.check_dest(dest)
        self.db.put("dest", dest)
        self.start("copy", lambda: organize.copy_all(
            self.db, dest, lambda d, t, now: self.job.update(done=d, total=t, now=now), self.halt.is_set))

    def listed(self, name: str) -> list[str]:
        return json.loads(self.db.get(name, "[]"))

    def catch_up(self) -> None:
        """An index made by 0.1 doesn't know screenshots from photos yet."""
        if kinds.unread(self.db):
            self.start("kinds", lambda: kinds.settle(self.db, lambda d, t: self.job.update(done=d, total=t), self.halt.is_set))

    def pick(self, d: dict) -> list[str]:
        """Either the photos ticked on the page, or a whole page's worth by name."""
        if "all" not in d:
            return [s for s in dict.fromkeys(d["shas"]) if self.db.one("SELECT 1 FROM photos WHERE sha=?", (s,))]
        if d["all"] == "aside":
            rows = self.db.q("SELECT sha FROM dropped WHERE sha NOT IN (SELECT sha FROM deleted)")
        elif d["all"] in kinds.FOLDERS:
            rows = self.db.q(f"SELECT sha FROM photos p WHERE kind=? AND {LIVE}", (d["all"],))
        else:
            raise ValueError("No such group.")
        if len(rows) != d.get("expect", len(rows)):
            raise ValueError("That list has changed. Reload the page and look again.")
        return [r["sha"] for r in rows]

    def delete(self, d: dict) -> None:
        shas = self.pick(d)
        self.start("delete", lambda: trash.delete(self.db, shas, self.tell, self.halt.is_set))

    def tell(self, done: int, total: int, now: str) -> None:
        self.job.update(done=done, total=total, now=now)

    def settings(self, d: dict) -> None:
        for k in ("ignore", "allow"):
            if k in d:
                if not all(isinstance(p, str) and os.path.isabs(p) for p in d[k]):
                    raise ValueError("Use full folder paths.")
                self.db.put(k, json.dumps(d[k]))
        if "system" in d:
            self.db.put("system", int(bool(d["system"])))
        if d.get("batch") in (0, 5, 10):
            self.db.put("batch", d["batch"])
        if "match" in d:
            self.db.put("match", max(similar.FLOOR, min(100, int(d["match"]))))
        if d.get("others") in ("apart", "mix", "out"):
            self.db.put("others", d["others"])

    def stop(self) -> None:
        self.halt.set()
        if self.scanner:
            self.scanner.stop.set()

    # -- what the pages show
    def state(self) -> dict:
        q = self.db.one
        job = dict(self.job)
        if self.scanner:
            job.update(count=dict(self.scanner.count), now=self.scanner.now)
        copies = q("SELECT count(*) FROM copies")
        distinct = q("SELECT count(DISTINCT sha) FROM copies")
        extra = q("SELECT coalesce(sum(p.size*(n-1)),0) FROM (SELECT sha,count(*) n FROM copies GROUP BY sha) x JOIN photos p USING(sha)")
        return {"job": job, "copies": copies, "distinct": distinct, "extra_bytes": extra,
                "aside": q("SELECT count(*) FROM dropped WHERE sha NOT IN (SELECT sha FROM deleted)"),
                "kinds": {k: q(f"SELECT count(*) FROM photos p WHERE kind=? AND {LIVE}", (k,)) for k in kinds.FOLDERS},
                "deleted": q(f"SELECT count(*) FROM deleted x WHERE {GONE}"), "library": q(f"SELECT count(*) FROM photos p WHERE {organize.main_only(self.db)} AND {LIVE}"),
                "ignore": self.listed("ignore"), "allow": self.listed("allow"), "system": self.db.get("system", "1") == "1",
                "others": self.db.get("others", "apart"), "batch": int(self.db.get("batch", "5")), "match": int(self.db.get("match", "95")),
                "left_out": q("SELECT count(*) FROM ignored"),
                "keeping": q(f"SELECT count(*) FROM photos p WHERE {LIVE}"),
                "problems": q("SELECT count(*) FROM problems"), "roots": json.loads(self.db.get("roots", "[]")),
                "dest": self.db.get("dest"), "example": organize.EXAMPLE, "min_px": int(self.db.get("min_px", "256")),
                "last_scan": json.loads(self.db.get("last_scan", "null")), "version": __version__,
                "raw": photo.rawpy is not None, "heic": photo.pillow_heif is not None}

    def card(self, sha: str) -> dict:
        p = self.db.q("SELECT sha,name,size,w,h,ext,date,date_src,status,kind FROM photos WHERE sha=?", (sha,))[0]
        locs = [json.loads(r["loc"]) for r in self.db.q("SELECT loc FROM copies WHERE sha=? ORDER BY loc", (sha,))]
        return {**dict(p), "from": SOURCES.get(p["date_src"] or "", ""), "guess": p["date_src"] in ("edited", "file"),
                "places": [" > ".join(x) for x in locs[:20]], "n": len(locs)}

    def groups(self, at_least: int, limit: int, kind: str) -> dict:
        if kind not in kinds.KINDS:
            raise ValueError("No such kind.")
        gs = similar.groups(self.db, at_least, kind)
        out = [{"size": len(g["photos"]), "photos": [{**self.card(s), "sim": sim} for s, sim in list(zip(g["photos"], g["sims"]))[:60]]} for g in gs[:limit]]
        return {"total": len(gs), "extra": sum(len(g["photos"]) - 1 for g in gs), "pictures": sum(len(g["photos"]) for g in gs), "groups": out,
                "same": sum(1 for g in gs if g["sims"][-1] == 100)}

    def approve(self, d: dict) -> dict:
        """One approval for a whole batch of groups. Photos are set aside, and one always stays. Other pictures are deleted."""
        kind, choices = d["kind"], [(g["keep"], g["drop"]) for g in d["groups"]]
        shown = [s for keep, drop in choices for s in [*keep, *drop]]
        if not shown or len(shown) != len(set(shown)):
            raise ValueError("That batch has changed. Reload the page and look again.")
        for s in shown:
            if not self.db.one(f"SELECT 1 FROM photos p WHERE sha=? AND coalesce(kind,'photo')=? AND {LIVE}", (s, kind)):
                raise ValueError("That batch has changed. Reload the page and look again.")
        if kind == "photo":
            return {"batch": similar.decide(self.db, choices)}
        keep, drop = [s for k, _ in choices for s in k], [s for _, x in choices for s in x]

        def work():
            r = trash.delete(self.db, drop, self.tell, self.halt.is_set)
            return {**r, "kept": similar.mark_kept(self.db, keep) if keep and not self.halt.is_set() else None}
        self.start("delete", work)
        return {"started": True}

    def keep_best_of_same(self) -> dict:
        gs = [g for g in similar.groups(self.db, 100)]
        if not gs:
            return {"n": 0}
        return {"n": sum(len(g["photos"]) - 1 for g in gs),
                "batch": similar.decide(self.db, [(g["photos"][:1], g["photos"][1:]) for g in gs])}

    def library(self, path: str, page: int) -> dict:
        """A year, month or day: its subfolders with four sample photos each, or the photos themselves."""
        main = organize.main_only(self.db)
        special = {organize.UNDATED: "status!='unreadable' AND coalesce(date,'')=''", organize.BROKEN: "status='unreadable'"}
        if path in special or re.fullmatch(r"\d{4}/\d\d/\d\d", path):
            cond, args = (special[path], ()) if path in special else ("status!='unreadable' AND substr(date,1,10)=?", (path.replace("/", "-"),))
            total = self.db.one(f"SELECT count(*) FROM photos p WHERE {cond} AND {main} AND {LIVE}", args)
            rows = self.db.q(f"SELECT sha FROM photos p WHERE {cond} AND {main} AND {LIVE} ORDER BY date,name LIMIT 60 OFFSET ?", (*args, 60 * page))
            return {"photos": [self.card(r["sha"]) for r in rows], "total": total}
        if path and not re.fullmatch(r"\d{4}(/\d\d)?", path):
            raise ValueError("No such folder.")
        cut = {0: 4, 4: 7, 7: 10}[len(path)]
        rows = self.db.q(f"""
          WITH x AS (SELECT sha,status,substr(date,1,{cut}) g,
              row_number() OVER (PARTITION BY substr(date,1,{cut}) ORDER BY (status!='ok'),date,name) rn,
              count(*) OVER (PARTITION BY substr(date,1,{cut})) n
            FROM photos p WHERE status!='unreadable' AND coalesce(date,'')!='' AND date LIKE ? AND {main} AND {LIVE})
          SELECT g,n,sha,status FROM x WHERE (rn-1) % max(1,(n+3)/4) = 0 ORDER BY g,rn""", (path.replace("/", "-") + "%",))
        out: dict[str, dict] = {}
        for r in rows:
            f = out.setdefault(r["g"], {"path": r["g"].replace("-", "/"), "n": r["n"], "samples": []})
            if r["status"] == "ok" and len(f["samples"]) < 4:
                f["samples"].append(r["sha"])
        folders = list(out.values())
        if not path:
            for name, cond in special.items():
                n = self.db.one(f"SELECT count(*) FROM photos p WHERE {cond} AND {main} AND {LIVE}")
                if n:
                    rows = self.db.q(f"SELECT sha FROM photos p WHERE {cond} AND status='ok' AND {main} AND {LIVE} LIMIT 4")
                    folders.append({"path": name, "n": n, "samples": [r["sha"] for r in rows]})
        return {"folders": folders}

    def aside(self, page: int) -> dict:
        rows = self.db.q("SELECT sha,keeper FROM dropped WHERE sha NOT IN (SELECT sha FROM deleted) ORDER BY batch DESC,sha LIMIT 60 OFFSET ?", (60 * page,))
        return {"total": self.db.one("SELECT count(*) FROM dropped WHERE sha NOT IN (SELECT sha FROM deleted)"),
                "photos": [{**self.card(r["sha"]), "keeper": r["keeper"]} for r in rows]}

    def others(self, kind: str, page: int) -> dict:
        rows = self.db.q(f"SELECT sha FROM photos p WHERE kind=? AND {LIVE} ORDER BY date DESC,name LIMIT 60 OFFSET ?", (kind, 60 * page))
        return {"total": self.db.one(f"SELECT count(*) FROM photos p WHERE kind=? AND {LIVE}", (kind,)), "photos": [self.card(r["sha"]) for r in rows]}

    def gone(self, page: int) -> dict:
        rows = self.db.q(f"SELECT sha FROM deleted x WHERE {GONE} ORDER BY batch DESC,sha LIMIT 60 OFFSET ?", (60 * page,))
        cards = [{**self.card(r["sha"]), "held": self.db.one("SELECT count(*) FROM moved WHERE sha=?", (r["sha"],))} for r in rows]
        return {"total": self.db.one(f"SELECT count(*) FROM deleted x WHERE {GONE}"), "photos": cards, "files": self.db.one("SELECT count(*) FROM moved"),
                "bytes": self.db.one("SELECT coalesce(sum(size),0) FROM moved"),
                "drives": sorted({r["now"].split(trash.FOLDER)[0] + trash.FOLDER for r in self.db.q("SELECT now FROM moved")})}

    def folders(self, path: str) -> dict:
        if not path:
            return {"path": "", "up": None, "dirs": drives()}
        p = os.path.abspath(path)
        try:
            dirs = [{"path": e.path, "name": e.name} for e in sorted(os.scandir(p), key=lambda e: e.name.lower())
                    if e.is_dir() and not e.name.startswith((".", "$"))]
        except OSError as e:
            raise ValueError(f"Couldn't open that folder. {e.strerror or e}") from None
        up = os.path.dirname(p)
        return {"path": p, "up": "" if up == p else up, "dirs": dirs[:1000]}

    def full(self, sha: str) -> bytes | None:
        ext = self.db.one("SELECT ext FROM photos WHERE sha=?", (sha,))
        for loc in [json.loads(r["loc"]) for r in self.db.q("SELECT loc FROM copies WHERE sha=?", (sha,))] + \
                [[r["now"]] for r in self.db.q("SELECT now FROM moved WHERE sha=?", (sha,))]:
            try:
                with archives.open_loc(loc) as f:
                    return photo.preview(f.read(), ext)
            except Exception:  # noqa: BLE001 - try the next copy
                continue
        t = self.db.thumb(sha)
        return t.read_bytes() if t.exists() else None


def handler(app: App, token: str, port: int):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    cookie = f"ph{port}"
    ui = files("photoharness")

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def send(self, code: int, body: bytes = b"", kind: str = "application/json", extra: dict | None = None):
            self.send_response(code)
            for k, v in {"Content-Type": kind, "Content-Length": str(len(body)), "X-Content-Type-Options": "nosniff",
                         "Referrer-Policy": "no-referrer", "Content-Security-Policy": CSP, "Cache-Control": "no-store", **(extra or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def json(self, data, code=200):
            self.send(code, json.dumps(data).encode())

        def allowed(self) -> bool:
            if self.headers.get("Host") not in hosts:
                return False
            c = SimpleCookie(self.headers.get("Cookie", "")).get(cookie)
            return bool(c) and secrets.compare_digest(c.value, token)

        def do_GET(self):
            u = urlsplit(self.path)
            args = {k: v[0] for k, v in parse_qs(u.query).items()}
            if self.headers.get("Host") in hosts and secrets.compare_digest(args.get("key", ""), token):
                return self.send(303, extra={"Location": "/", "Set-Cookie": f"{cookie}={token}; HttpOnly; SameSite=Strict; Path=/"})
            if not self.allowed():
                return self.send(403, b"Open the link that photoharness printed when it started.", "text/plain")
            try:
                self.route(u.path, args)
            except ValueError as e:
                self.json({"error": str(e)}, 400)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:  # noqa: BLE001
                self.json({"error": f"Something went wrong: {e}"}, 500)

        def route(self, path: str, a: dict):
            keep = {"Cache-Control": "private, max-age=86400"}
            page = max(0, int(a.get("page", 0)))
            static = {"/": ("page.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                      "/app.css": ("app.css", "text/css; charset=utf-8")}
            if path in static:
                return self.send(200, (ui / static[path][0]).read_bytes(), static[path][1])
            if m := re.fullmatch(r"/fonts/([\w-]+\.woff2)", path):
                return self.send(200, (ui / "fonts" / m[1]).read_bytes(), "font/woff2", keep)
            if m := re.fullmatch(r"/(thumb|full)/([0-9a-f]{64})", path):
                t = app.db.thumb(m[2])
                body = app.full(m[2]) if m[1] == "full" else t.read_bytes() if t.exists() else None
                return self.send(200, body, "image/jpeg", keep) if body else self.send(404)
            api = {"/api/state": app.state, "/api/library": lambda: app.library(a.get("path", ""), page),
                   "/api/groups": lambda: app.groups(int(a.get("match", 100)), min(500, int(a.get("limit", 20))), a.get("kind", "photo")),
                   "/api/others": lambda: app.others(a.get("kind", ""), page), "/api/gone": lambda: app.gone(page),
                   "/api/ignored": lambda: [dict(r) for r in app.db.q("SELECT path,why FROM ignored ORDER BY path LIMIT 1000")],
                   "/api/aside": lambda: app.aside(page), "/api/folders": lambda: app.folders(a.get("path", "")),
                   "/api/problems": lambda: [{"where": " > ".join(json.loads(r["loc"])), "reason": r["reason"]}
                                             for r in app.db.q("SELECT loc,reason FROM problems ORDER BY reason,loc LIMIT 2000")]}
            return self.json(api[path]()) if path in api else self.send(404)

        def do_POST(self):
            body = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 5 << 20))
            origin = self.headers.get("Origin")
            if not self.allowed() or (origin and urlsplit(origin).netloc not in hosts) or self.headers.get("Content-Type") != "application/json":
                return self.send(403, b"{}")
            try:
                d = json.loads(body or b"{}")
                idle = {"/api/decide", "/api/undo", "/api/restore", "/api/same", "/api/kind", "/api/putback", "/api/settings", "/api/approve"}
                if self.path in idle and app.job["running"]:
                    raise ValueError("Wait for the current job to finish first.")
                if self.path == "/api/scan":
                    app.scan(d["roots"], max(0, min(4000, int(d.get("min_px", 256)))))
                elif self.path == "/api/copy":
                    app.copy(d["dest"])
                elif self.path == "/api/stop":
                    app.stop()
                elif self.path == "/api/plan":
                    p = organize.plan(app.db, organize.check_dest(d["dest"]))
                    p.pop("jobs")
                    return self.json(p)
                elif self.path == "/api/decide":
                    return self.json({"batch": similar.decide(app.db, [(d["keep"], d["drop"])])})
                elif self.path == "/api/same":
                    return self.json(app.keep_best_of_same())
                elif self.path == "/api/settings":
                    app.settings(d)
                elif self.path == "/api/kind":
                    kinds.choose(app.db, app.pick(d), d["kind"])
                elif self.path == "/api/deletecheck":
                    return self.json(trash.preview(app.db, app.pick(d)))
                elif self.path == "/api/delete":
                    app.delete(d)
                elif self.path == "/api/approve":
                    return self.json(app.approve(d))
                elif self.path == "/api/putback":
                    if d.get("kept"):
                        similar.undo(app.db, int(d["kept"]))
                    return self.json(trash.put_back(app.db, d["shas"] if "batch" not in d else [r["sha"] for r in app.db.q(
                        "SELECT sha FROM deleted WHERE batch=? UNION SELECT sha FROM moved WHERE batch=?", (d["batch"],) * 2)]))
                elif self.path == "/api/empty":
                    app.start("empty", lambda: trash.empty(app.db, app.tell, app.halt.is_set))
                elif self.path == "/api/undo":
                    similar.undo(app.db, int(d["batch"]))
                elif self.path == "/api/restore":
                    similar.restore(app.db, d["sha"])
                else:
                    return self.send(404)
                self.json({"ok": True})
            except KeyError:
                self.json({"error": "Part of that request was missing. Reload the page and try again."}, 400)
            except (ValueError, TypeError) as e:
                self.json({"error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                self.json({"error": f"Something went wrong: {e}"}, 500)
    return H


def serve(db: DB, port: int) -> tuple[ThreadingHTTPServer, str, App]:
    app, token = App(db), secrets.token_urlsafe(24)
    server = ThreadingHTTPServer(("127.0.0.1", port), BaseHTTPRequestHandler)
    port = server.server_address[1]
    server.RequestHandlerClass = handler(app, token, port)
    server.daemon_threads = True
    app.catch_up()
    return server, f"http://127.0.0.1:{port}/?key={token}", app
