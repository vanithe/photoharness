# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""Starts the built app on made-up pictures to check that it really runs. No real photos are involved.

python packaging/smoke_test.py PATH_TO_APP
"""
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

from PIL import Image, ImageDraw

app = sys.argv[1]
work = Path(tempfile.mkdtemp())
data, found, dest = work / "index", work / "photos", work / "sorted"
found.mkdir()


def picture(seed):
    im = Image.new("RGB", (800, 600), (seed * 40 % 255, 120, 200))
    d = ImageDraw.Draw(im)
    for i in range(40):
        d.ellipse([(i * 37 * seed) % 800, (i * 53) % 600, (i * 37 * seed) % 800 + 60, (i * 53) % 600 + 60], fill=(i * 6 % 255, seed * 30 % 255, 90))
    return im


for n in range(3):
    ex = Image.Exif()
    ex[271] = "Test camera"  # camera details mark it as a photo, not a drawing
    ex.get_ifd(0x8769)[36867] = f"2021:0{n + 1}:15 10:00:00"
    b = io.BytesIO()
    picture(n + 1).save(b, "JPEG", exif=ex)
    (found / f"IMG_{n}.jpg").write_bytes(b.getvalue())
(found / "copy of IMG_0.jpg").write_bytes((found / "IMG_0.jpg").read_bytes())


def ph(*args):
    r = subprocess.run([app, "--data", str(data), *args], capture_output=True, text=True, timeout=300)
    print(f"$ photoharness {' '.join(args)}\n{r.stdout}{r.stderr}")
    if r.returncode:
        sys.exit(f"exit code {r.returncode}")
    return r.stdout


assert ph("--version").strip()
assert "4 photo files, 3 different photos, 1 exact duplicates." in ph("scan", str(found))
ph("copy", str(dest), "--yes")
got = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*.jpg"))
assert got == ["2021/01/15/IMG_0.jpg", "2021/02/15/IMG_1.jpg", "2021/03/15/IMG_2.jpg"], got

web = subprocess.Popen([app, "--data", str(data), "web", "--port", "0", "--no-browser"], stdout=subprocess.PIPE, text=True)
try:
    url, start = None, time.time()
    while not url and time.time() - start < 60:
        line = web.stdout.readline()
        m = re.search(r"http://127\.0\.0\.1:\d+/\?key=\S+", line)
        url = m and m.group()
    assert url, "the app never printed its address"
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    page = op.open(url).read().decode()
    assert "photoharness" in page
    base = url.split("/?")[0]
    assert len(op.open(base + "/app.js").read()) > 1000 and len(op.open(base + "/fonts/atkinson-400.woff2").read()) > 1000
    state = json.loads(op.open(base + "/api/state").read())
    assert state["distinct"] == 3 and state["heic"], state
    print("The app's page, script, fonts and HEIC support all work.")
finally:
    web.terminate()
print("Smoke test passed.")
