# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
import hashlib
import io
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from demo import _strip, jpeg, picture  # noqa: E402

from photoharness import organize, photo, scan, similar, web  # noqa: E402
from photoharness.db import DB  # noqa: E402

WHEN = datetime(2023, 7, 15, 14, 22, 33)
LATER = datetime(2024, 2, 3, 12).timestamp()


def pic(seed, when=WHEN, nudge=0, size=(640, 480)):
    return jpeg(picture(seed, *size, nudge=nudge), when)


def put(path, data, mtime=LATER):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))
    return path


@pytest.fixture
def db(tmp_path):
    d = DB(tmp_path / "index")
    yield d
    d.close()


def run(db, *roots, **kw):
    s = scan.Scanner(db, [str(r) for r in roots], **kw)
    s.run()
    similar.find_pairs(db)
    return s


def tree(folder):
    return {str(p.relative_to(folder)): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime) for p in Path(folder).rglob("*") if p.is_file()}


def copied(dest):
    return sorted(p.relative_to(dest).as_posix() for p in Path(dest).rglob("*") if p.is_file() and p.suffix != ".csv")


def zipped(entries):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in entries.items():
            z.writestr(k, v)
    return b.getvalue()


def test_exact_duplicates_across_folders_and_nested_zips(db, tmp_path):
    src, a, b = tmp_path / "src", pic(1), pic(2)
    put(src / "one/a.jpg", a)
    put(src / "two/renamed.jpg", a)
    put(src / "c.zip", zipped({"x/a.jpg": a, "inner.zip": zipped({"deep/b.jpg": b})}))
    before = tree(src)
    run(db, src)
    assert db.one("SELECT count(*) FROM copies") == 4
    assert db.one("SELECT count(*) FROM photos") == 2
    r = organize.copy_all(db, str(tmp_path / "out"))
    assert (r["copied"], r["failed"]) == (2, [])
    assert copied(tmp_path / "out") == ["2023/07/15/a.jpg", "2023/07/15/b.jpg"]
    assert (tmp_path / "out/2023/07/15/b.jpg").read_bytes() == b
    assert tree(src) == before, "originals must never change"
    assert organize.copy_all(db, str(tmp_path / "out"))["copied"] == 0


def test_one_changed_byte_is_not_an_exact_duplicate(db, tmp_path):
    a = pic(1)
    put(tmp_path / "s/a.jpg", a)
    put(tmp_path / "s/b.jpg", a + b"\0")
    run(db, tmp_path / "s")
    assert db.one("SELECT count(*) FROM photos") == 2
    assert db.one("SELECT sim FROM pairs") == 100  # offered as the same picture, not merged silently
    assert organize.plan(db, str(tmp_path / "out"))["count"] == 2


def test_slider_levels_and_unrelated_photos(db, tmp_path):
    im = picture(5, 1200, 900)
    s = tmp_path / "s"
    put(s / "full.jpg", jpeg(im, WHEN))
    put(s / "nodetails.jpg", _strip(jpeg(im, WHEN)))
    put(s / "small.jpg", jpeg(im.resize((600, 450)), None, 70))
    for i in range(20, 40):
        put(s / f"other{i}.jpg", pic(i))
    run(db, s)
    same = similar.groups(db, 100)
    assert len(same) == 1 and len(same[0]["photos"]) == 2
    loose = similar.groups(db, 90)
    assert len(loose) == 1 and len(loose[0]["photos"]) == 3
    assert db.one("SELECT name FROM photos WHERE sha=?", (loose[0]["photos"][0],)) == "full.jpg"


def test_choices_undo_restore_and_never_lose_the_last_one(db, tmp_path):
    s = tmp_path / "s"
    keep_file = put(s / "a.jpg", pic(1))
    put(s / "b.jpg", _strip(pic(1)))
    run(db, s)
    keep, drop = similar.groups(db, 100)[0]["photos"]
    with pytest.raises(ValueError):
        similar.decide(db, [([], [keep, drop])])
    b = similar.decide(db, [([keep], [drop])])
    assert similar.groups(db, 80) == [] and organize.plan(db, str(tmp_path / "o"))["count"] == 1
    similar.undo(db, b)
    assert len(similar.groups(db, 80)) == 1
    similar.decide(db, [([keep, drop], [])])
    assert similar.groups(db, 80) == [], "kept-both groups shouldn't come back"
    db.con.execute("DELETE FROM seen")
    similar.decide(db, [([keep], [drop])])
    keep_file.unlink()  # the kept one disappears from the drive: its twin must return
    run(db, s)
    assert organize.plan(db, str(tmp_path / "o"))["count"] == 1


def test_date_evidence_in_order(db, tmp_path):
    s = tmp_path / "s"
    put(s / "IMG_20200101_000000.jpg", pic(1))                       # the camera beats the name
    put(s / "IMG-20210304-WA0001.jpg", pic(2, None))
    put(s / "holiday.jpg", pic(3, None))
    put(s / "zero.jpg", pic(4, None), 0)
    run(db, s)
    got = {r["name"]: (r["date"][:10], r["date_src"]) for r in db.q("SELECT * FROM photos")}
    assert got == {"IMG_20200101_000000.jpg": ("2023-07-15", "taken"), "IMG-20210304-WA0001.jpg": ("2021-03-04", "name"),
                   "holiday.jpg": ("2024-02-03", "file"), "zero.jpg": ("", "")}
    organize.copy_all(db, str(tmp_path / "o"))
    assert "Undated/zero.jpg" in copied(tmp_path / "o")


@pytest.mark.parametrize("name,want", [
    ("IMG_20230715_142233.jpg", "2023-07-15T14:22:33"), ("2023-07-15 14.22.33.png", "2023-07-15T14:22:33"),
    ("PXL_20230715_142233123.jpg", "2023-07-15T14:22:33"), ("20230715142233.jpg", "2023-07-15T14:22:33"),
    ("Screenshot 2023-07-15 at 2.png", "2023-07-15T00:00:00"), ("IMG_2041.jpg", ""), ("20231345.jpg", ""), ("20230231.jpg", ""), ("120230715999.jpg", "")])
def test_dates_in_names(name, want):
    assert photo.name_date(name) == want


def test_takeout_dates_even_when_split_over_two_zips(db, tmp_path):
    side = lambda title: json.dumps({"title": title, "photoTakenTime": {"timestamp": str(int(datetime(2020, 8, 9, 12).timestamp()))}})  # noqa: E731
    d = "Takeout/Google Photos/Trip/"
    long = "a" * 60 + ".jpg"
    put(tmp_path / "s/takeout-1-001.zip", zipped({d + "beach.jpg": pic(1, None), d + "beach(1).jpg": pic(2, None), d + long[:46] + ".jpg": pic(3, None)}))
    put(tmp_path / "s/takeout-1-002.zip", zipped({d + "beach.jpg.supplemental-metadata.json": side("beach.jpg"),
                                                  d + "beach.jpg.supplemental-metadata(1).json": side("beach.jpg"), d + long[:46] + ".json": side(long)}))
    run(db, tmp_path / "s")
    assert {(r["date"][:10], r["date_src"]) for r in db.q("SELECT * FROM photos")} == {("2020-08-09", "takeout")}


def test_nothing_is_overwritten(db, tmp_path):
    put(tmp_path / "s/a/x.jpg", pic(1))
    put(tmp_path / "s/b/x.jpg", pic(2))
    mine = put(tmp_path / "o/2023/07/15/x.jpg", b"already here")
    run(db, tmp_path / "s")
    r = organize.copy_all(db, str(tmp_path / "o"))
    assert r["copied"] == 2 and mine.read_bytes() == b"already here" and len(copied(tmp_path / "o")) == 3


def test_changed_original_is_reported_not_copied(db, tmp_path):
    f = put(tmp_path / "s/x.jpg", pic(1))
    run(db, tmp_path / "s")
    put(f, pic(2))
    r = organize.copy_all(db, str(tmp_path / "o"))
    assert r["copied"] == 0 and len(r["failed"]) == 1 and copied(tmp_path / "o") == []


def test_damaged_files_and_clutter(db, tmp_path):
    s = tmp_path / "s"
    put(s / "half.jpg", pic(1)[:5000])
    put(s / "icon.png", _png(32))
    put(s / "bad.zip", b"PK\3\4 nope")
    put(s / "old.rar", b"Rar!")
    put(s / "AppData/cache/x.jpg", pic(3))
    n = run(db, s)
    assert n.count["small"] == 1 and db.one("SELECT count(*) FROM problems") == 2
    organize.copy_all(db, str(tmp_path / "o"))
    assert copied(tmp_path / "o") == ["Could not open/half.jpg"]


def _png(n):
    b = io.BytesIO()
    Image.new("RGB", (n, n), "red").save(b, "PNG")
    return b.getvalue()


def test_password_protected_zip_is_reported(db, tmp_path):
    raw = bytearray(zipped({"a.jpg": pic(1)}))
    raw[6] |= 1
    raw[raw.rfind(b"PK\1\2") + 8] |= 1
    put(tmp_path / "s/locked.zip", bytes(raw))
    run(db, tmp_path / "s")
    assert "password" in db.one("SELECT reason FROM problems")


def test_rescan_is_quick_and_notices_changes(db, tmp_path, monkeypatch):
    s = tmp_path / "s"
    put(s / "a.jpg", pic(1))
    put(s / "z.zip", zipped({"b.jpg": pic(2)}))
    run(db, s)
    monkeypatch.setattr(photo, "read", lambda *a: pytest.fail("read a known photo again"))
    assert run(db, s).count["photos"] == 2
    (s / "z.zip").unlink()
    run(db, s)
    assert db.one("SELECT count(*) FROM copies") == 1


def test_overlapping_choices_count_once_and_output_is_skipped(db, tmp_path):
    put(tmp_path / "s/in/a.jpg", pic(1))
    put(tmp_path / "s/out/2023/a.jpg", pic(1))
    s = scan.Scanner(db, [str(tmp_path / "s"), str(tmp_path / "s/in"), str(tmp_path / "s") + os.sep], [str(tmp_path / "s/out")])
    s.run()
    assert db.one("SELECT count(*) FROM copies") == 1


def test_heic_and_odd_modes(db, tmp_path):
    im = picture(8, 640, 480)
    s = tmp_path / "s"
    s.mkdir()
    (s / "a.heic").write_bytes((Path(__file__).parent / "data/drawn.heic").read_bytes())  # pi-heif only reads
    im.save(s / "a.png")
    im.convert("P").save(s / "p.png")
    im.convert("I;16").save(s / "deep.tif")
    im.convert("RGBA").save(s / "alpha.webp")
    im.save(s / "anim.gif", save_all=True, append_images=[picture(9, 640, 480)])
    run(db, s)
    assert {r[0] for r in db.q("SELECT status FROM photos")} == {"ok"}
    assert db.one("SELECT pixel FROM photos WHERE name='anim.gif'") is None


def test_windows_safe_names():
    assert organize.safe_name("CON.jpg") == "_CON.jpg"
    assert organize.safe_name('a:b?"c.jpg') == "a_b__c.jpg"
    assert organize.safe_name("../../x.jpg").count("/") == 0


def test_app_end_to_end_and_locked_down(db, tmp_path):
    put(tmp_path / "s/a.jpg", pic(1))
    put(tmp_path / "s/b.jpg", _strip(pic(1)))
    server, url, app = web.serve(db, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base, key = url.split("/?key=")

    def call(path, body=None, **headers):
        h = {"Cookie": f"ph{server.server_address[1]}={key}", "Content-Type": "application/json", **headers}
        req = urllib.request.Request(base + path, None if body is None else json.dumps(body).encode(), h)
        with urllib.request.urlopen(req) as r:
            return r.read()

    def refused(path, body=None, **h):
        with pytest.raises(urllib.error.HTTPError) as e:
            call(path, body, **h)
        return e.value.code

    try:
        assert refused("/api/state", Cookie="") == 403
        assert refused("/api/state", Host="evil.example") == 403
        assert refused("/api/stop", {}, Origin="https://evil.example") == 403
        assert refused("/fonts/../cli.py") == 404
        call("/api/scan", {"roots": [str(tmp_path / "s")], "min_px": 256})
        for _ in range(200):
            time.sleep(.05)
            st = json.loads(call("/api/state"))
            if not st["job"]["running"]:
                break
        assert st["distinct"] == 2 and "error" not in st["job"]
        g = json.loads(call("/api/groups?match=100"))
        assert g["total"] == 1 and call(f"/full/{g['groups'][0]['photos'][0]['sha']}")[:2] == b"\xff\xd8"
        assert json.loads(call("/api/same", {}))["n"] == 1
        lib = json.loads(call("/api/library?path="))["folders"]
        assert lib[0]["path"] == "2023" and len(lib[0]["samples"]) == 1
        assert json.loads(call("/api/library?path=2023/07/15"))["total"] == 1
        assert refused("/api/copy", {"dest": "relative"}) == 400
        assert refused("/api/plan", {}) == 400  # a missing field gets a plain message, not a raw error
    finally:
        server.shutdown()
        server.server_close()


# --- screenshots, deleting, ignored folders -------------------------------------------------------
from photoharness import bin as trash  # noqa: E402
from photoharness import kinds  # noqa: E402


@pytest.fixture
def held(tmp_path, monkeypatch):
    """Keeps the holding folder inside the test's own folder."""
    spot = tmp_path / trash.FOLDER

    def make(file):
        spot.mkdir(exist_ok=True)
        return spot
    monkeypatch.setattr(trash, "_bin_for", make)
    return spot


def screen(w, h):
    im = Image.new("RGB", (w, h), "white")
    for i in range(12):
        im.paste((40, 90 + i, 160), (20, 20 + i * 40, w // 2, 40 + i * 40))
    return im


def png(im, **kw):
    b = io.BytesIO()
    im.save(b, "PNG", **kw)
    return b.getvalue()


def kinds_of(db):
    kinds.settle(db)
    return {r["name"]: r["kind"] for r in db.q("SELECT name,kind FROM photos")}


def test_screenshots_and_graphics_are_told_from_photos(db, tmp_path):
    s, grain = tmp_path / "s", Image.effect_noise((1920, 1080), 60).convert("RGB")
    ex = Image.Exif()
    ex[305] = "17.0"
    ex.get_ifd(0x8769)[37510] = b"ASCII\0\0\0Screenshot"
    put(s / "desk.png", png(screen(1920, 1080)))
    put(s / "video still.png", png(grain))                               # a full-screen photo, saved losslessly
    put(s / "IMG_1.png", png(grain.crop((0, 0, 900, 700)), exif=ex))     # iPhones say so in the file
    put(s / "Screenshot_2023-07-15.jpg", jpeg(grain.crop((0, 0, 801, 600))))
    put(s / "logo.png", png(screen(900, 700)))
    put(s / "camera.jpg", jpeg(screen(1920, 1080), WHEN))                # flat, but a camera took it
    put(s / "plain.jpg", jpeg(grain.crop((0, 0, 700, 640))))
    run(db, s)
    assert kinds_of(db) == {"desk.png": "screenshot", "video still.png": "screenshot", "IMG_1.png": "screenshot", "Screenshot_2023-07-15.jpg": "screenshot",
                            "logo.png": "graphic", "camera.jpg": "photo", "plain.jpg": "photo"}


def test_your_correction_sticks_and_copy_choice_works(db, tmp_path):
    s = tmp_path / "s"
    put(s / "a/logo.png", png(screen(900, 700)))
    put(s / "b/shot.png", png(screen(1920, 1080)))
    run(db, s)
    kinds_of(db)
    kinds.choose(db, [db.one("SELECT sha FROM photos WHERE name='logo.png'")], "photo")
    run(db, s)
    assert kinds_of(db)["logo.png"] == "photo"
    rels = lambda: sorted(j[2] for j in organize.plan(db, str(tmp_path / "o"))["jobs"])  # noqa: E731
    assert rels() == ["2024/02/03/logo.png", "Screenshots/2024/02/03/shot.png"]
    db.put("others", "out")
    assert rels() == ["2024/02/03/logo.png"] and organize.plan(db, str(tmp_path / "o"))["left_out"] == 1
    db.put("others", "mix")
    assert rels() == ["2024/02/03/logo.png", "2024/02/03/shot.png"]


def test_index_from_first_version_is_upgraded_in_place(db, tmp_path):
    put(tmp_path / "s/shot.png", png(screen(1920, 1080)))
    run(db, tmp_path / "s")
    with db.tx() as c:
        for col in ("kind", "kind_by", "camera", "note", "same", "few"):
            c.execute(f"ALTER TABLE photos DROP COLUMN {col}")
    again = DB(db.folder)
    assert len(kinds.unread(again)) == 1 and kinds_of(again) == {"shot.png": "screenshot"}
    again.close()


def test_delete_put_back_and_delete_for_good(db, tmp_path, held):
    s, a, b = tmp_path / "s", pic(1), pic(2)
    put(s / "one/a.jpg", a)
    put(s / "two/a copy.jpg", a)
    put(s / "z.zip", zipped({"a.jpg": a}))
    put(s / "b.jpg", b)
    run(db, s)
    organize.copy_all(db, str(tmp_path / "o"))
    before = {**tree(s), **tree(tmp_path / "o")}
    sha = hashlib.sha256(a).hexdigest()
    assert trash.preview(db, [sha])["files"] == 3
    r = trash.delete(db, [sha])
    assert (r["files"], r["zips"], r["failed"]) == (3, 1, [])
    assert sorted(tree(s)) == ["b.jpg", "z.zip"] and organize.plan(db, str(tmp_path / "o"))["count"] == 0
    run(db, s)
    assert organize.plan(db, str(tmp_path / "o"))["count"] == 0, "the zip copy must not sneak back in"
    assert trash.put_back(db, [sha])["failed"] == []
    after = {**tree(s), **tree(tmp_path / "o")}
    after.pop(organize.REPORT), before.pop(organize.REPORT)
    assert after == before and not list(held.rglob("*.jpg"))
    trash.delete(db, [sha])
    r = trash.empty(db)
    assert r["files"] == 3 and not list(held.rglob("*.jpg")) and (s / "b.jpg").read_bytes() == b


def test_delete_leaves_a_changed_file_alone(db, tmp_path, held):
    f = put(tmp_path / "s/a.jpg", pic(1))
    run(db, tmp_path / "s")
    put(f, pic(2))
    r = trash.delete(db, [hashlib.sha256(pic(1)).hexdigest()])
    assert len(r["failed"]) == 1 and f.read_bytes() == pic(2) and db.one("SELECT count(*) FROM deleted") == 0


def test_empty_refuses_anything_outside_the_holding_folder(db, tmp_path):
    f = put(tmp_path / "s/precious.jpg", pic(1))
    with db.tx() as c:
        c.execute("INSERT INTO moved(sha,batch,src,now,size,mtime,copy) VALUES('x',1,?,?,1,1,'null')", (str(f), str(f)))
    assert len(trash.empty(db)["failed"]) == 1 and f.exists()


def test_deleting_the_kept_photo_brings_its_lookalike_back(db, tmp_path, held):
    put(tmp_path / "s/a.jpg", pic(1))
    put(tmp_path / "s/b.jpg", _strip(pic(1)))
    run(db, tmp_path / "s")
    keep, drop = similar.groups(db, 100)[0]["photos"]
    similar.decide(db, [([keep], [drop])])
    assert trash.delete(db, [keep])["back"] == 1
    assert organize.plan(db, str(tmp_path / "o"))["count"] == 1


def test_real_holding_folder_is_on_the_same_drive(tmp_path):
    f = put(tmp_path / "x/a.jpg", b"a")
    spot = trash._bin_for(f)
    assert spot.name == trash.FOLDER and spot.stat().st_dev == f.stat().st_dev
    try:
        spot.rmdir()
    except OSError:
        pass


def test_system_and_program_folders_are_ignored(db, tmp_path):
    s = tmp_path / "s"
    good = ["Pictures/ok.jpg", "Windows 95 party/ok2.jpg", "Old PC/Users/me/ok3.jpg"]
    bad = ["Old PC/Windows/Web/wall.jpg", "Old PC/Program Files/App/x.jpg", "Users/me/AppData/Local/y.jpg", ".hidden/z.jpg",
           "$Recycle.Bin/q.jpg", "Game/art.jpg", "mine/private/p.jpg", "photoharness deleted/d.jpg"]
    for i, f in enumerate(good + bad):
        put(s / f, pic(100 + i))
    put(s / "Old PC/Windows/System32/k.txt", b"")
    for n in ("a.dll", "b.dll", "c.dll", "game.exe"):
        put(s / "Game" / n, b"")
    put(s / "backup.zip", zipped({"C/Windows/System32/k.txt": b"", "C/Windows/Web/w.jpg": pic(300), "C/Program Files/i.jpg": pic(301), "C/me/ok4.jpg": pic(302)}))
    skip = [str(s / "mine/private")]
    run(db, s, skip=skip)
    names = lambda: {r[0] for r in db.q("SELECT name FROM copies")}  # noqa: E731
    assert names() == {"ok.jpg", "ok2.jpg", "ok3.jpg", "ok4.jpg"}
    assert db.one("SELECT why FROM ignored WHERE path LIKE '%Game'") == "A program's own files"
    run(db, s, skip=skip, allow=[str(s / "Game")])
    assert "art.jpg" in names()
    run(db, s, str(s / "Users/me/AppData/Local"), skip=skip)   # picking a folder yourself always wins
    assert "y.jpg" in names() and "art.jpg" not in names()


# --- approving in batches -------------------------------------------------------------------------
def settled(app):
    for _ in range(200):
        if not app.job["running"]:
            assert "error" not in app.job, app.job
            return app.job.get("result")
        time.sleep(.02)
    raise AssertionError("still running")


@pytest.fixture
def mixed(db, tmp_path, held):
    s, shot = tmp_path / "s", screen(1920, 1080)
    put(s / "a/shot.png", png(shot))
    put(s / "b/shot copy.png", png(shot))                         # exact copy
    put(s / "c/shot saved again.png", png(shot, compress_level=1))  # same pixels, different file
    put(s / "Screenshot other.png", png(screen(1170, 2532).rotate(90, expand=True).convert("L").convert("RGB")))
    put(s / "p.jpg", pic(1))
    put(s / "p nodetails.jpg", _strip(pic(1)))
    run(db, s)
    kinds.settle(db)
    return web.App(db), s


def test_nonphotos_group_all_copies_and_delete_by_default(mixed, db):
    app, s = mixed
    d = app.groups(95, 5, "screenshot")
    assert [g["size"] for g in d["groups"]] == [2, 1] and d["pictures"] == 3
    drop = [[p["sha"] for p in g["photos"]] for g in d["groups"]]
    app.approve({"kind": "screenshot", "groups": [{"keep": [], "drop": drop[0]}, {"keep": drop[1], "drop": []}]})
    r = settled(app)
    assert (r["photos"], r["files"]) == (2, 3) and not list(s.rglob("shot*.png"))
    assert (s / "Screenshot other.png").exists() and app.groups(95, 5, "screenshot")["total"] == 0, "kept ones aren't asked about again"
    trash.put_back(db, drop[0])
    similar.undo(db, r["kept"])
    assert len(list(s.rglob("*.png"))) == 4 and app.groups(95, 5, "screenshot")["total"] == 2


def test_photos_keep_one_and_never_mix_with_nonphotos(mixed, db):
    app, s = mixed
    d = app.groups(80, 5, "photo")
    assert d["total"] == 1 and {p["kind"] for p in d["groups"][0]["photos"]} == {"photo"}
    keep, drop = [p["sha"] for p in d["groups"][0]["photos"]]
    with pytest.raises(ValueError):
        app.approve({"kind": "photo", "groups": [{"keep": [], "drop": [keep, drop]}]})
    with pytest.raises(ValueError):  # a photo must never slip into a batch that deletes
        app.approve({"kind": "screenshot", "groups": [{"keep": [], "drop": [drop]}]})
    before = tree(s)
    app.approve({"kind": "photo", "groups": [{"keep": [keep], "drop": [drop]}]})
    assert tree(s) == before and app.groups(80, 5, "photo")["total"] == 0


def test_review_settings_are_remembered(db):
    app = web.App(db)
    assert (app.state()["batch"], app.state()["match"]) == (5, 95)
    app.settings({"batch": 10, "match": 88})
    app.settings({"batch": 7})
    assert (web.App(db).state()["batch"], web.App(db).state()["match"]) == (10, 88)


def test_tall_and_wide_screenshots_are_not_grouped(db, tmp_path):
    put(tmp_path / "s/Screenshot a.png", png(screen(1920, 1080)))
    put(tmp_path / "s/Screenshot b.png", png(screen(1920, 1080).resize((1170, 2532))))
    run(db, tmp_path / "s")
    kinds.settle(db)
    assert db.one("SELECT count(*) FROM pairs") == 1 and len(similar.groups(db, 80, "screenshot")) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="Linux and macOS list drives from folders")
def test_a_locked_folder_does_not_hide_the_drives_after_it(tmp_path, monkeypatch):
    for n in ("a-locked", "b-photos", "c-empty"):
        (tmp_path / n).mkdir()
    (tmp_path / "b-photos" / "x.jpg").write_bytes(b"x")
    real = os.scandir

    def scandir(p="."):
        p = str(p)
        if p == "/media":
            return real(tmp_path)
        if p.startswith(("/mnt", "/media", "/run/media", "/Volumes")) or p.endswith("a-locked"):
            raise PermissionError(13, "Permission denied")
        return real(p)
    monkeypatch.setattr(web.os, "scandir", scandir)
    assert [d["name"] for d in web.drives()] == ["Home folder", "b-photos"]


def test_windows_leftovers_are_skipped_at_the_top_of_any_drive(tmp_path, monkeypatch):
    drive = tmp_path / "Data"
    assert not scan.system_folder("Recovery", str(drive))
    monkeypatch.setattr(scan.os.path, "ismount", lambda p: str(p) == str(drive))
    assert scan.system_folder("Recovery", str(drive)) and not scan.system_folder("Recovery", str(drive / "Trips"))


def test_folder_example_suits_this_computer():
    with pytest.raises(ValueError) as e:
        organize.check_dest("Photos")
    assert ("D:\\" in str(e.value)) == (os.name == "nt")
