# Contributing to Dupio

Thanks for helping. Bug reports, ideas and pull requests are all welcome.

## Report a bug or ask for a feature

Open an [issue](https://github.com/codeundefinedhq/dupio/issues/new/choose) and pick a template. For a bug, include your system and its version, the steps, and the scan log (**Log** in the app). Leave out paths or names you don't want public.

## Set up

```bash
brew install node python ffmpeg   # Linux and Windows: see the README
python3 -m pip install numpy
npm install
npm run samples      # test duplicates in samples/
npm start            # the app, from source
```

Point the scanner's cache into the repository while you work, so your real library cache is never touched:

```bash
export DEDUPE_CACHE="$PWD/scratch/cache/videos.marshal"
```

## Where things live

- **The scanner is Python** (`src/scanner/`: `dedupe.py` and its modules): everything that reads, compares or decides.
- **The app is TypeScript** (`src/app/`): it runs the scanner and shows the results, nothing more.

```
src/scanner/   the Python scanner; src/scanner/dedupe.py is the entry point
src/app/       the Electron app: main.ts, preload.ts, app.ts, index.html, types.d.ts
tests/         unit tests
tools/         checks, benchmarks, test media, screenshots
docs/          how each part works
assets/        the app icon and the README logo
```

Read the doc for the part you are changing first: [architecture](docs/architecture.md), [scanner](docs/scanner.md), [app](docs/app.md), [styling](docs/styling.md), [performance](docs/performance.md), [testing](docs/testing.md).

## Rules that keep files safe

1. **Nothing is deleted, only trashed.** Never add a path that unlinks a file.
2. **Re-verify before trashing.** Every removal checks the file against what was scanned.
3. **Never auto-tick unless sure.** When in doubt, leave a file unticked.
4. **Fail safe.** When a check can't answer (error, timeout, missing tool), keep the file and say why.

## Before you send a pull request

```bash
npm run typecheck    # pyright and tsc, 0 errors
npm test             # unit tests, types, damage check, clips and the UI test: "all passed"
npm run format       # Prettier
```

- A bug fix adds a test in `tests/` that fails without the fix ([testing](docs/testing.md)).
- Scan `samples/` in the app and check your change by eye.
- A speed change: `python3 tools/bench.py` must say `same result: yes`.
- Update the docs and [ROADMAP.md](ROADMAP.md) when behaviour or formats change.
- If the UI changed, refresh the README screenshots with `npm run screenshots`.

## Commits and pull requests

- Commit messages: `type(scope): description`, for example `fix(scanner): keep sharper clips listed`. Types: `feat`, `fix`, `refactor`, `chore`, `docs`, `style`. Scopes: `scanner`, `app`, `plan`, `samples`, `build`, `docs`, `all`.
- One change per pull request. Say what was wrong and what changed, with a before/after when there is something to see.

## Releases

Automatic. A change reaches `main` through a pull request with one approval (the maintainer can push directly). Every push to `main` that changes more than docs and screenshots is tested and packaged on every system and, when all pass, released by [semantic-release](https://semantic-release.gitbook.io): it tags the next version from the commit messages since the last release (`feat` raises the minor number, `type!:` or `BREAKING CHANGE` the major, any other type the patch) and publishes notes and downloads. The tag is the version; `package.json` is not edited. How it works: [docs/releasing.md](docs/releasing.md).

## License

By contributing, you agree that your contributions are licensed under the [Apache License 2.0](LICENSE), the same as the project.
