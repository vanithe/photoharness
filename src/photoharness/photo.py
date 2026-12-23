# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""Reading one photo: its fingerprints, its date, its thumbnail."""
from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime, timedelta

import exifread
import numpy as np
from PIL import Image, ImageOps

pillow_heif = None  # whichever HEIC reader is installed; the name stays for older code
for _name in ("pi_heif", "pillow_heif"):  # pi-heif only reads, which is all this needs, and carries no GPL parts
    try:
        pillow_heif = __import__(_name)
        pillow_heif.register_heif_opener()
        break
    except ImportError:  # HEIC photos are still gathered, just without a preview
        pillow_heif = None
try:
    import rawpy
except ImportError:  # camera RAW files are still gathered, just without a preview
    rawpy = None

Image.MAX_IMAGE_PIXELS = 500_000_000  # room for big panoramas, still a guard against bombs

RAW = {".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng", ".orf", ".rw2", ".raf", ".pef", ".srw", ".x3f"}
HEIF = {".heic", ".heif", ".avif"}
PHOTOS = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".mpo"} | HEIF | RAW
VIDEOS = {".mp4", ".mov", ".avi", ".m4v", ".mkv", ".wmv", ".3gp", ".mts", ".m2ts", ".mpg", ".mpeg", ".webm"}
FIRST_YEAR = 1900        # earliest believable date inside a photo (scans can be back-dated)
FIRST_FILE_YEAR = 1990   # earliest believable date from a file name or file system


def iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%S") if d.year >= 1000 else ""


def believable(d: datetime, first: int) -> bool:
    return first <= d.year and d <= datetime.now() + timedelta(days=1)


def parse_exif(text) -> datetime | None:
    m = re.match(r"\s*(\d{4})[:\-/](\d\d)[:\-/](\d\d)(?:[ T](\d\d):(\d\d):(\d\d))?", str(text or ""))
    if not m:
        return None
    try:
        d = datetime(*(int(x or 0) for x in m.groups()))
    except ValueError:
        return None
    return d if believable(d, FIRST_YEAR) else None


NAME_DATE = re.compile(r"(?<!\d)((?:19|20)\d\d)([-_. ]?)(0[1-9]|1[0-2])\2(0[1-9]|[12]\d|3[01])(?:[-_. T]?([01]\d|2[0-3])[-_.:h]?([0-5]\d)[-_.:m]?([0-5]\d)\d{0,3})?(?!\d)")


def name_date(name: str) -> str:
    """IMG_20230715_142233.jpg, 2023-07-15 14.22.33.png, IMG-20230715-WA0004.jpg and friends."""
    for m in NAME_DATE.finditer(name):
        y, _, mo, d, h, mi, s = m.groups()
        try:
            when = datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0))
        except ValueError:
            continue
        if believable(when, FIRST_FILE_YEAR):
            return iso(when)
    return ""


def file_date(mtime: float | None) -> str:
    try:
        d = datetime.fromtimestamp(mtime or 0)
    except (OverflowError, OSError, ValueError):
        return ""
    return iso(d) if believable(d, FIRST_FILE_YEAR) else ""


def exif_dates(im: Image.Image | None, data: bytes, ext: str) -> tuple[str, str]:
    """(date, kind): 'taken' is the camera's own date, 'edited' only the last-saved date."""
    taken = saved = None
    if im is not None:
        try:
            ex = im.getexif()
            sub = ex.get_ifd(0x8769)
            taken = parse_exif(sub.get(36867)) or parse_exif(sub.get(36868))
            saved = parse_exif(ex.get(306))
        except Exception:  # damaged metadata must never lose the photo
            pass
    if not taken and (ext in RAW or im is None):
        try:
            tags = exifread.process_file(io.BytesIO(data), details=False)
            taken = parse_exif(tags.get("EXIF DateTimeOriginal")) or parse_exif(tags.get("EXIF DateTimeDigitized"))
            saved = saved or parse_exif(tags.get("Image DateTime"))
        except Exception:
            pass
    if taken:
        return iso(taken), "taken"
    return (iso(saved), "edited") if saved else ("", "")


def open_raw(data: bytes) -> Image.Image:
    with rawpy.imread(io.BytesIO(data)) as raw:
        try:
            t = raw.extract_thumb()
            if t.format == rawpy.ThumbFormat.JPEG:
                return Image.open(io.BytesIO(t.data))
        except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError):
            pass
        return Image.fromarray(raw.postprocess(half_size=True, use_camera_wb=True))


def pixel_hash(im: Image.Image, frames: int) -> str | None:
    """The same for two files only when every pixel (and the color profile) matches."""
    if frames > 1 and im.format != "MPO":
        return None  # animations: the first frame doesn't speak for the rest
    h = hashlib.sha256(f"{im.mode}{im.size}".encode())
    h.update(hashlib.sha256(im.info.get("icc_profile") or b"").digest())
    if im.mode == "P":
        h.update(repr((im.getpalette(), im.info.get("transparency"))).encode())
    h.update(im.tobytes())
    return h.hexdigest()


def flat(im: Image.Image) -> Image.Image:
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        out = Image.new("RGB", im.size, "white")
        out.paste(im, mask=im.getchannel("A"))
        return out
    if im.mode.startswith("I") or im.mode == "F":  # 16-bit scans: stretch to 8 bits
        a = np.asarray(im, dtype=np.float32)
        a = (a - a.min()) * (255.0 / max(float(a.max() - a.min()), 1.0))
        return Image.fromarray(a.astype(np.uint8)).convert("RGB")
    return im.convert("RGB")


def looks(rgb: Image.Image) -> tuple[bytes, bytes]:
    """A 256-bit outline of light and dark, plus an 8x8 color sketch."""
    small = rgb.resize((256, 256), Image.Resampling.BOX) if min(rgb.size) > 256 else rgb
    g = np.asarray(small.convert("L").resize((17, 16), Image.Resampling.LANCZOS), dtype=np.int16)
    bits = np.packbits(g[:, 1:] > g[:, :-1]).tobytes()
    return bits, np.asarray(small.resize((8, 8), Image.Resampling.BOX), dtype=np.uint8).tobytes()


def clues(im: Image.Image) -> tuple[str, str]:
    """(camera, note): what the file says about where it came from."""
    try:
        ex = im.getexif()
        sub = ex.get_ifd(0x8769)
        said = f"{ex.get(270, '')} {sub.get(37510, '')}".replace("\\x00", "").replace("\0", "")
        if "screenshot" in said.lower():
            return "", "screenshot"
        make = f"{ex.get(271) or ''} {ex.get(272) or ''}".strip(" \0")
        return make or ("yes" if sub.get(33434) or sub.get(33437) else ""), ""
    except Exception:  # noqa: BLE001 - damaged metadata
        return "", ""


def evenness(rgb: Image.Image) -> tuple[float, float]:
    """How much of the picture is perfectly even, and how much of it is just three colors."""
    a = np.asarray(rgb)
    a = a[:: max(1, len(a) // 400)]
    if a.shape[1] < 2:
        return 0.0, 0.0
    same = float((a[:, 1:] == a[:, :-1]).all(axis=2).mean())
    colors = np.sort(np.bincount(((a >> 4).astype(np.int32) @ np.array([256, 16, 1])).ravel(), minlength=4096))[::-1]
    return same, float(colors[:3].sum() / colors.sum())


def signals(data: bytes) -> dict:
    im = Image.open(io.BytesIO(data))
    camera, note = clues(im)
    if im.format != "MPO" and getattr(im, "n_frames", 1) > 1 and im.format in ("GIF", "WEBP", "PNG"):
        note = note or "animation"
    same, few = evenness(flat(im))
    return {"camera": camera, "note": note, "same": same, "few": few}


class TooSmall(Exception):
    pass


def read(data: bytes, ext: str, min_px: int, sha: str, thumb_path) -> dict:
    """Everything worth knowing about a photo. Never raises for a damaged file."""
    out = dict(sha=sha, size=len(data), ext=ext, w=0, h=0, status="ok", pixel=None, dhash=None, color=None, camera="", note="", same=None, few=None)
    im = None
    try:
        if ext in RAW:
            if rawpy is None:
                raise LookupError
            im = open_raw(data)
        else:
            if ext in HEIF and pillow_heif is None and ext != ".avif":
                raise LookupError
            im = Image.open(io.BytesIO(data))
        if max(im.size) < min_px and ext not in RAW:
            raise TooSmall
        frames = getattr(im, "n_frames", 1)
        out["exif_date"], out["exif_kind"] = exif_dates(im, data, ext)
        out["camera"], out["note"] = clues(im)
        if frames > 1 and im.format in ("GIF", "WEBP", "PNG"):
            out["note"] = out["note"] or "animation"
        im.load()
        fmt, info = im.format, im.info
        turned = ImageOps.exif_transpose(im)
        turned.format = fmt
        if "icc_profile" in info:
            turned.info["icc_profile"] = info["icc_profile"]
        out["w"], out["h"] = turned.size
        if ext not in RAW:  # a RAW file's preview is not the photo itself
            out["pixel"] = pixel_hash(turned, frames)
        rgb = flat(turned)
        out["dhash"], out["color"] = looks(rgb)
        out["same"], out["few"] = evenness(rgb)
        rgb.thumbnail((420, 420))
        thumb_path.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(thumb_path, "JPEG", quality=82)
    except TooSmall:
        raise
    except LookupError:
        out["status"] = "noview"
    except Exception:
        out["status"] = "noview" if ext in RAW else "unreadable"
        out.update(pixel=None, dhash=None, color=None)
    if "exif_date" not in out:
        out["exif_date"], out["exif_kind"] = exif_dates(None, data, ext)
    return out


def preview(data: bytes, ext: str, box: int = 1800) -> bytes:
    im = open_raw(data) if ext in RAW and rawpy else Image.open(io.BytesIO(data))
    im = flat(ImageOps.exif_transpose(im))
    im.thumbnail((box, box))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return buf.getvalue()
