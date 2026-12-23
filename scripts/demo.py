# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""Builds a made-up photo collection (drawn, not photographed) and opens the app on it.

python scripts/demo.py [folder]     nothing here comes from anyone's real photos
"""
from __future__ import annotations

import io
import json
import math
import os
import random
import sys
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

SKIES = [((255, 170, 110), (90, 70, 130)), ((170, 215, 240), (60, 130, 200)), ((250, 205, 160), (150, 140, 190)), ((35, 45, 85), (12, 16, 38)), ((205, 220, 225), (140, 160, 175))]
LANDS = [(52, 92, 70), (96, 120, 60), (120, 88, 60), (60, 78, 108), (150, 118, 78), (84, 60, 92)]


def picture(seed: int, w=1600, h=1200, nudge=0) -> Image.Image:
    r = random.Random(seed)
    low, high = r.choice(SKIES)
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)
    for y in range(h):
        t = min(1, y / (h * .7))
        d.line([(0, y), (w, y)], fill=tuple(int(b + (a - b) * t) for a, b in zip(low, high)))
    x, y, s = r.uniform(.15, .85) * w + nudge * 14, r.uniform(.12, .4) * h, r.uniform(.04, .09) * w
    d.ellipse([x - s, y - s, x + s, y + s], fill=(255, 240, 205))
    land, kind = r.choice(LANDS), r.choice(["hills", "sea", "town", "trees"])
    for layer in range(4):
        base, amp = h * (.48 + layer * .13), h * r.uniform(.03, .13)
        p1, p2, f1, f2 = r.uniform(0, 6), r.uniform(0, 6), r.uniform(1, 3), r.uniform(4, 8)
        c = tuple(max(0, int(v * (1.35 - layer * .27))) for v in land)
        if kind == "sea" and layer < 3:
            c, amp = tuple(int(v * (1.1 - layer * .15)) for v in (70, 130, 165)), h * .006
        ridge = [(px, base + amp * (math.sin(p1 + f1 * px / w * 6.28) + .4 * math.sin(p2 + f2 * px / w * 6.28))) for px in range(0, w + 9, 8)]
        d.polygon([(0, h), *ridge, (w, h)], fill=c)
        if kind == "town" and layer in (1, 2):
            for _ in range(11):
                bx, bw, bh = r.uniform(0, w), r.uniform(.03, .07) * w, r.uniform(.08, .26) * h
                d.rectangle([bx, base - bh, bx + bw, base + amp * 2], fill=tuple(int(v * r.uniform(.6, 1)) for v in (190, 150, 130)))
                for wy in range(int(base - bh + 14), int(base - 10), 34):
                    for wx in range(int(bx + 10), int(bx + bw - 12), 26):
                        d.rectangle([wx, wy, wx + 10, wy + 15], fill=(255, 226, 150) if r.random() < .6 else (70, 70, 85))
        if kind in ("trees", "hills") and layer >= 1:
            for _ in range(16 if kind == "trees" else 4):
                tx, th = r.uniform(0, w) + nudge * 6 * layer, h * r.uniform(.06, .12) * layer
                ty = base + amp
                d.polygon([(tx - th * .28, ty), (tx + th * .28, ty), (tx, ty - th)], fill=tuple(int(v * .72) for v in c))
    if kind == "sea":
        bx, by = r.uniform(.2, .8) * w + nudge * 20, h * .68
        d.polygon([(bx - 90, by), (bx + 90, by), (bx + 60, by + 34), (bx - 60, by + 34)], fill=(120, 50, 45))
        d.polygon([(bx, by - 150), (bx, by - 8), (bx + 84, by - 8)], fill=(250, 245, 235))
    noise = Image.frombytes("L", (w // 2, h // 2), r.randbytes((w // 2) * (h // 2))).resize((w, h)).convert("RGB")
    return Image.blend(im.filter(ImageFilter.GaussianBlur(.8)), noise, .05)


def jpeg(im: Image.Image, when: datetime | None = None, q=90) -> bytes:
    ex = Image.Exif()
    if when:
        ex[271], ex[272] = "Demo", "Pretend Camera"
        ex.get_ifd(0x8769)[36867] = when.strftime("%Y:%m:%d %H:%M:%S")
    b = io.BytesIO()
    im.save(b, "JPEG", quality=q, exif=ex)
    return b.getvalue()


def put(path: Path, data: bytes, when: datetime) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (when.timestamp(),) * 2)


def build(base: Path) -> list[Path]:
    r = random.Random(7)
    laptop, usb, zips = base / "Old laptop", base / "USB stick", base / "Downloads"
    zips.mkdir(parents=True, exist_ok=True)
    inner = io.BytesIO()
    with zipfile.ZipFile(zips / "takeout-20240301T101500Z-001.zip", "w") as tk, zipfile.ZipFile(zips / "Phone backup.zip", "w") as ph, zipfile.ZipFile(inner, "w") as deep:
        n = 2040
        for year, trips in {2019: 3, 2021: 4, 2022: 3, 2023: 5}.items():
            for _ in range(trips):
                day0 = datetime(year, r.randint(1, 12), r.randint(1, 26), 9)
                for _ in range(r.randint(3, 6)):
                    n += 1
                    when = day0 + timedelta(days=r.randint(0, 2), minutes=r.randint(0, 600))
                    im = picture(n)
                    data, name = jpeg(im, when), f"IMG_{n}.jpg"
                    put(laptop / "Pictures" / str(year) / name, data, when)
                    if r.random() < .5:
                        put(usb / "DCIM" / name, data, when + timedelta(days=400))   # exact duplicate
                    if r.random() < .4:
                        ph.writestr(f"Camera/{name}", data)                          # exact duplicate in a zip
                    if r.random() < .16:
                        small = im.resize((1024, 768))
                        put(usb / "From email" / f"{name[:-4]}_small.jpg", jpeg(small, None, 72), when + timedelta(days=30))
                    if r.random() < .12:
                        put(laptop / "Pictures" / str(year) / f"IMG_{n}_2.jpg", jpeg(picture(n, nudge=1), when + timedelta(seconds=2)), when)
                    if r.random() < .1:
                        put(usb / "Edited" / f"{name[:-4]}-bright.jpg", jpeg(ImageEnhance.Brightness(im).enhance(1.15), when), when)
                    if r.random() < .1:
                        put(usb / "No details" / name, _strip(data), when + timedelta(days=90))
        for i in range(4):   # Google Takeout: the date is only in the .json beside the photo
            when = datetime(2020, 8, 9 + i // 2, 15, i)
            tk.writestr(f"Takeout/Google Photos/Photos from 2020/beach-{i}.jpg", jpeg(picture(900 + i)))
            tk.writestr(f"Takeout/Google Photos/Photos from 2020/beach-{i}.jpg.supplemental-metadata.json",
                        json.dumps({"title": f"beach-{i}.jpg", "photoTakenTime": {"timestamp": str(int(when.timestamp()))}}))
        for i in range(3):
            deep.writestr(f"PXL_2018122{i}_101112.jpg", jpeg(picture(950 + i)))
        ph.writestr("older/2018 holidays.zip", inner.getvalue() if deep.close() is None else b"")
    for i in range(5):
        when, b = datetime(2023, 3 + i, 4, 20, i), io.BytesIO()
        screen(i, *((1170, 2532) if i % 2 else (1920, 1080))).save(b, "PNG")
        put(laptop / "Pictures/Screenshots" / f"Screenshot {when:%Y-%m-%d %H%M%S}.png", b.getvalue(), when)
        b = io.BytesIO()
        screen(40 + i, 900, 700).save(b, "PNG")
        put(zips / f"diagram {i + 1}.png", b.getvalue(), when)
    put(laptop / "Program Files/Pretend App/splash.jpg", jpeg(picture(992)), datetime(2020, 1, 1))
    put(zips / "scan0001.jpg", jpeg(picture(990)), datetime(1985, 1, 1))
    put(zips / "broken.jpg", jpeg(picture(991))[:9000], datetime(2022, 5, 5))
    (zips / "Wedding album.zip").write_bytes((zips / "Phone backup.zip").read_bytes()[:50_000])
    return [laptop, usb, zips]


def screen(seed: int, w: int, h: int) -> Image.Image:
    """A pretend app window: flat panels, rows and one picture."""
    r = random.Random(seed)
    tint = r.choice([(38, 98, 168), (32, 122, 92), (150, 62, 88), (60, 60, 72)])
    im = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, w, h // 12], fill=tint)
    for i in range(9):
        y = h // 7 + i * h // 11
        d.rounded_rectangle([w // 20, y, w // 20 + int(w * r.uniform(.3, .85)), y + h // 28], 12, fill=(222, 229, 234) if i % 3 else tint)
    return im


def _strip(data: bytes) -> bytes:
    """The same pixels with the camera details removed, without re-compressing."""
    i, out = 2, bytearray(data[:2])
    while data[i + 1] != 0xDA:
        size = int.from_bytes(data[i + 2:i + 4], "big") + 2
        if data[i + 1] != 0xE1:
            out += data[i:i + size]
        i += size
    return bytes(out + data[i:])


if __name__ == "__main__":
    from photoharness.cli import main
    base = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="photoharness-demo-"))
    places = build(base / "photos")
    print("Made-up photos are in", base)
    main(["--data", str(base / "index"), "scan", *map(str, places)])
    main(["--data", str(base / "index"), "web", "--port", "8791"])
