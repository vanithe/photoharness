# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Michael Foresto
"""Copies the license of every package the Windows app bundles into one folder, for the installer to ship.

python packaging/collect_licenses.py OUT_FOLDER
"""
import re
import shutil
import sys
from importlib import metadata
from pathlib import Path

LOOKS_LIKE = re.compile(r"(?i)(licen[cs]e|copying|notice|authors)")
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
lines = ["Third-party software bundled with photoharness for Windows", "", "Each package's own license files are in this folder.", ""]


def key(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


installed = {key(d.metadata["Name"]): d for d in metadata.distributions()}
todo, seen = ["photoharness", "rawpy"], set()  # what the app runs on, and everything those need in turn
while todo:
    name = key(todo.pop())
    if name in seen or name not in installed:
        continue
    seen.add(name)
    for req in installed[name].requires or []:
        if "extra ==" not in req:
            todo.append(re.match(r"[A-Za-z0-9._-]+", req).group())
for name in sorted(seen - {"photoharness"}):
    d = installed[name]
    lic = d.metadata.get("License-Expression") or d.metadata.get("License") or ""
    if not lic or len(lic) > 80:
        lic = ", ".join(c.split("::")[-1].strip() for c in d.metadata.get_all("Classifier") or [] if c.startswith("License")) or "see its files here"
    lines.append(f"- {d.metadata['Name']} {d.version}: {lic}")
    for f in d.files or []:
        if LOOKS_LIKE.search(f.name) and ".dist-info" in str(f):
            src = Path(d.locate_file(f))
            if src.is_file():
                shutil.copyfile(src, out / f"{d.metadata['Name']}-{f.name}")
lines += ["", "Python itself: Python Software Foundation License, https://docs.python.org/3/license.html",
          "The app is packed with PyInstaller, whose license allows this: https://pyinstaller.org/en/stable/license.html"]
(out / "THIRD-PARTY.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\n".join(lines))
