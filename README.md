<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-white.svg" />
    <img src="assets/logo-black.svg" width="420" alt="Dupio" />
  </picture>
</h1>

<p align="center">
  <b>Find duplicate files, photos and videos on your computer, even the ones that aren't byte-for-byte copies.</b><br />
  Re-encoded, resized, converted, mirrored, trimmed, or a clip cut from a longer video: Dupio finds them, picks the best copy to keep, and moves the rest to the Trash.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/license-Apache%202.0-blue.svg" /></a>
  <img alt="Platforms: macOS, Linux, Windows" src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20%7C%20Windows-lightgrey.svg" />
  <img alt="Python 3" src="https://img.shields.io/badge/python-3-3776AB.svg" />
  <img alt="Electron" src="https://img.shields.io/badge/app-Electron-47848F.svg" />
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/results-dark.png" />
  <img alt="Dupio showing groups of duplicates: identical text files, a clip cut from a longer video, and identical photos, each with Keep and Trash marks" src="screenshots/results-light.png" />
</picture>

## Why Dupio

Most duplicate finders only catch files with identical bytes. Real libraries are messier: the same video saved from WhatsApp at a lower quality, a photo exported as HEIC and again as PNG, a highlight clip cut from the full recording. Dupio looks at what the files **show**, not only at their bytes.

| It finds                                  | Example                                                                                           |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------- |
| Identical files (any type)                | `report.pdf` and `report copy.pdf`                                                                |
| The same photo in another size or format  | `beach.heic`, `beach small.png`, `beach mirrored.jpg`                                             |
| The same video re-encoded or converted    | `school play.avi` and `school play.mp4` at a third of the size                                    |
| Trimmed videos and clips of longer videos | `trip highlight.mp4` is a part cut out of `holiday trip.mp4`                                      |
| Damaged copies                            | a video that stops halfway or a photo that loaded only half, flagged `Damaged`                    |
| Videos that share part of their footage   | `concert part 1.mp4` to `part 3.mp4`, cut from one recording: **Merge** joins them into one video |

## It never deletes anything

- **Everything goes to the Trash** (the Recycle Bin on Windows), where you can restore it. A file that can't be trashed, such as one on a network drive with no bin, stays where it is.
- **You decide.** Dupio ticks only what it is sure about: identical bytes, or a near-certain match with the same sound. Everything else waits for you.
- **It checks again before trashing.** Each file is compared with what was scanned; a file that changed since is left alone.
- **It keeps the best copy.** It prefers the sharpest, undamaged, best-named file in the folder you'd expect it in.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/videos-dark.png" />
  <img alt="Groups of similar videos with match, sound and diff scores; a damaged copy is marked Damaged and ticked for the Trash" src="screenshots/videos-light.png" />
</picture>

## Download

Get the file for your computer from the [latest release](https://github.com/codeundefinedhq/dupio/releases/latest). Everything Dupio needs is inside, so there is nothing else to install.

| Your computer                       | File                          | Install                                    |
| ----------------------------------- | ----------------------------- | ------------------------------------------ |
| Mac with Apple Silicon, macOS 12 on | `Dupio-mac-apple-silicon.dmg` | open it, drag Dupio to Applications        |
| Mac with Intel, macOS 12 on         | `Dupio-mac-intel.dmg`         | the same                                   |
| Windows, x86-64                     | `Dupio-windows-setup.exe`     | run it                                     |
| Ubuntu or Debian, x86-64 or ARM64   | `Dupio-linux-….deb`           | `sudo apt install ./Dupio-linux-amd64.deb` |

The apps are not signed with a developer certificate, so the first start is held back:

- **macOS:** open Dupio and close the warning, then go to System Settings → Privacy & Security and press **Open Anyway**.
- **Windows:** on the blue screen choose _More info → Run anyway_.

On another system, run it from source.

## Get started

This is for running Dupio from source. The downloads need none of it.

### 1. Install what it needs

You need Node.js 24, Python 3 with numpy, and ffmpeg.

**macOS** (Intel and Apple Silicon), with [Homebrew](https://brew.sh):

```bash
brew install node python ffmpeg
python3 -m pip install numpy
```

**Linux** (Ubuntu or Debian; get Node.js from [nodejs.org](https://nodejs.org)):

```bash
sudo apt install python3 python3-pip ffmpeg libglib2.0-bin
python3 -m pip install --user --break-system-packages "numpy>=2"
```

The distribution's own `python3-numpy` can be version 1, which is too old.

**Windows**, in PowerShell (tick "Add python.exe to PATH" if the installer asks):

```powershell
winget install OpenJS.NodeJS.LTS Python.Python.3.13 Gyan.FFmpeg
python -m pip install numpy
```

### 2. Get Dupio

```bash
git clone https://github.com/codeundefinedhq/dupio.git
```

```bash
cd dupio && npm install
```

### 3. Open it

```bash
npm start
```

### 4. Scan

1. Press **Choose…** and pick a folder, such as your Pictures or Downloads.
2. Pick **Videos + Images**, **Videos** or **Images**. Turn on **Other files** to also find identical documents, archives and so on.
3. Press **Scan**. The first scan of a large library takes a while; later scans reuse what was already read and finish quickly.
4. Look through the groups. Green **Keep** and red **Trash** show what will happen. Click a tile to switch it, or use **Auto**, **Skip** and **Trash all** on a group.
5. Press **Move to Trash**.

Your ticks are saved with the results (`dedupe-report.json` in the scanned folder), so you can close the app and pick up where you left off.

### Build a standalone app (optional)

```bash
npm run build
```

The app is written to `dist/Dupio-<system>-<chip>/` for this computer's system and chip, with its own Python, numpy and ffmpeg (downloaded once, 100 to 200 MB). `npm run build -- --installer` also makes the `.dmg`, setup `.exe` or `.deb` (Windows needs [Inno Setup](https://jrsoftware.org/isinfo.php) for it).

### What differs by system

|                     | macOS                | Linux               | Windows                              |
| ------------------- | -------------------- | ------------------- | ------------------------------------ |
| Removed files go to | Trash                | Trash (`gio trash`) | Recycle Bin                          |
| Thumbnails          | Quick Look: any file | videos and images   | videos and images                    |
| Cancel              | saves what was read  | saves what was read | keeps what was saved during the scan |

## Options

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/options-dark.png" />
  <img alt="The Options panel: minimum file sizes, matching strictness, and switches for clips, cropped clips and hidden files" src="screenshots/options-light.png" />
</picture>

| Option                           | What it does                                                                                              |
| -------------------------------- | --------------------------------------------------------------------------------------------------------- |
| **Skip small files**             | Ignore videos, images or other files under a size.                                                        |
| **Video / Image strictness**     | Lower numbers match only closer copies.                                                                   |
| **Same-folder copies**           | Which copy to keep when both sit in the same folder (for example the more readable name).                 |
| **High performance**             | Uses every core. Turn it off to keep the computer responsive.                                             |
| **Find clips in longer videos**  | Finds a short video cut out of a longer one. Slower: it reads every video's keyframes.                    |
| **Also find cropped clips**      | Finds clips cropped off-centre or re-cut to 9:16 or square, placed by their sound. Slower still.          |
| **Check every frame for damage** | Decodes all of each video it would keep, not only its keyframes, to catch damage in between. Much slower. |
| **Include hidden files**         | Also scans dotfiles, `.git` and `node_modules`.                                                           |

## Use it from the terminal

The scanner works without the app:

```bash
python3 src/scanner/dedupe.py ~/Pictures --text
```

A scan only lists the groups and changes nothing. The options are the same as the app's; run `python3 src/scanner/dedupe.py --help` for every option, and see [docs/scanner.md](docs/scanner.md) for how matching works.

## How it works

The scanner is Python with numpy and ffmpeg; the app is an Electron window that runs it and shows the results.

```mermaid
flowchart LR
  A[Folder] --> B[Exact copies<br/>size, then hash]
  A --> C[Videos and images<br/>picture fingerprints]
  C --> D[Similar groups]
  C --> E[Clips of longer videos]
  B & D & E --> F[Report + plan]
  F --> G[App: you tick]
  G --> H[Re-check each file<br/>then move to Trash]
```

Fingerprints and checks are cached per file, so a second scan only reads what changed.

| Read more                            |                                                           |
| ------------------------------------ | --------------------------------------------------------- |
| [Architecture](docs/architecture.md) | Files, data flow, report and plan formats                 |
| [Scanner](docs/scanner.md)           | How files are matched, every option, the confidence score |
| [App](docs/app.md)                   | Ticks, auto-tick, tiles, sorting, zoom                    |
| [Performance](docs/performance.md)   | Caches and how the slow steps are made fast               |
| [Testing](docs/testing.md)           | Test media, the test suite, driving the app               |
| [Releasing](docs/releasing.md)       | CI, releases, packaging and what they cost                |
| [Roadmap](ROADMAP.md)                | What is built and what is not yet                         |

## Contributing

Bug reports and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) to set up, run the tests and send a change. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md). Report security problems privately as described in [SECURITY.md](SECURITY.md).

## License

Copyright 2026 codeundefined. Licensed under the [Apache License 2.0](LICENSE).
