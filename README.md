<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/Logo/Logo%20White.svg" />
    <img src="brand/Logo/Logo%20Black.svg" width="420" alt="Dupio" />
  </picture>
</h1>

<p align="center">
  <b>Find duplicate files, photos and videos on your Mac, even the ones that aren't byte-for-byte copies.</b><br />
  Re-encoded, resized, converted, mirrored, trimmed, or a clip cut from a longer video: Dupio finds them, picks the best copy to keep, and moves the rest to the Trash.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/license-Apache%202.0-blue.svg" /></a>
  <img alt="Platform: macOS" src="https://img.shields.io/badge/platform-macOS-lightgrey.svg" />
  <img alt="Python 3" src="https://img.shields.io/badge/python-3-3776AB.svg" />
  <img alt="Electron" src="https://img.shields.io/badge/app-Electron-47848F.svg" />
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/results-dark.png" />
  <img alt="Dupio showing groups of duplicates: identical text files, a clip cut from a longer video, and identical photos, each with Keep and Trash marks" src="screenshots/results-light.png" />
</picture>

## Why Dupio

Most duplicate finders only catch files with identical bytes. Real libraries are messier: the same video saved from WhatsApp at a lower quality, a photo exported as HEIC and again as PNG, a highlight clip cut from the full recording. Dupio looks at what the files **show**, not only at their bytes.

| It finds                                  | Example                                                                        |
| ----------------------------------------- | ------------------------------------------------------------------------------ |
| Identical files (any type)                | `report.pdf` and `report copy.pdf`                                             |
| The same photo in another size or format  | `beach.heic`, `beach small.png`, `beach mirrored.jpg`                          |
| The same video re-encoded or converted    | `school play.avi` and `school play.mp4` at a third of the size                 |
| Trimmed videos and clips of longer videos | `trip highlight.mp4` is a part cut out of `holiday trip.mp4`                   |
| Damaged copies                            | a video that stops halfway or a photo that loaded only half, flagged `Damaged` |

## It never deletes anything

- **Everything goes to the macOS Trash.** Finder's _Put Back_ restores any file.
- **You decide.** Dupio ticks only what it is sure about: identical bytes, or a near-certain match with the same sound. Everything else waits for you.
- **It checks again before trashing.** Each file is compared with what was scanned; a file that changed since is left alone.
- **It keeps the best copy.** It prefers the sharpest, undamaged, best-named file in the folder you'd expect it in.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/videos-dark.png" />
  <img alt="Groups of similar videos with match, sound and diff scores; a damaged copy is marked Damaged and ticked for the Trash" src="screenshots/videos-light.png" />
</picture>

## Get started

### 1. Install what it needs

You need macOS, [Homebrew](https://brew.sh), Node.js and Python 3.

```bash
brew install node python ffmpeg
```

```bash
python3 -m pip install numpy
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

The app is written to `dist/Dupio-darwin-x64/Dupio.app`. Drag it to Applications. It still uses the `python3` and `ffmpeg` installed above.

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
| **High performance**             | Uses every core. Turn it off to keep the Mac responsive while it scans.                                   |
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
| [Roadmap](ROADMAP.md)                | What is built and what is not yet                         |
| [Brand](brand/README.md)             | Logo, emblem, app icon and colours                        |

## Contributing

Bug reports and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) to set up, run the tests and send a change. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md). Report security problems privately as described in [SECURITY.md](SECURITY.md).

## License

Copyright 2026 codeundefined. Licensed under the [Apache License 2.0](LICENSE).
