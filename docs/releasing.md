# Releasing and CI

> How a push to `main` becomes a release, what each system checks, and what went wrong while building it.

## Where it lives

| File                            | Owns                                                                     |
| ------------------------------- | ------------------------------------------------------------------------ |
| `.github/workflows/release.yml` | push to `main`: next version, the tests, publishing                      |
| `.github/workflows/test.yml`    | one job per system: test media, tests, Trash round trip, package, upload |
| `.releaserc.json`               | semantic-release: what raises which number, the notes, the assets        |
| `.github/release-notes.md`      | the download table added under every release's notes                     |
| `tools/build.mts`               | packaging for the system it runs on                                      |
| `tools/vendor.mts`, `.json`     | the bundled Python, numpy and ffmpeg: versions, addresses, checksums     |
| `tools/installer.mts`, `.iss`   | the `.dmg`, setup `.exe` and `.deb`                                      |

```mermaid
flowchart LR
  P[push to main] --> V[version: semantic-release --dry-run]
  V --> T[test.yml on 5 systems]
  T -->|all pass| R[release: tag, notes, downloads, checksums]
  T -->|any fails| N[nothing is published]
```

## Decisions

- **Release on every push**, except one that only touches Markdown, `docs/` or `screenshots/`. The tag is the version; `package.json` is not edited, so nothing has to be committed back to a protected branch.
- **The version is worked out twice**: a dry run first, so the packaged apps carry it, then the real run that tags. A dry run still checks it could push, so that job needs `contents: write`.
- **semantic-release 25 with `conventional-changelog-conventionalcommits` 9.** Version 26 needs Node 26 and the jobs run 24; preset 10 needs a newer notes writer than 25 loads (`Missing helper`). Move them together.
- **Custom `releaseRules` replace the defaults** for any commit they match, so every type is listed: a catch-all `patch` rule would turn `feat` into a patch.
- **Slow checks run once.** Types and clips run on Linux x64; the other systems run the damage check and the UI test (`npm test -- --quick`), which is what differs between systems. The clip check is left out while the scanner, its tests and the workflows match the last release tag, compared with the tag rather than the last push so a change whose release failed is still checked.
- **Test media are cached** per system and per hash of the two scripts that make them: 2 to 11 minutes of encoding otherwise. `actions/cache` saves only when the job succeeds, so a failing job rebuilds them next time.
- **The build has no `node_modules`.** The app has no runtime packages, and leaving the folder to the packager's pruning shipped some of semantic-release's.
- **English only.** Electron's other languages are removed after packaging and before signing (Intel Mac app 251 → 203 MB, zip 101 → 91 MB).
- **Ad-hoc signing** on macOS: Apple Silicon does not start an unsigned app. Downloads are still held back by Gatekeeper.

- **A docs-only push during a run.** semantic-release saw `main` ahead of its checkout, published nothing and still succeeded, and the docs push had started no run to do it instead. The release job now steps up to `main` when only docs moved.

## What a download contains

```mermaid
flowchart LR
  B[build.mts] --> P[packaged app]
  J[vendor.json<br/>pinned URL + SHA-256] --> V[vendor.mts]
  V -->|resources/vendor| P
  P --> I[installer.mts<br/>dmg, setup exe, deb]
  P --> T[tests with the bundled Python and ffmpeg]
```

- **The dependencies are inside**, so a user installs one file. The built app uses only them (`main.ts`); from source it uses the installed ones.
- **One build per system and chip, no universal Mac app.** It would carry two Pythons and two ffmpegs, about twice the download.
- **Each runner builds only its own system**, because the build runs the bundled Python and ffmpeg to compile and check them.
- **ffmpeg must have libdav1d** (the build checks): without it AV1 videos would only match byte for byte. That ruled out smaller static builds. HEIC photos need ffmpeg 7.1 or later.
- **Versions are pinned with checksums.** Sources: python-build-standalone, PyPI, martin-riedl.de (macOS), BtbN (Linux and Windows, a month-end build, which is kept about two years). gyan.dev's "essentials" build for Windows has no libdav1d and failed the release. A download that disappears fails the build; update `vendor.json`.
- **Licences:** FFmpeg's builds are GPL 3, shipped as separate programs with the licence text (`tools/GPL-3.0.txt`, kept here because a gnu.org timeout stopped a release) and their addresses in `vendor/THIRD-PARTY.md`.
- **Linux is a `.deb`**, which can set the sandbox helper's permissions; other distributions run from source.

The Intel Mac `.dmg` is 247 MB and the x86-64 `.deb` 201 MB.

## Numbers (release 1.0.0, before the dependencies were bundled)

The run took 5.9 minutes: version 20 s, the slowest test job 281 s, publishing 42 s. In it, the Linux arm64 job spent 198 s waiting for the packaged app to quit after its 11 s test (`SIGTERM`; the test now uses `SIGKILL`), and the Mac jobs built their test media for about 2 minutes with an empty cache. Downloads are 90 to 163 MB, almost all Electron; the app's own files are about 1 MB. GitHub's standard runners are free for a public repository.

## Not covered

- No published download has been tried by hand on a clean computer, so the unsigned-app warnings are not verified.
- A merge queue needs the `merge_group` trigger, which neither workflow has.

## Trying changes without publishing

`npx semantic-release --dry-run` needs a remote it may push to. Use a throwaway clone with a local bare repository as `repositoryUrl`, the GitHub plugin removed from a copy of `.releaserc.json`, and `CI` unset with `--no-ci`. Tag by hand in the clone to see each kind of bump. The upload to GitHub can only be tried by a real push.
