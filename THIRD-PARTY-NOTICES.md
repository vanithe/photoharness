# Copyright and third-party notices

**photoharness** is Copyright (c) 2026 Michael Foresto and released under the [MIT License](LICENSE).
You can use, change and share it for free, including in other projects, as long as the copyright notice and license
text stay with it.

photoharness is built on the work of others. Their software keeps its own copyright and license:

| Part | What it's used for | License |
|---|---|---|
| [Atkinson Hyperlegible](https://www.brailleinstitute.org/freefont/) font, Copyright 2020 Braille Institute of America, Inc. | Body text in the app | [SIL Open Font License 1.1](src/photoharness/fonts/LICENSE-atkinson.txt) |
| [Gabarito](https://github.com/naipefoundry/gabarito) font, Copyright 2023 The Gabarito Project Authors | Headings in the app | [SIL Open Font License 1.1](src/photoharness/fonts/LICENSE-gabarito.txt) |
| [Pillow](https://python-pillow.github.io/) | Opening and resizing pictures | MIT-CMU |
| [NumPy](https://numpy.org/) | Comparing pictures | BSD-3-Clause |
| [ExifRead](https://github.com/ianare/exif-py) | Reading camera dates | BSD-3-Clause |
| [pi-heif](https://github.com/bigcat88/pillow_heif), with libheif and libde265 | Reading iPhone HEIC photos | BSD-3-Clause; its bundled libraries are LGPL-3.0 |
| [rawpy](https://github.com/letmaik/rawpy), with LibRaw (optional) | Previewing camera RAW files | MIT; LibRaw is LGPL-2.1 or CDDL-1.0 |
| [Python](https://www.python.org/) | Runs the app | Python Software Foundation License |
| [PyInstaller](https://pyinstaller.org/) (Windows app only) | Packs the app into `photoharness.exe` | GPL-2.0 with an exception that allows this use |
| [Inno Setup](https://jrsoftware.org/isinfo.php) (Windows app only) | Makes the installer | Inno Setup License |

The Windows installer also copies each bundled package's own license files into a `licenses` folder next to
`photoharness.exe`, with a list in `licenses\THIRD-PARTY.txt`.

The LGPL libraries are separate files inside the app's folder, so they can be swapped for other versions.
Their source code is linked from `licenses\pi_heif-LICENSES_bundled.txt`.

The pictures in `docs/` and those made by `scripts/demo.py` are drawn by the program itself. They aren't anyone's photos.
