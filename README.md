<h1 align="center">photoharness</h1>

<p align="center">
  <b>Every photo you own, once, in order.</b><br>
  Finds photos across your drives and zip files, removes the duplicates, and files the rest by year, month and day.<br>
  Free, open source, and it runs only on your own computer.
</p>

![The library, with sample photos from each year](docs/library.jpg)

## What it does

1. **Finds** photos in the drives and folders you pick, including inside zips, and zips inside zips.
2. **Matches** exact duplicates for you, then lets you loosen a slider and pick look-alikes by hand.
3. **Separates** screenshots, graphics and documents from real photos.
4. **Shows** sample photos for every year, month and day before anything is copied.
5. **Copies** one of each into `2023/07/15/`, and checks every copy against the original.

**Searching, sorting and copying never touch your originals.** The only thing that does is the Delete button, and that
works in two steps, so you can change your mind.

![Checking look-alikes by hand](docs/duplicates.jpg)

## Get started

### Windows 10 or 11 (easiest)

1. Go to the [latest release](https://github.com/vanithe/photoharness/releases/latest) and download
   `photoharness-setup-0.3.1.exe` (the number may be newer).
2. Double-click it. If Windows says **"Windows protected your PC"**, click **More info**, then **Run anyway**.
   This shows because the free app isn't signed with a paid certificate yet.
3. Click through the installer. It installs for you alone and never asks for an administrator password.
4. Open **photoharness** from the Start menu. A black window opens with the app's address, and the app opens in
   your browser. Keep the black window open while you use it, and close it when you're done.

You don't need Python. To remove it later, use **Settings > Apps**. Uninstalling leaves your photos and choices alone.

### Windows, from the code

If you'd rather run the code itself, install [Python 3.11 or newer](https://www.python.org/downloads/windows/)
(leave **py launcher** ticked), then:

1. On this page, click the green **Code** button, then **Download ZIP**, and unzip it.
2. Double-click `start-windows.bat`. The first time, it spends a minute or two setting up.

### Linux

You need Python 3.11 or newer. In a terminal:

```bash
git clone https://github.com/vanithe/photoharness && cd photoharness
./start-linux.sh --menu
```

The first run spends a minute or two setting up inside that folder, then adds **photoharness** to your apps menu. Open it
there, or run `./start-linux.sh`. Keep the terminal window open while you use it, and close it when you're done.
Drives show up once they're open in your file manager.

### macOS

You need Python 3.11 or newer. In a terminal:

```bash
git clone https://github.com/vanithe/photoharness && cd photoharness
python3 -m venv .venv && .venv/bin/pip install -e ".[raw]"
.venv/bin/ph
```

On a Windows PC with WSL, use the Windows installer instead: reading drives through WSL is much slower.

### Your first run

1. **Find photos:** tick the drives or folders to search, then press **Find my photos**. Try one folder first.
2. **Duplicates:** check the look-alike groups and approve them. Exact copies are already handled for you.
3. **Library:** see how your year, month and day folders will look.
4. **Copy to folders:** choose an empty folder on a drive with room, such as `D:\Photos` or `/media/you/Drive/Photos`, then press **Copy**.

Nothing is moved or deleted until you press **Delete** or approve a batch of screenshots, and even then you can put things back until you choose **Delete for good**.

**Just looking?** `python scripts/demo.py` opens it on a made-up photo collection. The pictures on this page come from there.

## How sure is "duplicate"?

| Setting | What has to match | Who decides |
|---|---|---|
| Exact | Every byte of the file (same SHA-256) | Handled for you |
| Same picture | Every pixel, though the date, location or other hidden details may differ | You, in groups or all at once |
| 99% to 80% alike | The overall picture: resized, re-saved, brightened, burst shots | You, one group or 5 or 10 at a time |

Only the first row is automatic, because it's the only one with no judgment in it. Below that, percentages measure
how alike two pictures look. They aren't the odds that one is a duplicate, so two frames of a burst can score 98%.
Everything you set aside can be undone or brought back.

## Photos, screenshots and everything else

![Screenshots, separated from photos](docs/not-photos.jpg)

A picture counts as a screenshot or graphic because of its name, a note the phone left inside it, its size (an exact
screen size), or how perfectly even its colors are. Anything with camera details counts as a photo, unless its name or that
note says screenshot. It's a good guess, not a certainty: you can correct any of them, and your correction sticks. When
copying, they go in their own folders, get left out, or mix in with the photos, whichever you choose.

## Approving in batches

Look-alikes come up in groups, with an answer already filled in:

- **Photos:** keep the best one, set aside the rest. At least one always stays.
- **Screenshots, graphics and documents:** delete every copy, including exact copies in other places.

Change any answer you like, then approve 5 or 10 groups with one press, or go one at a time. Every approval can be undone.

## Deleting

1. **Delete** moves every loose copy of a picture to a `photoharness deleted` folder on the same drive. **Put back** returns them.
2. **Delete for good** empties that folder and frees the space. This can't be undone.

A file that changed since the last search is left alone. Copies inside zips can't be removed, but they're left out from then
on. It uses its own folder because Windows skips the Recycle Bin on many USB sticks and network drives.

## Folders it ignores

Windows itself, `Program Files`, `ProgramData`, `AppData`, Steam games, hidden folders, and any folder holding an installed
program, even inside an old drive's backup. Inside zips it goes by folder names. The app lists the folders it skipped, with a
**Look in here** button for each. You can add folders of your own to ignore.

## How it picks a date

The first of these that exists, looking across every copy of the photo:

1. The date the camera recorded
2. Google Takeout's `.json` file, even when it's in a different zip of the same export
3. A date in the file name, such as `IMG_20230715_142233.jpg`
4. The date the photo was last edited
5. The file's own date, which is often just when it was last copied

Dates from 4 and 5 are marked as guesses. Photos with no believable date go in `Undated`, and damaged ones in `Could not open`.

## Good to know

- **Formats:** JPEG, PNG, HEIC, AVIF, WebP, TIFF, GIF, BMP, and most camera RAW files. Archives: zip and tar.
- **Not yet:** videos are counted but not copied. 7z, rar and password-protected zips are listed so you can unpack them.
- **Left out on purpose:** pictures under 256 pixels (adjustable) and online-only cloud files, which opening would download.
- **Stopping is safe.** Start again and it skips what it has already read.
- **A report** in your new folder, `photoharness report.csv`, lists every original and where it went.
- **Room needed:** space for one copy of each photo, plus thumbnails.

## Privacy

There's no account, no upload and no tracking. The app is a page served to this computer only, behind a link that changes
each time it starts. The index and thumbnails stay in `%LOCALAPPDATA%\photoharness` on Windows or
`~/.local/share/photoharness` elsewhere. Delete that folder to forget everything.

## From the terminal

```bash
ph scan D:\ E:\ "C:\Users\me\Pictures"   # find photos and duplicates
ph copy D:\Photos                        # show the plan
ph copy D:\Photos --yes                  # do it
ph web                                   # the app
```

## What's next

- [ ] AI that runs on your own computer: search by what's in the picture, name a day ("beach, birthday"), suggest the sharpest of a burst
- [ ] Watch a folder and file new photos as they arrive
- [ ] Videos and Live Photos
- [ ] Fix a wrong date by hand

## Helping out

Bug reports and ideas are welcome in Issues. To work on the code: `pip install -e ".[dev]"`, then `pytest`.
Please don't attach personal photos to an issue; `scripts/demo.py` can make stand-ins.

## License

Copyright (c) 2026 Michael Foresto. photoharness is free and open source under the [MIT License](LICENSE): use it,
change it and share it, as long as the copyright notice comes along. The fonts and libraries it uses keep their own
open licenses, listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

---
Sibling project: **jobharness**, a private job-search tracker that runs on your own computer.
