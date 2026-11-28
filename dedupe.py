#!/usr/bin/env python3
"""List duplicate files under a directory (default: the current one).

Videos are matched by what they show, so re-encoded, resized, mirrored,
letterboxed or slightly trimmed copies count as duplicates too (needs ffmpeg;
fingerprints are cached in ~/.cache/dedupe). Images are matched byte for byte
first, then by what they show among what is left, so resized, recompressed,
converted (HEIC/JPEG/PNG/WebP) or mirrored copies are found too. Every other
file is matched byte for byte.

Byte-for-byte check, cheapest filter first:
  1. size          metadata only, no reads
  2. head+tail     128 KiB probe per surviving file
  3. full hash     BLAKE2b over the whole file
  4. byte compare  confirms every reported group, so false positives are impossible

A scan changes nothing: it prints the plan as JSON (--text for readable text),
saves that JSON as dedupe-report.json in the scanned folder, and writes the
plan for --delete to dedupe-plan.json beside it; --delete FOLDER applies that
saved plan (after one confirmation) instead of scanning again.
Deleting is a separate step -- --delete -- which re-verifies every file first.

In a terminal it runs interactively by default (-l to just list): you pick which
folder to keep for each group, and the answer is remembered
per *set of folders*: once you choose X over Y, every later X-vs-Y group is
resolved the same way without asking. A group spanning X, Y and Z is a different
set, so it is asked separately -- and then remembered on its own.
"""

import argparse
import bisect
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys
import time
from collections import defaultdict

import filecache
import leadin
import overlaps
import verify

try:        # numpy does the heavy loops of the similar-video and image steps
    import clipvote
    import imgmatch
    import picturehash
    import soundclip
    import vidmatch
    NUMPY_MISSING = None
except ImportError as e:
    clipvote = imgmatch = picturehash = soundclip = vidmatch = None
    NUMPY_MISSING = str(e)

PROBE = 1 << 16      # 64 KiB from head and from tail
BLOCK = 1 << 22      # 4 MiB read block for full hashing
SKIP_DIRS = {".git", ".svn", "node_modules", ".venv", "__pycache__", ".Trash"}


def trash(paths):
    """Move files to the Trash instead of unlinking them, so anything the rules
    got wrong can be dragged back out. Returns the paths actually trashed.

    Finder is asked in one batch (fast, and gives a working "Put Back"); if that
    is unavailable, fall back to moving the file into ~/.Trash by hand.
    """
    if not paths:
        return []
    done = []
    if sys.platform == "darwin":
        for chunk in (paths[i:i + 100] for i in range(0, len(paths), 100)):
            items = ", ".join('POSIX file "%s"' % p.replace('\\', '\\\\').replace('"', '\\"')
                              for p in chunk)
            script = f'tell application "Finder" to delete every item of {{{items}}}'
            try:
                r = subprocess.run(["osascript", "-e", script],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   stdin=subprocess.DEVNULL, timeout=300)
                if r.returncode == 0:
                    done += [p for p in chunk if not os.path.exists(p)]
                    continue
            except (OSError, subprocess.TimeoutExpired):
                pass
            done += _trash_by_hand(chunk)
    else:
        done += _trash_by_hand(paths)
    return done


def _trash_by_hand(paths):
    """Last resort: rename into ~/.Trash, keeping names unique."""
    home_trash = os.path.expanduser("~/.Trash")
    done = []
    for p in paths:
        try:
            os.makedirs(home_trash, exist_ok=True)
            base = os.path.basename(p)
            dest = os.path.join(home_trash, base)
            stem, ext = os.path.splitext(base)
            n = 1
            while os.path.exists(dest):
                dest = os.path.join(home_trash, f"{stem} {n}{ext}")
                n += 1
            os.rename(p, dest)          # same volume only
            done.append(p)
        except OSError as e:
            print(f"cannot trash {p}: {e}", file=sys.stderr)
    return done


PROGRESS = bool(os.environ.get("DEDUPE_PROGRESS"))


import threading
_progress_lock = threading.Lock()
# files read at once by the byte-for-byte stages; --io-threads 1 for a spinning disk
IO_THREADS = min(8, os.cpu_count() or 4)


def progress(phase, n, total, path=""):
    """One '@progress' line on stderr for the desktop app; silent otherwise."""
    if PROGRESS:
        with _progress_lock:
            sys.stderr.write(f"@progress\t{phase}\t{n}\t{total}\t{path}\n")
            sys.stderr.flush()


def counted(phase, total, keyfunc):
    """Wrap a regroup key function so each file it reads reports progress.
    Safe to call from several threads at once."""
    n = [0]
    lock = threading.Lock()

    def f(p, size):
        with lock:
            n[0] += 1
            i = n[0]
        progress(phase, i, total, p)
        return keyfunc(p, size)
    return f


def pmap(fn, items):
    """map() over IO_THREADS threads, results in input order. Hashing and file
    reads release the GIL, so this reads and hashes several files at once."""
    items = list(items)
    if IO_THREADS <= 1 or len(items) < 2:
        return [fn(x) for x in items]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=IO_THREADS) as ex:
        return list(ex.map(fn, items))


def pmap_jobs(fn, paths, jobs):
    """fn(path, None) over `jobs` threads, for work that waits on a child process
    (ffprobe) rather than the disk; results in input order."""
    paths = list(paths)
    if jobs <= 1 or len(paths) < 2:
        return [fn(p, None) for p in paths]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        return list(ex.map(lambda p: fn(p, None), paths))


def human(n):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


FULL_HASH = {}       # path -> full digest from stage 3, reused when the plan is written
HASHES = None        # FileCache of head/full digests and byte-compare results, set in main()


def digest(path, size, partial):
    """Hash a file, or just its head and tail. Returns None if unreadable."""
    h = hashlib.blake2b(digest_size=16)
    try:
        with open(path, "rb") as f:
            if partial:
                h.update(f.read(PROBE))
                if size > 2 * PROBE:
                    f.seek(-PROBE, os.SEEK_END)
                    h.update(f.read(PROBE))
            else:
                for block in iter(lambda: f.read(BLOCK), b""):
                    h.update(block)
    except OSError as e:
        print(f"skip: {path}: {e}", file=sys.stderr)
        return None
    if not partial:
        FULL_HASH[path] = h.digest()
    return h.digest()


def kind_of(name):
    ext = os.path.splitext(name)[1].lower()
    return "video" if ext in VIDEO_EXT else "image" if ext in IMAGE_EXT else "other"


def min_bytes_for(name, args):
    """Smallest size worth scanning: videos and images have their own limits.
    A file type left out of --types is never scanned."""
    if kind_of(name) not in args.types:
        return float("inf")
    ext = os.path.splitext(name)[1].lower()
    if ext in VIDEO_EXT:
        return args.min_video_bytes
    if ext in IMAGE_EXT:
        return args.min_image_bytes
    return args.min_bytes


def walk(root, args):
    """Yield (size, path) for every regular file, one entry per inode."""
    seen_inodes = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if not args.all:
            # hidden files and these directories are duplicated by design --
            # .DS_Store everywhere, identical files inside .git/node_modules
            dirnames[:] = [d for d in dirnames
                           if not d.startswith(".") and d not in SKIP_DIRS]
            filenames = [f for f in filenames if not f.startswith(".")]
        for name in filenames:
            path = os.path.join(dirpath, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue          # skips symlinks, devices, sockets
            key = (st.st_dev, st.st_ino)
            if key in seen_inodes:
                continue          # already a hardlink of a file we have
            seen_inodes.add(key)
            if len(seen_inodes) % 500 == 0:
                progress("Listing files", len(seen_inodes), 0, path)
            if st.st_size >= min_bytes_for(name, args):
                yield st.st_size, path


def regroup(groups, keyfunc):
    """Re-partition each group by keyfunc, keeping only groups of 2+."""
    items = [(size, p) for size, paths in groups for p in paths]
    keys = iter(pmap(lambda sp: keyfunc(sp[1], sp[0]), items))   # files read in parallel
    out = []
    for size, paths in groups:
        buckets = defaultdict(list)
        for p in paths:
            k = next(keys)
            if k is not None:
                buckets[k].append(p)
        out.extend((size, v) for v in buckets.values() if len(v) > 1)
    return out


def same_bytes(a, b):
    """True if two files have identical contents. Reads 1 MiB at a time
    (filecmp uses 8 KiB, which is slow on big files)."""
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            x, y = fa.read(1 << 20), fb.read(1 << 20)
            if x != y:
                return False
            if not x:
                return True


def confirm(size, paths):
    """Split a hash-identical group into byte-identical groups."""
    remaining, groups = list(paths), []
    while len(remaining) > 1:
        base, rest = remaining[0], remaining[1:]
        same, diff = [base], []
        for p in rest:
            try:
                (same if same_bytes(base, p) else diff).append(p)
            except OSError as e:
                print(f"skip: {p}: {e}", file=sys.stderr)
        if len(same) > 1:
            groups.append((size, same))
        remaining = diff
    return groups


def cached_digest(path, size, partial):
    """digest(), remembered per file state. The Trash step never uses this: it
    re-reads every file, so a stale entry can never trash anything."""
    st = filecache.state(path)
    field = "head" if partial else "full"
    hit = HASHES.get(path, field, st)
    if hit is not filecache.MISSING:
        d = bytes.fromhex(hit)
    else:
        d = digest(path, size, partial)
        if d is None:
            return None
        HASHES.put(path, field, d.hex(), st)
    if not partial:
        FULL_HASH[path] = d
    return d


def confirm_cached(size, paths):
    """confirm(), remembering each byte-identical set. Files proven identical in
    an earlier scan, all unchanged since, are not read again; a newcomer is
    compared with one of them."""
    sts = {p: filecache.state(p) for p in paths}
    known = defaultdict(list)
    for p in paths:
        known[HASHES.get(p, "same", sts[p])].append(p)
    unknown = known.pop(filecache.MISSING, [])
    if known:
        same = max(known.values(), key=len)
        rest = [p for p in paths if p not in same]
        diff = []
        for p in rest:
            try:
                (same if same_bytes(same[0], p) else diff).append(p)
            except OSError as e:
                print(f"skip: {p}: {e}", file=sys.stderr)
        groups = ([(size, same)] if len(same) > 1 else []) + confirm(size, diff)
    else:
        groups = confirm(size, unknown)
    for _, g in groups:
        gid = hashlib.blake2b(json.dumps(sorted([os.path.abspath(p), sts[p]] for p in g)).encode(),
                              digest_size=8).hexdigest()
        for p in g:
            HASHES.put(p, "same", gid, sts[p])
    return groups


SKIP = object()      # sentinel: a remembered decision to leave a folder-set alone

DICT_PATHS = ("/usr/share/dict/words", "/usr/dict/words")
_words = None


def dictionary():
    """Lowercased English words of 3+ letters, loaded once."""
    global _words
    if _words is None:
        _words = set()
        for p in DICT_PATHS:
            try:
                with open(p, encoding="utf-8", errors="ignore") as f:
                    _words = {w.strip().lower() for w in f if len(w.strip()) >= 3}
                break
            except OSError:
                continue
        # words the system dictionary lacks but filenames are full of, plus the
        # short function words that make a name read like a phrase
        _words |= {"mom", "dad", "son", "sis", "bro", "pic", "pics", "vid", "vids",
                   "clip", "clips", "part", "final", "draft", "scan", "new",
                   "old", "backup", "photo", "video", "screenshot", "invoice", "resume",
                   "my", "me", "we", "he", "it", "is", "in", "on", "at", "to", "of",
                   "by", "up", "an", "as", "be", "do", "go", "no", "so", "or", "if"}
    return _words


def wordbreak(token):
    """Fraction of `token` that can be covered by dictionary words.
    'momson' -> 1.0 (mom+son), 'bombshell' -> 1.0, 'a7f3c9d2' -> 0.0
    """
    t = token.lower()
    n = len(t)
    if n < 2:
        return 0.0
    words = dictionary()
    # best[i] = most characters coverable in t[:i]
    best = [0] * (n + 1)
    for i in range(1, n + 1):
        best[i] = best[i - 1]                      # leave t[i-1] uncovered
        for j in range(max(0, i - 20), i - 1):     # words of length 2..20
            if t[j:i] in words:
                best[i] = max(best[i], best[j] + (i - j))
    return best[n] / n


# Kinship and household words. A name built around these is a description someone
# wrote on purpose, so it outranks an equally "English" but generic name.
KIN = {"mom", "mum", "mommy", "mother", "dad", "daddy", "father", "parents",
       "bro", "brother", "sis", "sister", "sibling", "son", "daughter", "kid",
       "kids", "child", "children", "baby", "twins", "aunt", "auntie", "uncle",
       "cousin", "niece", "nephew", "grandma", "grandpa", "granny", "grandad",
       "grandmother", "grandfather", "nana", "papa", "wife", "husband", "spouse",
       "family", "familia", "home", "reunion", "wedding", "birthday", "anniversary",
       "holiday", "christmas", "thanksgiving", "dinner", "lunch", "picnic"}

# Names that are pure machine output: whatever else they contain, they score 0
# and lose to any other candidate. Add your own patterns here.
JUNK = [
    re.compile(r"TG\s*-\s*\[\s*@\S+\s*\]"),      # "TG - [ @Van_Vault ] 2060"
    re.compile(r"^\s*@\w+"),                     # leading channel handle
    re.compile(r"^[\W_]*\d+[\W_]*$"),            # "2334", "_0001_"
    re.compile(r"^(video|img|vid|dsc|mov|pxl|photo|image|screenshot|"
               r"download|untitled|new file)[\W_]*\(?\d*\)?[\W_]*$", re.I),
]

HEX = re.compile(r"^[0-9a-f]{8,}$")
NOISE = re.compile(r"@|https?|www\.|\.com|\.net|\bTG\b|\bIMG\b|\bDSC\b|\bVID\b", re.I)
# "x (1).mp4", "x copy.mp4", "x - Copy (2).mp4", "x-1.mp4": duplicate markers,
# and a strong hint that THIS is the derived file rather than the original
# (letters-only boundaries, since \b treats "_" as a letter and misses "x_copy")
COPYMARK = re.compile(r"\(\s*\d+\s*\)\s*$|(?<![a-z])cop(y|ie)(?![a-z])|[-_ ]\d\s*$", re.I)


def naturalness(path):
    """0..1 -- how much a filename reads like English rather than machine output."""
    stem = os.path.splitext(os.path.basename(path))[0]
    if not stem:
        return 0.0
    if any(j.search(stem) for j in JUNK):
        return 0.0                         # known machine name -- never wins
    # split on separators and camelCase boundaries
    parts = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem)
    raw = [t for t in re.split(r"[^A-Za-z0-9]+", parts) if t]
    if not raw:
        return 0.0

    covered = total = 0
    penalty = 0.0
    kin = set()
    for t in raw:
        if HEX.match(t.lower()) and not t.isdigit():
            total += len(t)
            penalty += 0.5                 # md5/uuid fragment -- decisive
            continue
        # split letters from digits: "momson59" -> "momson", "59"
        for piece in re.findall(r"[A-Za-z]+|\d+", t):
            total += len(piece)
            if piece.isdigit():
                if len(piece) >= 6:
                    penalty += 0.15        # timestamps, ids
            else:
                covered += wordbreak(piece) * len(piece)
                kin |= kin_words(piece)

    score = covered / max(total, 1)
    if NOISE.search(stem):
        penalty += 0.3                     # site names, telegram tags, camera prefixes
    if COPYMARK.search(stem):
        penalty += 0.25
    if " " in stem:
        score += 0.05                      # written like a phrase, not a slug
    base = max(0.0, min(1.0, score - penalty))
    # kinship bonus sits on top, so it breaks ties between two natural names
    return base + min(0.3, 0.15 * len(kin))


def junk_name(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    return bool(stem) and any(j.search(stem) for j in JUNK)


def auto_junk(paths):
    """The single non-junk copy in a group, when every other name is machine
    output. No folder question can justify keeping "TG - [ @X ] 2060" over a
    real name, so this is decided without asking. None if it is not clear-cut.
    """
    real = [p for p in paths if not junk_name(p)]
    return real[0] if len(real) == 1 and len(real) < len(paths) else None


def auto_kin(paths):
    """For a pair of copies, the one whose name mentions family -- but only when
    it is the only one that does. Returns None whenever there is any ambiguity.
    """
    if len(paths) != 2:
        return None
    named = [p for p in paths
             if any(kin_words(w) for w in re.findall(r"[A-Za-z]+", os.path.basename(p)))]
    return named[0] if len(named) == 1 else None


def kin_words(token):
    """Kinship words inside a token, including run-together ones ('momson')."""
    t = token.lower()
    if t in KIN:
        return {t}
    return {w for w in KIN if len(w) >= 3 and w in t}


# tie-breakers for duplicates sharing a folder, where no folder rule can apply.
# Each is a sort key; the smallest wins. All end in the path itself so the
# result is deterministic when everything else ties.
def copied(path):
    """True if the name carries a duplicate marker: 'x (1)', 'x copy', 'x-2'."""
    return bool(COPYMARK.search(os.path.splitext(os.path.basename(path))[0]))


POLICIES = {
    # a copy-marked name never beats an unmarked one, however English it reads
    "e": lambda p: (copied(p), -round(naturalness(p), 3), len(os.path.basename(p)), p),
    "n": lambda p: (len(os.path.basename(p)), p),
    "o": lambda p: (os.path.getmtime(p), p),
}


def sane_tty():
    """Force the terminal back into line mode before prompting, in case some
    child process left it raw (Enter then arrives as a bare ^M and never lands)."""
    try:
        import termios
        fd = sys.stdin.fileno()
        a = termios.tcgetattr(fd)
        a[0] |= termios.ICRNL
        a[3] |= termios.ICANON | termios.ECHO | termios.ISIG
        termios.tcsetattr(fd, termios.TCSANOW, a)
    except Exception:
        pass


Q = "      q       stop here (answers so far are kept in the plan)\n"


def ask(prompt, valid):
    """Prompt on stderr, read from stdin. Returns a lowercased answer in `valid`."""
    sane_tty()
    while True:
        sys.stderr.write(prompt)
        sys.stderr.flush()
        line = sys.stdin.readline()
        if not line:                      # EOF -- treat as quit
            sys.stderr.write("\n")
            return "q"
        ans = line.strip().lower()
        if ans in valid:
            return ans
        sys.stderr.write(f"  ? expected one of: "
                         f"{', '.join(v or 'Enter' for v in valid)}\n")


def branch(path, root, depth):
    """The folder a decision is remembered against: `path` truncated to `depth`
    components below `root`. depth=0 means the file's own folder (exact match).
    """
    d = os.path.dirname(path)
    if depth <= 0:
        return d
    rp = os.path.relpath(d, root)
    if rp == os.curdir:
        return root
    return os.path.join(root, *rp.split(os.sep)[:depth])


def partition(paths, root, depth):
    """Bucket a group's copies by the folder a rule is keyed on. Falls back to
    the exact folders when every copy sits under the same branch.
    """
    for d in (depth, 0) if depth > 0 else (0,):
        by_dir = defaultdict(list)
        for p in paths:
            by_dir[branch(p, root, d)].append(p)
        if len(by_dir) > 1:
            break
    return sorted(by_dir), by_dir


def select(groups, root, note, ask_every=False, depth=1, no_kin=False,
           same_folder='e', by_name=False, no_junk=False):
    """Walk groups, asking which folder to keep. Decisions are remembered per
    set-of-folders, so an X-vs-Y answer is reused for every later X-vs-Y group;
    a group of X, Y, Z is a different set and gets asked separately.

    By default the folder is the top-level branch under the scan root, so
    A/sub1-vs-B/vault1 and A/sub2-vs-B/vault2 are both just A-vs-B: one answer.

    Returns [(size, keep[], remove[])].
    """
    rel = lambda p: os.path.relpath(p, root)
    rules, prefer, plan, auto, skipped, kinned, junked = {}, [], [], 0, 0, 0, 0
    quit_ = False
    # per-rule tally so the user can see how far each answer reached
    tally = defaultdict(lambda: {"groups": 0, "files": 0, "bytes": 0})

    # Work out the real question count up front by replaying every decision the
    # tool makes on its own: one question per distinct folder-set (however many
    # groups share it), plus same-folder groups minus the pairs auto-kin settles.
    keys, singles, auto_pairs, auto_named, auto_junked = {}, 0, 0, 0, 0
    covered = 0                       # groups a rule or an auto-decision resolves
    for size, paths in groups:
        dirs, _ = partition(paths, root, depth)
        if not no_junk and auto_junk(paths):
            auto_junked += 1
        elif by_name:
            auto_named += 1
        elif len(dirs) == 1:
            if same_folder != "ask":
                auto_named += 1
            elif not no_kin and auto_kin(paths):
                auto_pairs += 1
            else:
                singles += 1
        else:
            k = tuple(dirs)
            if k in keys:
                covered += 1          # folded into an earlier answer
            keys[k] = keys.get(k, 0) + 1
    n_ask = len(keys) + singles

    POLICY_NAME = {"e": "most English-looking name", "n": "shortest name",
                   "o": "oldest file"}
    sys.stderr.write(f"\n{len(groups)} duplicate groups\n")
    if auto_junked:
        sys.stderr.write(f"  {auto_junked:>5}  junk name dropped for a real one "
                         f"(--no-auto-junk to keep asking)\n")
    if auto_named:
        sys.stderr.write(f"  {auto_named:>5}  same-folder, settled by "
                         f"{POLICY_NAME[same_folder]} (--same-folder ask to choose)\n")
    if auto_pairs:
        sys.stderr.write(f"  {auto_pairs:>5}  settled automatically "
                         f"(family name vs none)\n")
    if covered:
        sys.stderr.write(f"  {covered:>5}  covered by answering a folder-set once\n")
    sys.stderr.write(f"  {n_ask:>5}  to decide"
                     f"  ({len(keys)} folder-set{'' if len(keys) == 1 else 's'}"
                     f"{f', {singles} same-folder' if singles else ''})\n")
    if n_ask:
        hint = "gN (a folder everywhere)"
        if singles:
            hint = "e/n/o (all same-folder groups) or " + hint
        sys.stderr.write(f"fewer if you answer {hint}\n")

    asked = 0
    # same-folder groups offer no folder to choose, so a naming policy runs by
    # default; --same-folder ask restores the per-group question
    policy = None if same_folder == 'ask' else same_folder
    for gi, (size, paths) in enumerate(groups, 1):
        dirs, by_dir = partition(paths, root, depth)
        key = tuple(dirs)
        pos = f"group {gi}/{len(groups)}"

        # a junk name never survives against a real one, in any folder
        real = None if no_junk else auto_junk(paths)
        if real:
            junked += 1
            plan.append((size, [real], [p for p in paths if p != real]))
            continue

        if len(dirs) == 1:
            # every copy is in one folder, so no folder rule can generalise.
            # A naming policy can, though -- same-folder duplicates are almost
            # always "x.mp4" vs "x (1).mp4", so one answer settles them all.
            if policy:
                auto += 1
                keep = [min(paths, key=POLICIES[policy])]
                plan.append((size, keep, [p for p in paths if p not in keep]))
                continue
            named = auto_kin(paths) if not no_kin else None
            if named:
                # exactly one of two names describes family -- unambiguous,
                # so keep it without asking
                kinned += 1
                plan.append((size, [named], [p for p in paths if p != named]))
                continue
            asked += 1
            sys.stderr.write(f"\n== [{pos} | question {asked}/{n_ask}] "
                             f"{len(paths)} copies x {human(size)} in one folder\n")
            sys.stderr.write(f"   {rel(dirs[0]) or '.'}/\n")
            for i, p in enumerate(paths, 1):
                sys.stderr.write(f"  [{i}] {os.path.basename(p)}"
                                 f"   (english {naturalness(p):.2f})\n")
            opts = [str(i) for i in range(1, len(paths) + 1)] + list(POLICIES) + ["s", "q"]
            ans = ask(f"  Type the number of the file to KEEP. Every other copy "
                      f"goes to the Trash.\n"
                      f"      1-{len(paths)}     keep that file, trash the others\n"
                      f"      e       always keep the most English-looking name\n"
                      f"      n       always keep the shortest name\n"
                      f"      o       always keep the oldest file\n"
                      f"      s       skip: keep every copy in this group\n"
                      f"{Q}  > ", opts)
            if ans == "q":
                quit_ = True
                break
            if ans == "s":
                skipped += 1
                continue
            if ans in POLICIES:
                policy = ans
                sys.stderr.write(f"  -> applying that to all {singles} "
                                 f"same-folder groups\n")
                keep = [min(paths, key=POLICIES[policy])]
            else:
                keep = [paths[int(ans) - 1]]
            plan.append((size, keep, [p for p in paths if p not in keep]))
            continue

        if by_name:
            # name beats folder: keep the best-named copy wherever it lives
            auto += 1
            keep = [min(paths, key=POLICIES["e"])]
            plan.append((size, keep, [p for p in paths if p not in keep]))
            continue

        remembered = None if ask_every else rules.get(key)
        if remembered is None and not ask_every:
            # a global preference wins wherever that folder turns up, whatever
            # else is in the group -- the fastest way through a big tree
            remembered = next((f for f in prefer if f in dirs), None)
        if remembered is SKIP:
            skipped += 1
            continue
        if remembered is not None:
            auto += 1
            remove = [p for d in dirs if d != remembered for p in by_dir[d]]
            record(tally, key, remembered, size, remove)
            plan.append((size, by_dir[remembered], remove))
            continue

        asked += 1
        shared = keys.get(key, 1)
        sys.stderr.write(f"\n== [{pos} | question {asked}/{n_ask}] "
                         f"{len(paths)} copies x {human(size)} "
                         f"(reclaim {human(size * (len(paths) - 1))})\n")
        if shared > 1:
            sys.stderr.write(f"   this answer will also settle {shared - 1} "
                             f"other group{'' if shared == 2 else 's'} "
                             f"in the same folders\n")
        for i, d in enumerate(dirs, 1):
            sys.stderr.write(f"  [{i}] {link(d)}/\n")
            for p in by_dir[d]:
                # show the path under the branch, so it's clear which subfolder
                sys.stderr.write(f"        {link(p)}\n")
        nums = [str(i) for i in range(1, len(dirs) + 1)]
        opts = nums + ["g" + i for i in nums] + ["b", "s", "a", "q"]
        ans = ask(f"  Type the number of the folder to KEEP. Its copy stays; the "
                  f"copies in the other folders go to the Trash.\n"
                  f"      1-{len(dirs)}     keep that folder's copy (remembered for "
                  f"these same folders)\n"
                  f"      g1-g{len(dirs)}   keep that folder's copy everywhere it "
                  f"appears\n"
                  f"      b       ignore folders: always keep the best-named file\n"
                  f"      s       skip: keep every copy in this group\n"
                  f"      a       always skip groups in these folders\n"
                  f"{Q}  > ", opts)
        if ans == "q":
            quit_ = True
            break
        if ans == "b":
            by_name = True
            sys.stderr.write("  -> from here on, keeping the best-named copy in "
                             "every group, whatever folder it is in\n")
            auto += 1
            keep = [min(paths, key=POLICIES["e"])]
            plan.append((size, keep, [p for p in paths if p not in keep]))
            continue
        if ans == "s":
            skipped += 1
            continue
        if ans == "a":
            rules[key] = SKIP
            skipped += 1
            continue

        globally = ans.startswith("g")
        chosen = dirs[int(ans.lstrip("g")) - 1]
        if globally:
            prefer.append(chosen)
            sys.stderr.write(f"  -> keeping {rel(chosen) or '.'}/ wherever it "
                             f"appears, against any other folder\n")
        else:
            rules[key] = chosen
            sys.stderr.write(f"  -> keeping {rel(chosen) or '.'}/ "
                             f"for every future group of these {len(dirs)} folders\n")
        remove = [p for d in dirs if d != chosen for p in by_dir[d]]
        record(tally, key, chosen, size, remove)
        plan.append((size, by_dir[chosen], remove))

    if tally:
        note("\nwhat each answer covered:")
        for (key, chosen), t in sorted(tally.items(),
                                       key=lambda kv: kv[1]["bytes"], reverse=True):
            others = " + ".join(rel(d) or "." for d in key if d != chosen)
            note(f"  keep {rel(chosen) or '.'}/ over {others}"
                 f"  ->  {t['groups']} groups, {t['files']} files, {human(t['bytes'])}")
    if junked:
        note(f"\n{junked} group{'' if junked == 1 else 's'} settled automatically: "
             f"every other name was machine output")
    if kinned:
        note(f"\n{kinned} pair{'' if kinned == 1 else 's'} settled automatically: "
             f"one name mentioned family, the other did not")
    note(f"\n{len(plan)} groups resolved ({auto} auto-applied from {len(rules)} "
         f"folder-set rule{'' if len(rules) == 1 else 's'}, {len(prefer)} global "
         f"preference{'' if len(prefer) == 1 else 's'}"
         f"{', a naming policy' if policy else ''}), {skipped} skipped")
    return plan, quit_


def record(tally, key, chosen, size, remove):
    t = tally[(key, chosen)]
    t["groups"] += 1
    t["files"] += len(remove)
    t["bytes"] += size * len(remove)


# ---------------------------------------------------------------------------
# Similar videos (always on with ffmpeg): the same footage in a different file -- re-encoded,
# resized, re-muxed, mirrored, letterboxed, watermarked or slightly trimmed.
# Byte hashing can't see these, so each video gets a fingerprint instead:
#
#   picture  FRAMES frames sampled evenly through its length, black bars cropped
#            off, each reduced to a 64-bit perceptual hash (DCT, like pHash) plus
#            the hash of its mirror image
#   sound    the loudness envelope around the same sample points
#
# Two videos match when their lengths agree, almost every pair of frames is within
# --video-distance bits (in one orientation), and the soundtracks don't disagree.
#
# Images get the same picture hash from one frame, no bar crop (an image's edges are
# its content), compared within --image-distance and near-equal aspect ratio.
#
# --clips adds a timeline fingerprint to find a clip cut out of a longer video:
# the video's keyframes (the full pictures it stores every few seconds), read
# without rebuilding the frames in between, each with its time.

VIDEO_EXT = {".mp4", ".m4v", ".mov", ".mkv", ".avi", ".wmv", ".flv", ".webm",
             ".mpg", ".mpeg", ".3gp", ".ts", ".mts", ".m2ts", ".vob", ".ogv"}
FRAMES = 12            # frames sampled per video
GRID = 64              # each frame is read from ffmpeg as 64x64 greyscale
DARK = 40              # a bar row/column never gets brighter than this
MATCH = 0.8            # share of frame pairs that must be within the distance
STATIC = 8             # mean change between frames below this = near-still video
STATIC_DIST = 4        # near-still videos must match this closely
AUDIO_RATE = 4000      # Hz: plenty for a loudness envelope
AUDIO_WIN = 2.0        # seconds of sound read at each sample point
AUDIO_BLOCKS = 4       # loudness values per window
AUDIO_FLAT = 0.05      # envelope spread below this (log10 units) is a steady hum
AUDIO_MIN_CORR = 0.9   # soundtracks correlating less than this are different
CLIP_TOLERANCE = 5.0   # --clips: default seconds a picture may be off in time
CLIP_SPACING = 1.0     # --clips: keep at most one keyframe per this many seconds
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff",
             ".heic", ".heif", ".avif"}
IMAGE_DISTANCE = 6     # an image has one hash, not 12 frames: match it tighter
IMAGE_DISTANCE_MAX = 7   # 8+ costs ~8x in the band index (114 s per 50k images)
                         # and pairs unrelated random hashes
IMAGE_MIN_SIDE = 32    # smaller pictures (icons) carry too little to compare
IMAGE_ASPECT = 0.05    # log-ratio two aspect ratios may differ: resizes, not crops
# Rough bytes needed for the same picture quality, relative to JPEG (as CODEC_COST).
# Lossless formats cost more so a PNG re-save of a JPEG doesn't outrank the
# original (and drop its EXIF) just for being bigger.
IMAGE_COST = {".heic": 0.5, ".heif": 0.5, ".avif": 0.45, ".webp": 0.75,
              ".png": 2.0, ".gif": 2.0, ".tif": 3.0, ".tiff": 3.0, ".bmp": 6.0}
FULL_STEP = 2.0        # --clips, sparse keyframes: one picture per this many seconds
CLIP_MIN = 6.0         # --clips: shortest clip looked for, in seconds
CLIP_EXACT_MIN = 3     # --clips: frames compared at exact times needed to judge a clip
EXACT_TRIES = 4        # --clips: offsets tried at exact times per candidate (cached)
EXACT_SLACK = (-0.05, 0.0, 0.05)   # --clips: one frame either side of each exact time
EXACT_KEYS = 6         # --clips: clip keyframes compared at exact times, spread over it
ZOOM_KEYS = 2          # --clips: zoomed-in votes (video, mirrored) sent to the exact-time check per clip
EXACT_GOOD = 2.0       # --clips: mean bits at which an offset is taken without trying the rest
CLIP_EXTRA = 0.5       # --clips: seconds a long video must add; less shifts no sample
BUCKET_CAP = 300       # --clips: ignore hash buckets this full (logos, black)
# cheaper decoding: the frames end up 64x64, so deblocking is wasted work, and one
# thread per decoder beats frame-threading when we only need a frame or two
DECODE = ["-skip_loop_filter", "all", "-flags2", "fast"]
CACHE = os.path.abspath(os.path.expanduser(
    os.environ.get("DEDUPE_CACHE") or "~/.cache/dedupe/videos.marshal"))
OLD_CACHE = os.path.join(os.path.dirname(CACHE), "videos.json")  # converted once
CACHE_VERSION = 3
CACHE_EVERY = 30     # seconds between cache saves while reading files
INTERRUPTED = "interrupted"     # an ffmpeg was killed by a signal: don't cache

# Rough bits needed for the same picture quality, relative to H.264. Used only to
# compare bitrates across codecs when choosing which copy to keep.
CODEC_COST = {"av1": 0.5, "hevc": 0.6, "vp9": 0.65, "h264": 1.0, "vp8": 1.2,
              "mpeg4": 1.6, "msmpeg4v3": 1.8, "wmv3": 1.6, "mpeg2video": 2.2,
              "mpeg1video": 2.8, "mjpeg": 5.0}


popcount = getattr(int, "bit_count", None) or (lambda x: bin(x).count("1"))


class Killed(Exception):
    pass


def _run(cmd, timeout):
    try:
        r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL,
                           timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode < 0:
        raise Killed()              # Ctrl-C reached ffmpeg: the result means nothing
    return r


def probe(path):
    """Facts about a file's first real video stream, or None if it has none.
    One ffprobe also reads the first 15 s of packets, for the lead-in."""
    r = _run(["ffprobe", "-v", "error", "-read_intervals", "%+15",
              "-show_entries", "stream=index,codec_type,width,height,duration,codec_name"
              ":stream_disposition=attached_pic:format=duration,start_time"
              ":packet=stream_index,pts_time,flags",
              "-of", "json", path], 60)
    if r is None or r.returncode != 0:
        return None
    try:
        doc = json.loads(r.stdout)
        streams = doc.get("streams") or []
        video = [s for s in streams if s.get("codec_type") == "video"
                 and not s.get("disposition", {}).get("attached_pic")]
        if not video:
            return None             # audio only, or cover art on an audio file
        st = video[0]
        dur = float(doc.get("format", {}).get("duration") or st.get("duration") or 0)
        w, h = int(st["width"]), int(st["height"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if dur <= 0 or w <= 0 or h <= 0:
        return None
    try:
        start = float(doc.get("format", {}).get("start_time") or 0)
    except ValueError:
        start = 0.0
    # v:0, the stream frames_at() decodes: the first video stream, cover art or not
    v0 = next(s.get("index") for s in streams if s.get("codec_type") == "video")
    packets = [pk for pk in doc.get("packets") or [] if pk.get("stream_index") == v0]
    keys, upto = [], 0.0
    for pk in packets:
        try:
            t = float(pk["pts_time"]) - start
        except (KeyError, ValueError):
            continue
        upto = max(upto, t)
        if "K" in pk.get("flags", ""):
            keys.append(t)
    return {"dur": dur, "w": w, "h": h, "codec": st.get("codec_name") or "?",
            "off": lead_in(packets, start, dur), "keys": keys, "upto": upto,
            "audio": any(s.get("codec_type") == "audio" for s in streams)}


LEAD_MIN = 0.05        # seconds of lead-in below which a video starts on its first frame
STREAM_PREROLL = 10.0  # seconds a .ts seek starts early: past a broadcast GOP (0.5-5 s)


def lead_in(packets, start, dur):
    """Seconds from the file's start to its first keyframe: what a recording
    joined mid-stream (a .ts capture) carries before it can show a picture.
    Copies of it drop or keep that lead-in alike, so frames are sampled after it."""
    for pk in packets:
        if "K" in pk.get("flags", ""):
            try:
                off = float(pk["pts_time"]) - start
            except (KeyError, ValueError):
                return 0.0
            return off if LEAD_MIN <= off < dur / 2 else 0.0
    return 0.0


def bars(frames):
    """(top, bottom, left, right) black-bar size in GRID pixels: the smallest bar
    any frame with picture shows, so one dark scene can't eat real content."""
    G, found = GRID, None
    for px in frames:
        if px is None or max(px) - min(px) < picturehash.FLAT:
            continue
        rows = [max(px[y * G:(y + 1) * G]) < DARK for y in range(G)]
        cols = [max(px[x::G]) < DARK for x in range(G)]

        def run(flags):
            n = 0
            for f in flags:
                if not f:
                    break
                n += 1
            return n
        cur = (run(rows), run(rows[::-1]), run(cols), run(cols[::-1]))
        found = cur if found is None else tuple(map(min, found, cur))
    cap = int(G * 0.3)              # never crop more than 30% from a side
    return tuple(min(v, cap) for v in found) if found else (0, 0, 0, 0)


def seek_groups(times, keys, upto, stream):
    """`times` split into runs read from one seek each: a time joins the run
    before it when no keyframe in `keys` (known up to `upto` s) lies between
    them, or in a stream format when it is less than STREAM_PREROLL later."""
    runs = []
    for t in times:
        if runs and ((stream and t - runs[-1][-1] < STREAM_PREROLL) or (
                t <= upto and not any(runs[-1][-1] < k <= t for k in keys))):
            runs[-1].append(t)
        else:
            runs.append([t])
    return runs


def frames_at(path, runs, audio):
    """Raw GRIDxGRID frames at the times in `runs` (seek_groups()) and the sound
    after each, from ONE ffmpeg run: one seek per run, decoding on to the rest of
    it. If a frame comes back missing it tries a seek per time, then no sound,
    then one ffmpeg per frame, so each frame stays tied to its own time."""
    import tempfile
    times = [t for run in runs for t in run]
    n, G = len(times), GRID
    # a seek in a .ts can land past the time asked for, and the picture then waits
    # for the next keyframe: seek early, then cut to the exact time by timestamp
    pre = STREAM_PREROLL if os.path.splitext(path)[1].lower() in verify.STREAM else 0.0
    seek = [max(0.0, run[0] - pre) for run in runs]
    cmd = ["ffmpeg", "-v", "error", "-nostdin"]
    for s in seek:
        cmd += DECODE + ["-threads", "1", "-ss", f"{s:.3f}", "-i", path]

    def ms(x):
        return float(f"{x:.3f}")

    def target(t):              # where a seek of its own would cut: -ss and trim in ms
        own = max(0.0, t - pre)
        return ms(own) + (ms(t - own) if pre else 0.0)
    fc, i = [], 0
    for r, (run, s) in enumerate(zip(runs, seek)):
        rel = [ms(run[0] - s)] + [target(t) - ms(s) for t in run[1:]]   # after the seek point
        head = f"trim=start={rel[0]:.3f},setpts=PTS-STARTPTS," if pre else ""
        if len(run) > 1:
            # trim's end stops the decoder (behind select alone it runs to the end of
            # the file); 0.1 ms under each time, so a frame on it counts, as trim's >=
            pick = "+".join(f"gte(t,{d - 1e-4:.4f})*lt(prev_t,{d - 1e-4:.4f})" for d in rel[1:])
            head = (f"trim={f'start={rel[0]:.3f}:' if pre else ''}end={rel[-1] + 1:.3f},"
                    f"select='isnan(prev_t)+{pick}',")
        fc.append(f"[{r}:v:0]{head}trim=end_frame={len(run)},"
                  f"scale={G}:{G}:flags=area,format=gray,setsar=1[v{r}]")
        if audio:
            src = [f"[{r}:a:0]"] if len(run) == 1 else [f"[s{r}_{k}]" for k in range(len(run))]
            if len(run) > 1:
                fc.append(f"[{r}:a:0]asplit={len(run)}" + "".join(src))
            for k, d in enumerate(rel):
                start = f"start={d:.3f}:" if pre or k else ""
                fc.append(f"{src[k]}atrim={start}duration={AUDIO_WIN},"
                          f"asetpts=PTS-STARTPTS,aresample={AUDIO_RATE},"
                          f"aformat=sample_fmts=s16:channel_layouts=mono,"
                          f"apad=whole_dur={AUDIO_WIN}[a{i}]")
                i += 1
    fc.append("".join(f"[v{r}]" for r in range(len(runs))) + f"concat=n={len(runs)}:v=1:a=0[vout]")
    tmp = None
    if audio:
        fc.append("".join(f"[a{k}]" for k in range(n)) + f"concat=n={n}:v=0:a=1[aout]")
        fd, tmp = tempfile.mkstemp(prefix="dedupe-", suffix=".pcm")
        os.close(fd)
    cmd += ["-filter_complex", ";".join(fc), "-map", "[vout]",
            "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
    if tmp:
        cmd += ["-map", "[aout]", "-f", "s16le", "-y", tmp]
    try:
        r = _run(cmd, 300)
        sound = None
        if tmp and r is not None and r.returncode == 0:
            with open(tmp, "rb") as f:
                sound = f.read()
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    if r is not None and r.returncode == 0 and len(r.stdout) == n * G * G:
        return [r.stdout[i * G * G:(i + 1) * G * G] for i in range(n)], sound
    if len(runs) < n:           # two times on one frame (under 1 fps), or no frame within 1 s
        return frames_at(path, [[t] for t in times], audio)
    if audio:
        return frames_at(path, runs, False)    # maybe the sound was the problem
    out = []
    for t in times:
        s = max(0.0, t - pre)
        c = f"trim=start={t - s:.3f},setpts=PTS-STARTPTS," if pre else ""
        r = _run(["ffmpeg", "-v", "error", "-nostdin"] + DECODE +
                 ["-ss", f"{s:.3f}", "-i", path, "-an", "-sn", "-dn",
                  "-frames:v", "1", "-vf", f"{c}scale={G}:{G}:flags=area,format=gray",
                  "-f", "rawvideo", "pipe:1"], 120)
        ok = r is not None and r.returncode == 0 and len(r.stdout) == G * G
        out.append(r.stdout if ok else None)
    return out, None


def loudness(raw, times, dur):
    """log10 RMS of each AUDIO_BLOCKS block per window, None for blocks that
    aren't real sound (past the end of the file, or padding); None overall if
    the envelope says nothing (silence, a steady hum)."""
    import array
    a = array.array("h")
    a.frombytes(raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    step = AUDIO_WIN / AUDIO_BLOCKS
    blk = int(AUDIO_RATE * step)
    if len(a) < len(times) * AUDIO_BLOCKS * blk:
        return None
    env = []
    for w, t in enumerate(times):
        for k in range(AUDIO_BLOCKS):
            i = w * AUDIO_BLOCKS + k
            if t + (k + 1) * step > dur:
                env.append(None)        # the window ran off the end: padding
                continue
            seg = a[i * blk:(i + 1) * blk]
            rms = math.sqrt(sum(s * s for s in seg) / blk)
            # exact digital silence is what padding looks like, so it's no evidence
            env.append(math.log10(rms + 1) if rms > 0 else None)
    real = [e for e in env if e is not None]
    if len(real) < len(env) // 2:
        return None
    mean = sum(real) / len(real)
    spread = math.sqrt(sum((e - mean) ** 2 for e in real) / len(real))
    return env if spread >= AUDIO_FLAT else None


def stillness(hashes):
    """Mean bit change between consecutive frames with picture."""
    hs = [h[0] for h in hashes if h is not None]
    if len(hs) < 2:
        return 0.0
    return sum(popcount(x ^ y) for x, y in zip(hs, hs[1:])) / (len(hs) - 1)


def fingerprint(path):
    """Sampled-frame fingerprint of a video, or None if it can't be read."""
    info = probe(path)
    if info is None:
        return None
    off = info["off"]
    times = [off + (info["dur"] - off) * (i + 0.5) / FRAMES for i in range(FRAMES)]
    # every keyframe from the MP4 header, else those in ffprobe's first 15 s
    keys = leadin.mp4_keyframes(path)
    stream = os.path.splitext(path)[1].lower() in verify.STREAM
    runs = seek_groups(times, *((keys, info["dur"]) if keys is not None
                                else (info["keys"], info["upto"])), stream)
    raw, sound = frames_at(path, runs, info["audio"])
    crop = bars(raw)
    hashes = picturehash.hashes(raw, crop)
    return {"dur": info["dur"], "w": info["w"], "h": info["h"],
            "codec": info["codec"], "frames": hashes, "bars": crop, "off": off,
            "static": stillness(hashes) < STATIC,
            "audio": loudness(sound, times, info["dur"]) if sound else None}


def image_fingerprint(path):
    """{w, h, hash} of a still image, hash None if it is too small or blank; None
    if ffmpeg can't read it. EXIF rotation is applied by ffmpeg before hashing."""
    # output-side -s, not -vf: ffmpeg 8 builds HEIC tile grids in its own complex
    # filtergraph, and -vf on that stream is refused
    r = _run(["ffmpeg", "-v", "info", "-nostdin", "-i", path, "-frames:v", "1",
              "-s", f"{GRID}x{GRID}", "-sws_flags", "area", "-pix_fmt", "gray",
              "-f", "rawvideo", "pipe:1"], 60)
    if r is None or r.returncode != 0 or len(r.stdout) < GRID * GRID:
        return None
    err = r.stderr.decode(errors="ignore")
    # a HEIC's stream #0 is one 512x512 tile; the grid line has the real size
    m = (re.search(r"Tile Grid:.*?, (\d+)x(\d+)", err)
         or re.search(r"Video:.*?, (\d+)x(\d+)", err))
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    small = min(w, h) < IMAGE_MIN_SIDE
    return {"image": True, "w": w, "h": h,
            "hash": None if small else picturehash.hashes([r.stdout[:GRID * GRID]], (0, 0, 0, 0))[0]}


def _timed_frames(path, threads, keyonly):
    """[(time, GRIDxGRID frame)] from one ffmpeg pass: only the keyframes, or
    (keyonly=False) one frame per FULL_STEP seconds out of every frame."""
    G = GRID
    pre = ["-skip_frame", "nokey"] if keyonly else []
    vf = "" if keyonly else f"fps=1/{FULL_STEP:g},"
    r = _run(["ffmpeg", "-v", "info", "-nostdin"] + pre + DECODE +
             ["-threads", str(threads), "-i", path, "-an", "-sn", "-dn",
              "-vf", f"{vf}showinfo,scale={G}:{G}:flags=area,format=gray",
              "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"], 6 * 3600)
    if r is None or r.returncode != 0 or len(r.stdout) < G * G:
        return []
    times = [float(m) for m in re.findall(
        rb"Parsed_showinfo.*?pts_time:\s*(-?[\d.]+)", r.stderr)]
    raw = [r.stdout[i:i + G * G] for i in range(0, len(r.stdout) - G * G + 1, G * G)]
    return list(zip(times, raw))


def kf_max_gap(tol):
    """Mean keyframe gap above which a video is read in full: a gap wider than
    the 2*tol verify window leaves it empty. Never below 2*FULL_STEP, where
    reading in full would be no denser than the keyframes."""
    return max(2 * tol, 2 * FULL_STEP)


def keyframes(path, threads, gap, dur):
    """([[time, hash], ...], read in full?) for --clips, `dur` the fingerprint's length.
    A hash is [picture, mirror image, then the picture zoomed in by each of
    picturehash.ZOOMS]. Only keyframes are
    decoded (-skip_frame nokey), so nothing between them is rebuilt. All-intra
    videos are thinned to one per CLIP_SPACING seconds. A video whose keyframes
    are further apart than `gap` on average is read in full instead (slow, but
    only for that file)."""
    frames = _timed_frames(path, threads, True)
    full = False
    if dur > 2 * gap and len(frames) < dur / gap:
        dense = _timed_frames(path, threads, False)
        if dense:
            frames, full = dense, True
    pairs, last = [], None
    for t, px in frames:
        if last is None or t >= last + CLIP_SPACING:
            pairs.append((t, px))
            last = t
    if not pairs:
        return None, full
    crop = bars([px for _, px in pairs][::max(1, len(pairs) // 40)])
    px = [px for _, px in pairs]
    zooms = [[z and z[0] for z in picturehash.hashes(px, picturehash.inset(crop, m, GRID))]
             for m in picturehash.ZOOMS]
    out = [[round(t, 2), h + [z[i] for z in zooms]]
           for i, ((t, _), h) in enumerate(zip(pairs, picturehash.hashes(px, crop))) if h is not None]
    return out or None, full


def timeline_for(entry, gap):
    """The cached keyframe timeline, False if it must be read, None if reading
    failed before (reading again won't help). A keyframes-only timeline accepted
    at a wider gap than `gap` may be too sparse now, so it is read again, and so
    is one whose hashes lack the zoomed-in ones, or that lacks the sound timeline
    (cropped clips go unfound without)."""
    if not entry or "kf" not in entry or "snd" not in entry:
        return False
    kf = entry["kf"]
    if kf and len(kf[0][1]) < 2 + len(picturehash.ZOOMS):
        return False
    if not entry.get("kf_full") and entry.get("kf_gap", math.inf) > gap:
        return False
    return kf


def _fingerprint_job(task):
    """Runs in a worker process, so hashing (pure Python) uses every core."""
    path, need_fp, need_dense, threads, gap, dur = task
    is_image = os.path.splitext(path)[1].lower() in IMAGE_EXT
    try:
        fp = (image_fingerprint(path) if is_image else fingerprint(path)) \
            if need_fp else None
        if need_fp and need_dense:
            dur = fp["dur"] if fp else 0
        dense = keyframes(path, threads, gap, dur) + (soundclip.timeline(path),) if need_dense else None
    except Killed:
        return INTERRUPTED
    return fp, dense


def _worker_init():
    import signal
    signal.signal(signal.SIGINT, signal.SIG_IGN)    # the parent handles Ctrl-C


def fork_pool(jobs):
    """`jobs` forked workers that share this process's memory. Objects made so far
    are frozen out of the garbage collector first: each worker's first collection
    walked every inherited object, copying each page it touched (1.2 s, 20k videos)."""
    import gc
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    gc.freeze()
    return ProcessPoolExecutor(max_workers=jobs, initializer=_worker_init,
                               mp_context=multiprocessing.get_context("fork"))


def stop_pool(pool):
    """Stop a process pool now, on Ctrl-C or Cancel. Further Ctrl-Cs are ignored
    so the cleanup that follows (saving the cache) isn't cut off by a traceback,
    and running workers are ended rather than waited for at exit."""
    import signal
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    for p in list((getattr(pool, "_processes", None) or {}).values()):
        p.terminate()
    pool.shutdown(wait=False, cancel_futures=True)


# The cache file as this process last read or wrote it: (stat, entries dict).
# While the file is unchanged on disk, a save can write the entries straight
# out instead of re-reading 200 MB to merge into.
_CACHE_SEEN = (None, None)


def _cache_stat(st=None):
    if st is None:
        try:
            st = os.stat(CACHE)
        except OSError:
            return None
    return st.st_ino, st.st_size, st.st_mtime_ns


def _entries_of(doc):
    """The entries of a cache file's content; {} when it is unreadable or was made
    with other settings (every file is fingerprinted again)."""
    try:
        if doc["version"] == CACHE_VERSION and doc["frames"] == FRAMES \
                and isinstance(doc["entries"], dict):
            return doc["entries"]
    except (TypeError, KeyError):
        pass
    return {}


def load_cache():
    global _CACHE_SEEN
    try:
        st, doc = filecache.read_or_convert(CACHE, OLD_CACHE)
    except OSError as e:
        print(f"cannot read cache {CACHE}: {e}", file=sys.stderr)
        return {}
    entries = _entries_of(doc)
    if st is not None:
        _CACHE_SEEN = (_cache_stat(st), entries)
    return entries


def save_cache(entries, changed=(), removed=()):
    """Write only this scan's changes into the cache file. The file is re-read
    under a lock first, so scans running at the same time (or of different
    folders) add to one cache instead of overwriting each other's entries --
    unless nobody touched it since this process last read or wrote it."""
    global _CACHE_SEEN
    try:
        import fcntl
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE + ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            seen, mine = _CACHE_SEEN
            if entries is mine and seen is not None and seen == _cache_stat():
                disk = entries          # unchanged on disk: ours already holds it all
            else:
                disk = _entries_of(filecache.read(CACHE)[1])
                for k in changed:
                    if k in entries:
                        disk[k] = entries[k]
            for k in removed:
                disk.pop(k, None)
            st = filecache.write(CACHE, {"version": CACHE_VERSION, "frames": FRAMES,
                                         "entries": disk})
            _CACHE_SEEN = (_cache_stat(st), disk)
    except (OSError, ValueError) as e:
        print(f"cannot write cache {CACHE}: {e}", file=sys.stderr)


def prune_cache(cache, root):
    """Forget files that no longer exist: under the scanned folder, or anywhere
    else whose folder is still there (a missing folder may just be an unplugged
    drive, so that is kept). Files a scan merely skipped (another tab, a size
    limit) keep their entries. Returns the paths forgotten."""
    base = os.path.abspath(root) + os.sep
    gone = [p for p in cache if not os.path.exists(p)
            and (p.startswith(base) or os.path.isdir(os.path.dirname(p)))]
    for p in gone:
        del cache[p]
    return gone


def signature(path):
    """What 'the same file' means for a plan: size, mtime and inode unchanged."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns, st.st_ino]


def dur_tolerance(longer):
    """How far two lengths may differ and still be the same footage: enough for a
    re-mux or a trimmed second, not enough to pair a 5 s clip with a 6 s one."""
    return max(0.75, 0.03 * longer)


def audio_corr(a, b):
    """Correlation of two loudness envelopes; None if either says nothing."""
    x, y = a.get("audio"), b.get("audio")
    if not x or not y or len(x) != len(y):
        return None
    pairs = [(p, q) for p, q in zip(x, y) if p is not None and q is not None]
    if len(pairs) < len(x) // 2:
        return None
    x, y = [p for p, _ in pairs], [q for _, q in pairs]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    sxy = sum((p - mx) * (q - my) for p, q in zip(x, y))
    sxx = sum((p - mx) ** 2 for p in x)
    syy = sum((q - my) ** 2 for q in y)
    return sxy / math.sqrt(sxx * syy) if sxx and syy else None


def video_distance(a, b, maxd):
    """(mean frame distance, mirrored?, sound correlation) if a and b are the same
    footage, else None."""
    if abs(a["dur"] - b["dur"]) > dur_tolerance(max(a["dur"], b["dur"])):
        return None
    still = a["static"] and b["static"]
    limit = min(maxd, STATIC_DIST) if still else maxd
    best = None
    for mirrored in (0, 1):
        near, misses = [], 0
        for x, y in zip(a["frames"], b["frames"]):
            if x is None and y is None:
                continue                # both blank here: no evidence either way
            if x is None or y is None:
                misses += 1             # blank in one, picture in the other
                continue
            near.append(popcount(x[0] ^ y[mirrored]))
        if len(near) < FRAMES // 3:
            continue                    # too little picture to judge -- never guess
        if sum(d <= limit for d in near) < MATCH * (len(near) + misses):
            continue
        mean = sum(near) / len(near)
        if best is None or mean < best[0]:
            best = (mean, bool(mirrored))
    if best is None:
        return None
    corr = audio_corr(a, b)
    if still:
        # a near-still picture (slides, a talking head, a screen recording)
        # proves little on its own, so the sound has to agree -- or, with no
        # usable sound, the lengths must match almost exactly
        if corr is not None and corr < AUDIO_MIN_CORR:
            return None
        if corr is None and abs(a["dur"] - b["dur"]) > 0.25:
            return None
    # moving footage that matches frame for frame is the same video even if the
    # soundtrack was replaced (a re-upload with new music): no veto there
    return best[0], best[1], corr


def picture_pixels(v):
    """Picture area without black bars: padding makes a video bigger, not better."""
    t, b, l, r = v.get("bars") or (0, 0, 0, 0)
    return v["w"] * (GRID - l - r) // GRID * v["h"] * (GRID - t - b) // GRID


def quality(v):
    """Sort key, best first: resolution, then length (an untrimmed copy beats a
    trimmed one), then bitrate adjusted for codec efficiency, then name.
    A heuristic -- the interactive prompt shows the numbers so you can overrule it.
    """
    # round to ~5% so two encodes of one size don't split on a rounding pixel
    pixels = round(math.log(max(picture_pixels(v), 1), 1.05))
    if v.get("image"):
        ext = os.path.splitext(v["path"])[1].lower()
        rate = v["size"] / IMAGE_COST.get(ext, 1.0)
        return (-pixels, -round(math.log(max(rate, 1), 1.5)), v["mtime"],
                copied(v["path"]), -round(naturalness(v["path"]), 3), v["path"])
    rate = coded_rate(v)
    # bitrates within ~1.5x of each other are encoder noise, not a real quality
    # gap; there the oldest file wins, since a source predates its re-encodes
    return (-pixels, -round(v["dur"]), -round(math.log(max(rate, 1), 1.5)),
            v["mtime"], copied(v["path"]), -round(naturalness(v["path"]), 3), v["path"])


def coded_rate(v):
    """Bytes per second, adjusted for how efficient the codec is (CODEC_COST)."""
    return v["size"] / v["dur"] / CODEC_COST.get(v.get("codec"), 1.5)


def better_clip(clip, full):
    """Is the clip a better copy of its part than the full video? More than 1.1x
    the pixels, or the same picture size at over 1.5x the codec-adjusted bitrate
    (within 1.5x is encoder noise, as in quality())."""
    cp, fp = picture_pixels(clip), picture_pixels(full)
    if cp > 1.1 * fp:
        return True
    return cp * 1.1 >= fp and coded_rate(clip) > 1.5 * coded_rate(full)


def fingerprint_all(root, args, note, listing):
    """Fingerprint every video and image under root (cached). Returns the readable
    videos, the readable images, and the videos to compare byte for byte instead."""
    kinds = VIDEO_EXT | IMAGE_EXT
    paths = [(s, p) for s, p in listing
             if os.path.splitext(p)[1].lower() in kinds]
    n_img = sum(os.path.splitext(p)[1].lower() in IMAGE_EXT for _, p in paths)
    note(f"media    {len(paths) - n_img} videos, {n_img} images")
    cache = load_cache()
    want_dense = args.clips
    gap = kf_max_gap(args.clip_tolerance)
    todo, ready, seen, unsure = [], [], set(), []
    for size, p in paths:
        ap = os.path.abspath(p)
        seen.add(ap)
        sig = signature(ap)
        hit = cache.get(ap)
        if not (hit and hit.get("sig") == sig):
            hit = None
        need_fp = hit is None
        is_video = os.path.splitext(p)[1].lower() in VIDEO_EXT
        need_dense = want_dense and is_video and (
            hit is None or (hit.get("fp") and timeline_for(hit, gap) is False))
        if hit and is_video and hit.get("fp") and "off" not in hit["fp"]:
            unsure.append((size, p, ap, sig, need_dense))
        elif need_fp or need_dense:
            todo.append((size, p, ap, sig, need_fp, need_dense))
        else:
            ready.append((size, p, ap, sig))
    changed = set()
    if unsure:
        # fingerprints cached before frames were sampled after the lead-in (and
        # .ts seeks made exact): only files where that changes anything are read again
        def lead(item):
            p = item[2]
            if os.path.splitext(p)[1].lower() in verify.STREAM:
                return True
            # from the header for the MP4 family (~0.4 ms, no process), else one ffprobe
            off = leadin.offset(p)
            return LEAD_MIN <= off < cache[p]["fp"]["dur"] / 2
        step = counted("Checking cached videos", len(unsure), lambda p, _: lead(byp[p]))
        byp = {it[1]: it for it in unsure}
        flags = pmap_jobs(step, [it[1] for it in unsure], args.jobs)
        for (size, p, ap, sig, need_dense), stale in zip(unsure, flags):
            if stale:
                todo.append((size, p, ap, sig, True, want_dense))
            else:
                cache[ap] = dict(cache[ap], fp=dict(cache[ap]["fp"], off=0.0))
                changed.add(ap)
                (todo.append((size, p, ap, sig, False, True)) if need_dense
                 else ready.append((size, p, ap, sig)))
    note(f"media    {len(paths) - len(todo)} cached, {len(todo)} to fingerprint"
         + ("  (--clips reads keyframes only)" if want_dense and todo
            else ""))

    unreadable = []
    if todo:
        from concurrent.futures import ProcessPoolExecutor
        cpus = args.jobs                         # --jobs: cores to use
        workers = min(cpus, len(todo))
        threads = max(1, cpus // workers)       # few files: let each decode wider
        from concurrent.futures import as_completed
        # biggest files first, so one huge video doesn't start last and run alone
        todo.sort(key=lambda t: -t[0])
        pool = ProcessPoolExecutor(max_workers=workers, initializer=_worker_init)
        saved_at = time.monotonic()
        try:
            futures = {pool.submit(_fingerprint_job, (
                ap, nf, nd, threads, gap, None if nf else cache[ap]["fp"]["dur"])): item
                for item in todo for _, _, ap, _, nf, nd in [item]}
            # take results as they finish, so everything done is cached even
            # if a slow file is still running when the scan is stopped
            for n, fut in enumerate(as_completed(futures), 1):
                res = fut.result()
                if PROGRESS:
                    progress("Reading videos and images", n, len(todo), futures[fut][1])
                else:
                    sys.stderr.write(f"\r  fingerprinting {n}/{len(todo)}")
                    sys.stderr.flush()
                if res == INTERRUPTED:
                    raise KeyboardInterrupt
                size, p, ap, sig, need_fp, need_dense = futures[fut]
                fp, dense = res
                entry = cache.get(ap) if not need_fp else None
                entry = dict(entry) if entry else {"sig": sig, "fp": fp}
                if need_dense:
                    entry["kf"], entry["kf_full"], entry["snd"] = dense
                    entry["kf_gap"] = gap
                    entry.pop("dense", None)
                    entry.pop("dense_iv", None)
                cache[ap] = filecache.plain(entry)     # as it reads back next scan
                changed.add(ap)
                ready.append((size, p, ap, sig))
                if time.monotonic() - saved_at > CACHE_EVERY:
                    save_cache(cache, changed)  # a killed scan resumes from here
                    saved_at = time.monotonic()
        except KeyboardInterrupt:
            stop_pool(pool)
            save_cache(cache, changed)
            sys.stderr.write("\ninterrupted -- fingerprints so far are cached\n")
            raise
        pool.shutdown()
        sys.stderr.write("\n")
    gone = prune_cache(cache, root)
    pruned = len(gone)
    if todo or pruned or changed:
        save_cache(cache, changed, gone)
    if pruned:
        note(f"media    forgot {pruned} cached file{'' if pruned == 1 else 's'} "
             f"that no longer exist")

    vids, imgs, bad_img = [], [], 0
    for size, p, ap, sig in ready:
        entry = cache.get(ap) or {}
        is_image = os.path.splitext(p)[1].lower() in IMAGE_EXT
        if not entry.get("fp") or not sig:
            if is_image:
                bad_img += 1
            else:
                unreadable.append(p)
            continue
        v = dict(entry["fp"], path=p, size=size, mtime=sig[1])
        if is_image:
            imgs.append(v)
            continue
        if want_dense:
            v["kf"] = timeline_for(entry, gap) or None
            v["snd"] = entry.get("snd")
        vids.append(v)
    if unreadable:
        note(f"videos   {len(unreadable)} unreadable as video "
             f"(compared byte-for-byte instead)")
    if bad_img:
        note(f"images   {bad_img} unreadable as image (compared byte-for-byte only)")
    return vids, imgs, {os.path.abspath(p) for p in unreadable}


_MATCH = None       # (videos, lengths, maxd), inherited by forked matching workers


def _matches_for(rows, vids=None, durs=None, maxd=None):
    """[(i, [(j, match)])] for each video i in rows: every j of near-equal length
    that matches i, in index order. Pure, so it can run in any process."""
    import bisect
    if vids is None:
        vids, durs, maxd = _MATCH
    lo, hi = [], []
    for i in rows:
        a = vids[i]["dur"]
        tol = dur_tolerance(a * 1.05)
        lo.append(bisect.bisect_left(durs, a - tol))
        hi.append(bisect.bisect_right(durs, a + tol))
    # numpy drops the pairs whose frames fail, every row's window at once;
    # the few left get the full check (sound, still pictures)
    out = []
    for i, js in zip(rows, _frame_index(vids).passing(rows, lo, hi, maxd)):
        a = vids[i]
        found = []
        for j in js.tolist():
            m = video_distance(a, vids[j], maxd)
            if m is not None:
                found.append((j, m))
        out.append((i, found))
    return out


_FRAMES = (None, None)      # (the videos list, its numpy frame index) per process


def _frame_index(vids):
    global _FRAMES
    if _FRAMES[0] is not vids:
        _FRAMES = (vids, vidmatch.FrameIndex(vids, FRAMES, STATIC_DIST, MATCH))
    return _FRAMES[1]


def all_matches(vids, maxd, jobs):
    """{i: [(j, match)]} for every video, compared over `jobs` processes. Each
    video's comparisons don't depend on the others, so they can run anywhere;
    the clustering that uses them stays in order, in one process."""
    durs = [v["dur"] for v in vids]
    n = len(vids)
    if jobs <= 1 or n < 2000:       # small sets: starting workers costs more
        res = {}
        for k in range(0, n, 64):
            rows = range(k, min(k + 64, n))
            res.update(_matches_for(rows, vids, durs, maxd))
            progress("Matching similar videos", rows[-1] + 1, n, vids[rows[-1]]["path"])
        return res
    from concurrent.futures import as_completed
    global _MATCH
    # forked workers share the videos and the numpy frame index built here,
    # instead of each receiving a copy and rebuilding it
    _MATCH = (vids, durs, maxd)
    _frame_index(vids)
    chunks = [range(c, n, 256) for c in range(256)]   # interleaved: even load
    res, done = {}, 0
    pool = fork_pool(jobs)
    try:
        for fut in as_completed([pool.submit(_matches_for, c) for c in chunks]):
            part = fut.result()
            res.update(part)
            done += len(part)
            progress("Matching similar videos", done, n, vids[part[-1][0]]["path"])
    except BaseException:
        stop_pool(pool)
        raise
    finally:
        _MATCH = None
    pool.shutdown()
    return res


def damaged_among(items, idxs, check):
    """The indices of `idxs` whose file `check` finds damaged."""
    found = check([items[i] for i in idxs])
    return {i for i in idxs if items[i]["path"] in found}


def lead(items, partners, check=None, phase=None):
    """Leader clustering: the best remaining file claims every unclaimed file
    that matches IT directly. No chaining (A~B~C never pulls in an A that
    doesn't match C), and every removal is backed by a direct comparison with
    the file being kept. With `check`, each leader is checked for damage; a
    damaged one drops behind every sound copy and the claiming runs again, so
    only the files about to be kept are ever read. [(leader, [(j, match)])]."""
    rank = [quality(v) for v in items]
    bad, seen = set(), set()
    while True:
        claimed = [False] * len(items)
        groups = []
        order = sorted(range(len(items)), key=lambda i: (i in bad, rank[i]))
        for n, i in enumerate(order, 1):
            if phase and not seen:
                progress(phase, n, len(items), items[i]["path"])
            if claimed[i]:
                continue
            others = [(j, m) for j, m in partners(i) if not claimed[j]]
            if others:
                claimed[i] = True
                for j, _ in others:
                    claimed[j] = True
                others.sort(key=lambda jm: (jm[0] in bad, rank[jm[0]]))
                groups.append((i, others))
        new = [i for i, _ in groups if i not in seen]
        if check is None or not new:
            return groups
        seen.update(new)
        found = damaged_among(items, new, check)
        if not found:
            return groups
        # the next leaders come from these groups: check them all now, so even
        # a group with every copy damaged settles in one more round, not one per copy
        rest = [j for i, others in groups if i in found for j, _ in others if j not in seen]
        seen.update(rest)
        bad |= found | damaged_among(items, rest, check)


def with_damage(v, **kw):
    return dict(v, damage=verify.known(v["path"]), checked=verify.checked(v["path"]), **kw)


def safe_keep(k):
    """May the others in this group be removed? Only beside a kept copy proven
    sound, or one the user picked by number; unsure means nothing is removed."""
    return bool(k.get("chosen") or (k.get("checked") and not k.get("damage")))


def group_similar(vids, maxd, jobs=1, check=None):
    """Similar videos, grouped by lead(). Only videos of near-equal length are
    compared."""
    vids = sorted(vids, key=lambda v: v["dur"])
    matches = all_matches(vids, maxd, jobs)
    groups = [[with_damage(vids[i], dist=0.0, mirrored=False, corr=None)] +
              [with_damage(vids[j], dist=m[0], mirrored=m[1], corr=m[2]) for j, m in others]
              for i, others in lead(vids, lambda i: matches[i], check)]
    groups.sort(key=lambda g: sum(v["size"] for v in g[1:]), reverse=True)
    return groups


def aspect(v):
    """Orientation-free aspect ratio: ffmpeg reports a JPEG's stored size even
    when it applies the EXIF rotation, so width and height may come swapped."""
    return max(v["w"], v["h"]) / min(v["w"], v["h"])


def image_match(a, b, maxd):
    """(distance, mirrored?, None) if a and b show the same picture, else None."""
    if not a.get("hash") or not b.get("hash"):
        return None
    if abs(math.log(aspect(a) / aspect(b))) > IMAGE_ASPECT:
        return None
    d = [popcount(a["hash"][0] ^ b["hash"][m]) for m in (0, 1)]
    m = 0 if d[0] <= d[1] else 1
    return (float(d[m]), bool(m), None) if d[m] <= maxd else None


def group_images(imgs, maxd, check=None):
    """Grouped by lead(), as videos are. Candidates come from a band index:
    two hashes within maxd bits differ by at most maxd//4 bits in one of the four
    16-bit bands (pigeonhole), so probing each band with every flip of up to that
    many bits misses no pair."""
    import itertools
    imgs = [v for v in imgs if v.get("hash")]
    cuts = (0, 16, 32, 48, 63)
    flips = maxd // 4
    probes = [[sum(1 << b for b in bits)
               for k in range(flips + 1)
               for bits in itertools.combinations(range(cuts[n + 1] - cuts[n]), k)]
              for n in range(4)]
    hashes = [v["hash"] for v in imgs]
    close = _close_images(hashes, cuts, probes, maxd)
    # the hash test is done (close); the aspect one, a float compare, stays in
    # Python so numpy's own log can't tip a borderline case
    asp = [aspect(v) for v in imgs]
    memo = {}

    def partners(i):
        if i not in memo:       # a re-run after a damaged leader asks again
            memo[i] = [(j, (float(d), mir, None)) for j, d, mir in close(i)
                       if abs(math.log(asp[i] / asp[j])) <= IMAGE_ASPECT]
        return memo[i]
    groups = [[with_damage(imgs[i], dist=0.0, mirrored=False, corr=None)] +
              [with_damage(imgs[j], dist=m[0], mirrored=m[1], corr=None) for j, m in others]
              for i, others in lead(imgs, partners, check, "Matching similar images")]
    groups.sort(key=lambda g: sum(v["size"] for v in g[1:]), reverse=True)
    return groups


def _close_images(hashes, cuts, probes, maxd):
    """i -> [(j, distance, mirrored)]: images whose hashes are within maxd bits
    of i's, among the candidates the band index gives, all found at once."""
    found = defaultdict(list)
    pairs = imgmatch.close_pairs(hashes, cuts, probes, maxd)
    for i, j, d, m in zip(*(x.tolist() for x in pairs)):
        found[i].append((j, d, m))
    return lambda i: found.get(i, ())


_CLIPS = None       # the clip search's shared state, inherited by forked workers
_CLIP_FILES = None  # (paths, black bars) of the same videos, for the exact-time check
_CLIP_SKIP = None   # copies the similar step removes: containers only, never searched as clips


def clip_index(vids):
    """(keyframes, their times, lengths, (index, zoomed-in index)) for the clip
    search. The index is flat arrays, which forked workers share instead of
    copying: a library's index passes 800 MB as Python tuples."""
    tl = [[(t, h) for t, h in (v.get("kf") or []) if h is not None] for v in vids]
    durs = [v["dur"] for v in vids]
    return (tl, [[t for t, _ in x] for x in tl], durs,
            (clipvote.ClipIndex(tl, durs, BUCKET_CAP),
             clipvote.ClipIndex(tl, durs, BUCKET_CAP, slots=range(2, 2 + len(picturehash.ZOOMS)))))


def _clip_verify(a, b, off, mir):
    """Mean distance if clip a's keyframes sit in video b at `off` seconds."""
    import bisect
    tl, ts, _, _, maxd, tol = _CLIPS
    ok = total = 0
    for t, h in tl[a]:
        lo = bisect.bisect_left(ts[b], t + off - tol)
        hi = bisect.bisect_right(ts[b], t + off + tol)
        ds = [popcount(h[0] ^ tl[b][k][1][mir]) for k in range(lo, hi)]
        if ds and min(ds) <= maxd:
            ok += 1
            total += min(ds)
    n = len(tl[a])
    return total / ok if n and ok >= MATCH * n else None


def _clip_finds(ai):
    """(homes, overlaps) of video ai, from one vote over the index. Reads only
    the shared state, so any process can run it for any video."""
    tl, _, durs, (index, zoomed), _, tol = _CLIPS
    if ai in _CLIP_SKIP:
        return [], []
    x = tl[ai]
    # two votes are enough to look: the exact-time check, not the vote, decides
    homes_need = 2 if durs[ai] >= CLIP_MIN and len(x) >= CLIP_EXACT_MIN else math.inf
    over_need = overlaps.MIN_KEYS if len(x) >= overlaps.MIN_KEYS else math.inf
    need = min(homes_need, over_need)
    if need == math.inf or stillness([h for _, h in x]) < 2:
        return [], []                   # too few keyframes, or one frozen picture
    # any longer copy: the similar step samples by position, so even a trim
    # inside its 3% length window shifts every sample and is missed there
    longer = durs[ai] + CLIP_EXTRA
    votes = index.candidates(ai, tol, need, longer)
    plain = [c for c in votes if len(c[1]) >= homes_need and durs[c[0][0]] >= longer]
    # a cropped clip matches the long video zoomed in, never as it is. Random 2-vote
    # hits are 3x as common there, and each costs a decode: the best few only
    cropped = [c for c in (zoomed.candidates(ai, tol, homes_need, longer) if homes_need < math.inf else [])
               if durs[c[0][0]] >= longer and c[0] not in {k for k, _ in plain}][:ZOOM_KEYS]
    homes = _clip_homes(ai, [(c, True) for c in plain] + [(c, False) for c in cropped])
    shared = overlaps.of(ai, _CLIPS, MATCH, popcount,
                         [c for c in votes if len(c[1]) >= over_need])
    return homes, shared


def frames_near(path, times, threads=1):
    """For each time, the frame one before it, at it and one after (GRIDxGRID),
    from ONE ffmpeg run; None where a frame is missing."""
    G, n = GRID, len(EXACT_SLACK)
    pre = STREAM_PREROLL if os.path.splitext(path)[1].lower() in verify.STREAM else 0.0
    cmd, fc = ["ffmpeg", "-v", "error", "-nostdin"], []
    for i, t in enumerate(times):
        start = max(0.0, t + EXACT_SLACK[0])
        seek = max(0.0, start - pre)
        cmd += DECODE + ["-threads", str(threads), "-ss", f"{seek:.3f}", "-i", path]
        cut = f"trim=start={start - seek:.3f},setpts=PTS-STARTPTS," if pre else ""
        fc.append(f"[{i}:v:0]{cut}trim=end_frame={n},scale={G}:{G}:flags=area,format=gray,setsar=1,"
                  f"tpad=stop={n}:stop_mode=clone,trim=end_frame={n}[v{i}]")
    fc.append("".join(f"[v{i}]" for i in range(len(times))) + f"concat=n={len(times)}:v=1:a=0[o]")
    r = _run(cmd + ["-filter_complex", ";".join(fc), "-map", "[o]", "-fps_mode", "passthrough",
                    "-f", "rawvideo", "pipe:1"], 300)
    if r is None or r.returncode != 0 or len(r.stdout) != len(times) * n * G * G:
        return [[None] * n for _ in times]
    return [[r.stdout[(i * n + k) * G * G:(i * n + k + 1) * G * G] for k in range(n)]
            for i in range(len(times))]


def _exact_distance(a, b, off, mir, threads=1):
    """[mean distance, crop margin] if clip a's keyframes match video b's frames
    decoded at exactly their times + off (one ffmpeg run) and cut in by one margin of
    picturehash.MARGINS, else None. The keyframes checked land just after a keyframe of b."""
    tl, ts, durs, _, maxd, _ = _CLIPS
    paths, bars = _CLIP_FILES
    keys = [(t, h) for t, h in tl[a] if 0 <= t + off <= durs[b] - 0.05]
    # most of the clip must lie inside b, as the keyframe check asks: a clip hanging
    # off its end matched on the few keyframes left over (8 s of a 30 s clip)
    if len(keys) < max(CLIP_EXACT_MIN, MATCH * len(tl[a])):
        return None

    def decode_cost(t):
        k = bisect.bisect_right(ts[b], t + off) - 1
        return t + off - (ts[b][k] if k >= 0 else 0.0)
    keys = sorted(keys, key=lambda k: decode_cost(k[0]))[:EXACT_KEYS]
    need = next(c for c in range(len(keys) + 1) if c >= MATCH * len(keys))
    n = len(EXACT_SLACK)
    # a crop is the same all through a clip: one margin. The cheapest keyframes that
    # alone can fail every margin go first, so a wrong candidate skips the costly rest
    ds = {m: [] for m in picturehash.MARGINS}
    first = len(keys) - need + 1
    for part in (keys[:first], keys[first:]):
        if not part:
            continue
        near = frames_near(paths[b], [t + off for t, _ in part], threads)
        flat = [px for trio in near for px in trio]
        for m in list(ds):
            hb = picturehash.hashes(flat, picturehash.inset(bars[b], m, GRID))
            for i, (_, h) in enumerate(part):
                hs = [popcount(h[0] ^ x[mir]) for x in hb[i * n:(i + 1) * n] if x]
                ds[m].append(min(hs) if hs else math.inf)
            if sum(x > maxd for x in ds[m]) > len(keys) - need:
                del ds[m]
        if not ds:
            return None
    best = None
    for m, got in ds.items():
        close = [x for x in got if x <= maxd]     # at least `need`, so at least 3
        d = sum(close) / len(close)
        # the least crop that fits: noise must not call an uncut clip cropped
        if best is None or d < best[0] - 1:
            best = [d, m]
    return best


def exact_clip_checks(pending, jobs):
    """{(a, b, off, mir): [distance, crop margin] or None} for clip candidates the keyframes
    could not settle, decoded at exact times over `jobs` threads and cached per
    pair of file states. Offsets for one clip and video are tried best lined-up
    first and stop at a near-perfect match. A match that also fits a clip-length
    away is footage too uniform to place, and counts as no match."""
    if not pending:
        return {}
    from concurrent.futures import ThreadPoolExecutor
    tl, ts, durs, _, maxd, _ = _CLIPS
    paths = _CLIP_FILES[0]
    cache = filecache.FileCache(CACHE, "clipchecks")
    running, lock = [0], threading.Lock()

    def cached(a, b, off, mir):
        sa, sb = filecache.state(paths[a]), filecache.state(paths[b])
        field = f"{os.path.abspath(paths[b])}|{sb}|{off:.2f}|{mir}"
        hit = cache.get(paths[a], field, sa)
        if hit is filecache.MISSING or not (hit is None or isinstance(hit, list)):
            # a bare distance has no crop margin: worked out again
            # the cores other pairs leave idle: frame threads decode the same
            # bytes, and a 720p check runs 3.7x faster on 8 of them
            hit = _exact_distance(a, b, off, mir, max(1, jobs // max(1, running[0])))
            cache.put(paths[a], field, hit, sa)
        return hit

    def lined_up(t):
        # clip keyframes landing on a matching keyframe of b: the right offset
        # usually has the most, so the loop below reaches it first
        a, b, off, mir = t
        good = [d for c, h in tl[a]
                for k in range(bisect.bisect_left(ts[b], c + off - 0.05), bisect.bisect_right(ts[b], c + off + 0.05))
                if (d := popcount(h[0] ^ tl[b][k][1][mir])) <= maxd]
        return -len(good), min(good, default=math.inf)

    def placed(a, b, off, mir):
        span = durs[a]
        far = [off + k * span for k in (-1, 1) if 0 <= off + k * span and off + (k + 1) * span <= durs[b]]
        return not any(cached(a, b, f, mir) is not None for f in far)

    def pair(tasks):
        with lock:
            running[0] += 1
        try:
            # the closest match that passes the far test; the far test runs only
            # on a candidate that can still win
            seen = []
            for t in sorted(tasks, key=lined_up):
                d = cached(*t)
                if d is not None and d[0] <= EXACT_GOOD and placed(*t):
                    return {t: d}       # a near-perfect match: the right offset
                if d is not None and d[0] > EXACT_GOOD:
                    seen.append((d, t))
            for d, t in sorted(seen, key=lambda x: x[0][0]):
                if placed(*t):
                    return {t: d}
            return {}
        finally:
            with lock:
                running[0] -= 1
    by_pair = defaultdict(list)
    for t in pending:
        by_pair[(t[0], t[1], t[3])].append(t)
    try:
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
            found = {}
            for part in ex.map(pair, by_pair.values()):
                found.update(part)
        return {t: found.get(t) for t in pending}
    finally:
        cache.save()


def _window_distance(a, b, off):
    """[mean distance, mirrored, cropped] if clip a's frames match one crop window
    of video b's frames at the same moments (+ off), else None. Both sides are
    decoded at evenly spaced times, so the clip's own keyframes don't matter."""
    _, _, durs, _, maxd, _ = _CLIPS
    paths, bars = _CLIP_FILES
    if off < -CLIP_EXTRA or off + durs[a] > durs[b] + CLIP_EXTRA:
        return None                     # the whole clip must lie inside b
    lo, hi = max(0.0, -off) + 0.1, min(durs[a], durs[b] - off) - 0.2
    if hi <= lo:
        return None
    times = [lo + (hi - lo) * (i + 0.5) / EXACT_KEYS for i in range(EXACT_KEYS)]
    mid = len(EXACT_SLACK) // 2
    own = picturehash.hashes([trio[mid] for trio in frames_near(paths[a], times)], bars[a])
    keep = [i for i, h in enumerate(own) if h]
    if len(keep) < CLIP_EXACT_MIN:
        return None
    trios = frames_near(paths[b], [times[i] + off for i in keep])
    # windows sit inside b's black bars, like every other hash of b
    t, bt, l, r = bars[b]
    sy, sx = (GRID - t - bt) / GRID, (GRID - l - r) / GRID
    wins = list(dict.fromkeys(
        (t + round(y * sy), bt + round(y2 * sy), l + round(x * sx), r + round(x2 * sx))
        for y, y2, x, x2 in picturehash.windows(GRID, GRID - 2 * picturehash.MARGINS[-1])))
    best = picturehash.best_window([own[i][0] for i in keep], trios, wins, maxd, MATCH)
    if best is None:
        return None
    d, w, mir = best
    return [d, bool(mir), tuple(w) != tuple(bars[b])]


def sound_clip_homes(vids, homes, stand_in, jobs):
    """{clip: [(container, offset s, dist, mirrored, cropped)]} for clips the
    pictures placed nowhere: placed by their sound (soundclip.py), then confirmed
    on frames decoded there at any crop window. Cached per pair of file states."""
    from concurrent.futures import ThreadPoolExecutor
    durs = _CLIPS[2]
    paths = _CLIP_FILES[0]
    lone = [ai for ai in homes if not homes[ai] and ai not in _CLIP_SKIP and vids[ai].get("snd")
            and durs[ai] >= CLIP_MIN]
    if not lone:
        return {}
    index = soundclip.SoundIndex([v.get("snd") for v in vids], durs)
    tasks = [(ai, bi, off) for ai in lone for bi, off in index.locate(ai, durs[ai] + CLIP_EXTRA)]
    if not tasks:
        return {}
    cache = filecache.FileCache(CACHE, "soundchecks")

    def check(task):
        ai, bi, off = task
        sa, sb = filecache.state(paths[ai]), filecache.state(paths[bi])
        field = f"{os.path.abspath(paths[bi])}|{sb}|{off:.1f}"
        hit = cache.get(paths[ai], field, sa)
        if hit is filecache.MISSING:
            fine = soundclip.refine(paths[ai], paths[bi], off, durs[ai])
            found = _window_distance(ai, bi, fine)
            hit = [fine] + found if found else None
            cache.put(paths[ai], field, hit, sa)
        return task, hit
    out = defaultdict(list)
    try:
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
            for (ai, bi, _), hit in ex.map(check, tasks):
                if hit is None:
                    continue
                off, d, mir, cropped = hit
                if bi in stand_in:
                    bi, mir = stand_in[bi][0], mir != stand_in[bi][1]
                if bi != ai:
                    out[ai].append((bi, off, d, mir, int(cropped)))
    finally:
        cache.save()
    return dict(out)


def _clip_homes(ai, votes):
    """[(container, offset s, dist, mirrored)] for clip ai, from its strong votes,
    each with whether keyframes may settle it. A dist of None marks an offset left
    to exact_clip_checks()."""
    tl, ts, durs, _, _, tol = _CLIPS
    tried, sent, homes = [], set(), []
    for ((bi, mir), offs), plain in votes:
        if len(tried) >= 8:
            break
        off = sorted(offs)[len(offs) // 2]      # median: the bin's real offset
        if any(b == bi and m == mir and abs(o - off) <= 2 * tol for b, o, m in tried):
            continue
        # keyframe-only evidence is loose (any keyframe within `tol`), so it needs
        # the full vote; a thinner vote goes straight to the exact-time check, and so
        # does a zoomed-in one: zooming footage passes the loose check uncropped
        d = _clip_verify(ai, bi, off, mir) if plain and len(offs) >= max(3, 0.2 * len(tl[ai])) else None
        if d is None:
            # the long video's keyframes fall elsewhere (a clip cut mid-scene,
            # denser keyframes): judged later on frames decoded at exact times.
            # Keyframes that line up give the offset to the frame, so each voted
            # offset is tried, most-voted first (a 5 s bin's median can be seconds off)
            exact = sorted({round(o, 2) for o in offs}, key=lambda o: (-sum(abs(x - o) < 0.05 for x in offs), abs(o - off)))
            # then offsets that line one clip keyframe up with a nearby keyframe of
            # the long video, closest pictures first (a vote can come from a wrong pair)
            pairs = sorted((popcount(h[0] ^ tl[bi][k][1][mir]), round(ts[bi][k] - t, 2))
                           for t, h in tl[ai]
                           for k in range(bisect.bisect_left(ts[bi], t + off - tol),
                                          bisect.bisect_right(ts[bi], t + off + tol)))
            exact += [o for _, o in pairs if o not in exact]
            for o in exact[:EXACT_TRIES]:
                if (bi, o, mir) not in sent:
                    sent.add((bi, o, mir))
                    homes.append((bi, o, None, bool(mir)))
            continue
        tried.append((bi, off, mir))
        # A real clip sits at one place. If it also fits a clip-length or
        # more away, the footage is too uniform to place (a still slide, a
        # static camera), so it proves nothing -- leave it alone.
        span = durs[ai]
        far = [off + k * span for k in (-3, -2, -1, 1, 2, 3)
               if 0 <= off + k * span and off + (k + 1) * span <= durs[bi]]
        if any(_clip_verify(ai, bi, f, mir) is not None for f in far):
            continue
        homes.append((bi, off, d, bool(mir)))
    return homes


def _clip_chunk(rows):
    return [(ai,) + _clip_finds(ai) for ai in rows]


def all_clip_homes(vids, jobs):
    """({clip: homes}, {video: overlaps}) over `jobs` processes. Workers are
    forked so they share the index already in memory; with spawn each would
    need its own copy."""
    n, out, over = len(vids), {}, {}
    phase = "Finding clips inside longer videos"
    if jobs <= 1 or n < 2000:
        for ai in range(n):
            progress(phase, ai + 1, n, vids[ai]["path"])
            out[ai], over[ai] = _clip_finds(ai)
        return out, over
    from concurrent.futures import as_completed
    chunks = [range(c, n, 512) for c in range(512)]   # interleaved: even load
    pool = fork_pool(jobs)
    done = 0
    try:
        for fut in as_completed([pool.submit(_clip_chunk, c) for c in chunks]):
            part = fut.result()
            for ai, homes, shared in part:
                out[ai], over[ai] = homes, shared
            done += len(part)
            progress(phase, done, n, vids[part[-1][0]]["path"])
    except BaseException:
        stop_pool(pool)
        raise
    pool.shutdown()
    return out, over


def find_clips(vids, maxd, tol, jobs=1, check=None, stays=None):
    """Videos that are a cut-out of a longer one, and pairs that only share part
    of their footage: ([(container, [clips])], [held], [overlapping pairs]).

    Every keyframe hash is indexed by four 16-bit bands; two pictures within a
    few bits share a band, so a clip's keyframes vote for (video, time offset)
    pairs, offsets rounded to `tol` seconds. Only the best-voted offsets are
    verified picture by picture: each clip keyframe against the longer video's
    keyframes within `tol` seconds of where it should be, in both orientations.
    The two files' keyframes never have to sit at the same moment."""
    global _CLIPS, _CLIP_FILES, _CLIP_SKIP
    at = {v["path"]: i for i, v in enumerate(vids)}
    # removed copy -> (its keeper, mirrored against it)
    stand_in = {at[p]: (at[k], mir) for p, (k, mir) in (stays or {}).items() if p in at and k in at}
    _CLIP_SKIP = set(stand_in)
    _CLIPS = clip_index(vids) + (maxd, tol)
    _CLIP_FILES = ([v["path"] for v in vids], [v.get("bars") or (0, 0, 0, 0) for v in vids])
    try:
        homes, shared = all_clip_homes(vids, jobs)
        exact = {}

        def settled(ai):
            # a match inside a removed copy is a match inside the copy that stays,
            # but never the clip itself (a keeper trimmed shorter than its copy)
            out = []
            for bi, off, d, mir in homes[ai]:
                d, crop = exact.get((ai, bi, off, mir)) or (None, 0) if d is None else (d, 0)
                if bi in stand_in:
                    bi, mir = stand_in[bi][0], mir != stand_in[bi][1]
                if d is not None and bi != ai:
                    out.append((bi, off, d, mir, crop))
            return out

        def unsettled(inside):
            return [(ai, bi, off, mir) for ai in homes for bi, off, d, mir in homes[ai]
                    if d is None and inside(ai, bi)]
        exact.update(exact_clip_checks(unsettled(lambda ai, bi: bi not in stand_in), jobs))
        # a removed copy is decoded only for clips its keeper does not already hold
        held = {ai: {h[0] for h in settled(ai)} for ai in homes}
        exact.update(exact_clip_checks(unsettled(
            lambda ai, bi: bi in stand_in and stand_in[bi][0] not in held[ai]), jobs))
        for ai in homes:
            homes[ai] = settled(ai)
        homes.update(sound_clip_homes(vids, homes, stand_in, jobs))
        # in clip order, as workers finish in any order: ties below depend on it
        contained = {ai: homes[ai] for ai in sorted(homes) if homes[ai]}
    finally:
        _CLIPS = _CLIP_FILES = _CLIP_SKIP = None     # free the index before grouping

    def place(bad):
        # longest clips first, so a clip of a clip ends up attached to a video
        # that is being kept; a clip is only removed when its container stays,
        # and never into a container found damaged
        removed, by_container, sharp_in = set(), defaultdict(list), defaultdict(list)
        for ai in sorted(contained, key=lambda i: -vids[i]["dur"]):
            homes = [c for c in contained[ai] if c[0] not in removed and c[0] not in bad]
            if not homes:
                continue
            bi, off, d, mir, crop = max(homes, key=lambda c: (vids[c[0]]["dur"], -c[2]))
            start = max(0.0, off)
            clip = with_damage(vids[ai], dist=d, mirrored=mir, cropped=crop > 0,
                               at=(start, start + vids[ai]["dur"]))
            if better_clip(vids[ai], vids[bi]):
                # the clip is the better copy of that part, so both stay; listed
                # so the user can choose
                sharp_in[bi].append(dict(clip, sharper=True))
                continue
            removed.add(ai)
            by_container[bi].append(clip)
        keep = [bi for bi in list(by_container) + list(sharp_in) if bi not in removed]
        return removed, by_container, sharp_in, keep

    bad, seen = set(), set()
    while True:
        removed, by_container, sharp_in, keep = place(bad)
        new = [bi for bi in keep if bi not in seen]
        if check is None or not new:
            break
        seen.update(new)
        found = damaged_among(vids, new, check)
        if not found:
            break
        bad |= found
    out = [(with_damage(vids[bi], dist=0.0, mirrored=False), clips)
           for bi, clips in by_container.items() if bi not in removed]
    out.sort(key=lambda g: sum(v["size"] for v in g[1]), reverse=True)
    held = [(with_damage(vids[bi], dist=0.0, mirrored=False, hold=True), clips)
            for bi, clips in sharp_in.items() if bi not in removed]
    return out, held, overlap_groups(vids, shared, removed | set(stand_in))


def overlap_groups(vids, shared, removed):
    """One group per pair sharing footage: the longer video first, the other
    with the shared stretch in the first one's time. Both stay; nothing in a
    pair is ever suggested for the Trash. Clips already removed are left out."""
    groups = []
    for ai in sorted(shared):
        for bi, off, d, mir, a0, a1 in shared[ai]:
            if ai in removed or bi in removed:
                continue
            k, o, at = (ai, bi, (a0, a1)) if vids[ai]["dur"] >= vids[bi]["dur"] else (bi, ai, (a0 + off, a1 + off))
            groups.append((with_damage(vids[k], dist=0.0, mirrored=False, hold=True, overlap=True),
                           [with_damage(vids[o], dist=d, mirrored=mir, shared=at)]))
    return groups


def clock(sec):
    m, s = divmod(int(round(sec)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def link(path, stream=sys.stderr):
    """Absolute path, as an OSC 8 hyperlink when `stream` is a terminal, so it is
    clickable even with spaces in it (iTerm2, Warp, VS Code, Ghostty, WezTerm)."""
    full = os.path.abspath(path)
    if not stream.isatty():
        return full
    from urllib.parse import quote
    return f"\033]8;;file://{quote(full)}\033\\{full}\033]8;;\033\\"


def describe(v):
    if v.get("image"):
        ext = os.path.splitext(v["path"])[1].lower().lstrip(".") or "?"
        return f"{v['w']}x{v['h']}  {ext}  {human(v['size'])}"
    kbps = v["size"] * 8 / v["dur"] / 1e3
    rate = f"{kbps / 1e3:.1f} Mb/s" if kbps >= 1000 else f"{kbps:.0f} kb/s"
    return (f"{v['w']}x{v['h']}  {v.get('codec', '?')}  {clock(v['dur'])}  "
            f"{human(v['size'])}  {rate}")


def tags(v, kept=False):
    t = [f"DAMAGED ({v['damage']})"] if v.get("damage") else []
    if kept and not v.get("damage") and not v.get("checked"):
        t.append("not checked")
    if v.get("mirrored"):
        t.append("mirrored")
    if v.get("cropped"):
        t.append("cropped")
    if v.get("at"):
        t.append(f"clip at {clock(v['at'][0])}-{clock(v['at'][1])}")
    if v.get("shared"):
        t.append(f"shares {clock(v['shared'][0])}-{clock(v['shared'][1])} of the first")
    if v.get("corr") is not None:
        t.append(f"sound match {v['corr']:.2f}" if v["corr"] >= AUDIO_MIN_CORR
                 else "different soundtrack")
    return ("  " + ", ".join(t)) if t else ""


def select_videos(groups, root, interactive, match, noun="videos"):
    """Pick a keeper per group. Default is the best quality; ask when interactive.
    `match(a, b)` is None unless a and b are the same footage or picture.
    Returns ([(keep, [remove])], quit?)."""
    plan, auto_rest = [], not interactive
    for gi, g in enumerate(groups, 1):
        if auto_rest:
            plan.append((g[0], g[1:]))
            continue
        reclaim = sum(v["size"] for v in g[1:])
        sys.stderr.write(f"\n== [group {gi}/{len(groups)}] {len(g)} similar {noun} "
                         f"(reclaim up to {human(reclaim)})\n")
        for i, v in enumerate(g, 1):
            tag = f"best{tags(v, True)}" if i == 1 else f"distance {v['dist']:.1f}/63{tags(v)}"
            sys.stderr.write(f"  [{i}] {describe(v)}   {tag}\n        {link(v['path'])}\n")
        nums = [str(i) for i in range(1, len(g) + 1)]
        ans = ask(f"  Type the number to KEEP. Every other copy goes to the "
                  f"Trash.\n"
                  f"      Enter   keep [1] (best), trash the others\n"
                  f"      1-{len(g)}     keep that one, trash the others\n"
                  f"      k       keep all, trash nothing\n"
                  f"      a       keep the best in this and every remaining group\n"
                  f"{Q}  > ",
                  [""] + nums + ["k", "a", "q"])
        if ans == "q":
            return plan, True
        if ans == "k":
            continue
        if ans == "a":
            auto_rest = True
            ans = ""
        keep = g[int(ans) - 1] if ans else g[0]
        if ans:
            keep["chosen"] = True       # picked by number: the user's call, damage or not
        if keep is not g[0]:
            # the chosen file was only compared with the best one; leave alone
            # anything it doesn't itself match rather than delete on second-hand
            # evidence
            rest = [v for v in g if v is not keep and
                    (v is g[0] or match(keep, v) is not None)]
            plan.append((keep, rest))
        else:
            plan.append((g[0], g[1:]))
    return plan, False


def select_clips(groups, root, interactive):
    """Clip groups: the long video always stays; ask which clips to remove."""
    plan, auto_rest = [], not interactive
    for gi, (keep, clips) in enumerate(groups, 1):
        if auto_rest:
            plan.append((keep, clips))
            continue
        sys.stderr.write(f"\n== [clips {gi}/{len(groups)}] {len(clips)} clip"
                         f"{'' if len(clips) == 1 else 's'} cut from one video "
                         f"(reclaim {human(sum(v['size'] for v in clips))})\n"
                         f"  keep  {describe(keep)}\n        {link(keep['path'])}\n")
        for i, v in enumerate(clips, 1):
            sys.stderr.write(f"  [{i}] {describe(v)}   distance {v['dist']:.1f}/63"
                             f"{tags(v)}\n        {link(v['path'])}\n")
        nums = [str(i) for i in range(1, len(clips) + 1)]
        ans = ask(f"  The long video always stays. Trash the clips cut from it?\n"
                  f"      Enter   trash every clip listed\n"
                  f"      1-{len(clips)}     keep that clip, trash the other clips\n"
                  f"      k       keep all clips, trash nothing\n"
                  f"      a       trash the clips in this and every remaining group\n"
                  f"{Q}  > ",
                  [""] + nums + ["k", "a", "q"])
        if ans == "q":
            break
        if ans == "k":
            continue
        if ans == "a":
            auto_rest = True
        rest = [v for i, v in enumerate(clips, 1) if str(i) != ans]
        if rest:
            plan.append((keep, rest))
    return plan


def damage_check(args):
    """check(files) -> {path: reason} for lead() and find_clips, over --jobs."""
    def check(vs):
        try:
            return verify.check(vs, CACHE, args.jobs, progress)
        except verify.Interrupted:
            raise KeyboardInterrupt
    return check


def video_select(vids, args, note):
    """Decide what to remove among similar videos (and clips with --clips).
    Returns ([(keep_video, [remove_videos])], number of groups found, quit?)."""
    check = damage_check(args)
    groups = (group_similar(vids, args.video_distance, args.jobs, check)
              if len(vids) > 1 else [])
    note(f"videos   {len(groups)} groups of similar videos")
    maxd = args.video_distance
    plan, quit_ = select_videos(groups, args.root, args.interactive,
                                lambda a, b: video_distance(a, b, maxd))
    n_groups = len(groups)

    if args.clips and not quit_:
        removed = {v["path"] for _, r in plan for v in r}
        # a copy about to be removed is never searched as a clip, but a clip found
        # inside it belongs to the copy that stays (its group's keeper)
        stays = {v["path"]: (k["path"], bool(v.get("mirrored"))) for k, r in plan for v in r}
        found, held, overlapping = find_clips(vids, args.video_distance,
                                              args.clip_tolerance, args.jobs, check, stays)
        clip_groups = [(k, c) for k, c in found if k["path"] not in removed]
        note(f"videos   {sum(len(c) for _, c in clip_groups)} clips found inside "
             f"{len(clip_groups)} longer video{'' if len(clip_groups) == 1 else 's'}")
        sharper = sum(len(c) for _, c in held)
        if sharper:
            note(f"videos   {sharper} more clip{'' if sharper == 1 else 's'} kept: "
                 f"a better copy (resolution or bitrate) than the full video they come from")
        plan += select_clips(clip_groups, args.root, args.interactive)
        if overlapping:
            note(f"videos   {len(overlapping)} pair{'' if len(overlapping) == 1 else 's'} "
                 f"of videos sharing part of their footage (both kept)")
        # listed with nothing to remove: both copies stay unless the user picks
        plan += held + overlapping
        n_groups += len(clip_groups) + len(held) + len(overlapping)
    return plan, n_groups, quit_


def image_select(imgs, exact_groups_found, exact_plan, args, note):
    """Similar images among what the byte-for-byte step leaves: one copy per
    identical set (its keeper, or the first path if no choice was made), so a
    decision taken there is never reopened here.
    Returns ([(keep_image, [remove_images])], number of groups found)."""
    rep = {}
    for _, keep, remove in exact_plan:
        for p in keep + remove:
            rep[os.path.abspath(p)] = os.path.abspath(keep[0])
    for _, paths in exact_groups_found:
        for p in paths:
            rep.setdefault(os.path.abspath(p), os.path.abspath(paths[0]))
    pool = [v for v in imgs
            if rep.get(os.path.abspath(v["path"]), os.path.abspath(v["path"]))
            == os.path.abspath(v["path"])]
    maxd = args.image_distance
    groups = group_images(pool, maxd, damage_check(args)) if len(pool) > 1 else []
    note(f"images   {len(groups)} groups of similar images")
    plan, _ = select_videos(groups, args.root, args.interactive,
                            lambda a, b: image_match(a, b, maxd), "images")
    return plan, len(groups)


def video_doc(plan):
    """Plan-file groups for similar videos: per-file signatures, no shared hash."""
    out = []
    for keep, remove in plan:
        files = [keep] + remove
        # sharper clips, or a kept copy not proven sound: everything stays by default
        held = keep.get("hold") or not safe_keep(keep)
        out.append({
            "kind": "similar",
            "keep": [os.path.abspath(v["path"]) for v in (files if held else [keep])],
            "remove": [] if held else [os.path.abspath(v["path"]) for v in remove],
            "sig": {os.path.abspath(v["path"]): signature(v["path"]) for v in files},
        })
    return out


def video_json(plan):
    return [{"kind": "similar", "media": "image" if k.get("image") else "video",
             "hold": bool(k.get("hold")), "overlap": bool(k.get("overlap")),
             "keep": k["path"], "keep_info": describe(k), "keep_size": k["size"],
             "keep_damage": k.get("damage"), "keep_checked": bool(k.get("checked")),
             "remove": [{"path": v["path"], "distance": v["dist"],
                         "mirrored": v.get("mirrored", False),
                         "cropped": bool(v.get("cropped")),
                         "sharper": bool(v.get("sharper")),
                         "clip_at": v.get("at"), "sound": v.get("corr"),
                         "damage": v.get("damage"), "shared": v.get("shared"),
                         "size": v["size"], "info": describe(v)} for v in r],
             "reclaimable": sum(v["size"] for v in r)} for k, r in plan]


def video_print(plan):
    for keep, remove in plan:
        if keep.get("overlap"):
            print("\n== two videos sharing part of their footage (both kept)")
            print(f"   keep    {link(keep['path'], sys.stdout)}   [{describe(keep)}]")
            for v in remove:
                print(f"   keep    {link(v['path'], sys.stdout)}   [{describe(v)}]{tags(v)}")
            continue
        if keep.get("hold"):
            print(f"\n== a video and {len(remove)} sharper clip"
                  f"{'' if len(remove) == 1 else 's'} of it (both kept)")
            print(f"   keep    {link(keep['path'], sys.stdout)}   [{describe(keep)}]{tags(keep, True)}")
            for v in remove:
                print(f"   keep    {link(v['path'], sys.stdout)}   [{describe(v)}]{tags(v)}  sharper")
            continue
        if not safe_keep(keep):
            print(f"\n== {1 + len(remove)} similar files, all kept: the copy that would "
                  f"stay is {'damaged' if keep.get('damage') else 'not checked'}")
            for v in [keep] + remove:
                print(f"   keep    {link(v['path'], sys.stdout)}   [{describe(v)}]{tags(v, v is keep)}")
            continue
        what = (f"a video and {len(remove)} clip{'' if len(remove) == 1 else 's'} of it"
                if any(v.get("at") for v in remove)
                else f"{1 + len(remove)} similar "
                     f"{'images' if keep.get('image') else 'videos'}")
        print(f"\n== {what} (reclaim {human(sum(v['size'] for v in remove))})")
        print(f"   keep    {link(keep['path'], sys.stdout)}   [{describe(keep)}]{tags(keep, True)}")
        for v in remove:
            print(f"   remove  {link(v['path'], sys.stdout)}   [{describe(v)}]{tags(v)}")


def shutil_which(name):
    import shutil
    return shutil.which(name)


PLAN_VERSION = 2
READABLE_PLANS = (1, 2)
PLAN_FILE = "dedupe-plan.json"


def exact_groups(plan):
    """Plan-file groups for byte-identical copies, with a content hash per group
    so that applying the plan later can prove the files are still the ones that
    were compared."""
    groups = []
    for i, (size, keep, remove) in enumerate(plan, 1):
        h = (FULL_HASH.get(keep[0]) or digest(keep[0], size, partial=False)) if size else b""
        progress("Saving the plan", i, len(plan), keep[0])
        groups.append({"kind": "exact", "size": size, "hash": h.hex() if h else "",
                       "keep": [os.path.abspath(p) for p in keep],
                       "remove": [os.path.abspath(p) for p in remove]})
    return groups


REPORT_FILE = "dedupe-report.json"


def save_report(root, text, note):
    """Keep a copy of the --json report in the scanned folder. Written to a temp
    file and renamed, so a failed write never leaves a half-written report; a
    folder that can't be written to only costs a warning, not the scan."""
    path = os.path.join(os.path.abspath(root), REPORT_FILE)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        print(f"could not save report to {path}: {e.strerror or e}", file=sys.stderr)
        return
    note(f"report saved to {path}")


def write_plan(path, root, groups, reclaimable, note):
    doc = {"tool": "dedupe.py", "version": PLAN_VERSION,
           "root": os.path.abspath(root),
           "reclaimable_bytes": reclaimable,
           "groups": groups}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")
    note(f"plan saved to {os.path.abspath(path)}")


def apply_plan(path, ask_first, note):
    """Carry out a saved plan. Every file is re-verified against the hash recorded
    at scan time; anything that changed, moved or vanished is skipped, not guessed.
    """
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        sys.exit(f"cannot read plan: {e}")
    if doc.get("tool") != "dedupe.py" or doc.get("version") not in READABLE_PLANS:
        sys.exit(f"not a dedupe.py plan (v{'/v'.join(map(str, READABLE_PLANS))}): {path}")

    groups = doc["groups"]
    n_files = sum(len(g["remove"]) for g in groups)
    total = doc.get("reclaimable_bytes", 0)
    sys.stderr.write(f"\nplan: {path}\n"
                     f"  {len(groups)} groups, {n_files} files to trash, "
                     f"{human(total)} reclaimable\n")
    if ask_first and sys.stdin.isatty():
        sane_tty()
        sys.stderr.write(f"Move these {n_files} files to the Trash? [yes/no] > ")
        sys.stderr.flush()
        if sys.stdin.readline().strip().lower() not in ("y", "yes"):
            sys.exit("aborted")

    def matches(p, size, want):
        """True if p is still exactly the file that was scanned."""
        try:
            if os.path.getsize(p) != size:
                return False
        except OSError:
            return False
        if not want:                      # empty file: size is the whole story
            return size == 0
        got = digest(p, size, partial=False)
        return got is not None and got.hex() == want

    doomed, freed_of = [], {}
    skipped = missing = 0
    for g in groups:
        if not g["remove"]:
            continue                      # nothing chosen for the Trash here
        # a group may keep nothing (the app's "Trash all"): then there is no
        # keeper to check against, and each file is still verified on its own
        wipe = not g["keep"]
        if g.get("kind") == "similar":
            # different bytes by design, so no shared hash: each file must still
            # be exactly the one that was looked at (size, mtime, inode)
            sig = g["sig"]
            keeper = next((k for k in g["keep"]
                           if sig.get(k) and signature(k) == sig[k]), None)
            if keeper is None and not wipe:
                note(f"skip group: the copy to keep is missing or changed "
                     f"({g['keep'][:1]})")
                skipped += len(g["remove"])
                continue
            for p in g["remove"]:
                if not os.path.exists(p):
                    missing += 1
                    continue
                if keeper and os.path.samefile(p, keeper):
                    continue
                if not sig.get(p) or signature(p) != sig[p]:
                    note(f"skip {p}: changed since the plan was made")
                    skipped += 1
                    continue
                doomed.append(p)
                freed_of[p] = sig[p][0]
            continue
        size, want = g["size"], g["hash"]
        keeper = next((k for k in g["keep"] if matches(k, size, want)), None)
        if keeper is None and not wipe:
            note(f"skip group: no surviving copy matches the plan ({g['keep'][:1]})")
            skipped += len(g["remove"])
            continue
        for p in g["remove"]:
            if not os.path.exists(p):
                missing += 1
                continue
            if keeper and os.path.samefile(p, keeper):
                continue                  # same inode already -- nothing to free
            if not matches(p, size, want):
                note(f"skip {p}: changed since the plan was made")
                skipped += 1
                continue
            doomed.append(p)
            freed_of[p] = size

    trashed = trash(doomed)
    # a trashed file's fingerprint is no longer needed; files still on disk
    # (skipped or failed) keep theirs
    gone = [os.path.abspath(p) for p in trashed if not os.path.exists(p)]
    if gone and os.path.exists(CACHE):
        save_cache({}, (), gone)
    freed = sum(freed_of[p] for p in trashed)
    skipped += len(doomed) - len(trashed)
    sys.stderr.write(f"\nmoved {len(trashed)} files to the Trash, "
                     f"reclaimed {human(freed)}\n")
    if missing:
        sys.stderr.write(f"{missing} already gone\n")
    if skipped:
        sys.stderr.write(f"{skipped} skipped (changed, unreadable, or unverified)\n")


def main():
    global IO_THREADS, HASHES
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?", default=".", help="directory to scan (default: .)")
    ap.add_argument("--min-size", type=float, default=1, metavar="MB",
                    help="ignore files (other than videos and images) smaller than this "
                         "many megabytes; fractions are fine (0.5 = 512 KB). Default 1; "
                         "0 includes empty files.")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 4, metavar="N",
                    help="videos and images read at once (default: every core, "
                         f"{os.cpu_count() or 4} here); lower it to keep the machine responsive")
    ap.add_argument("--io-threads", type=int, default=IO_THREADS, metavar="N",
                    help=f"files read at once while hashing and comparing (default "
                         f"{IO_THREADS}); use 1 for a spinning hard disk")
    ap.add_argument("--types", default="video,image,other", metavar="LIST",
                    help="which files to scan, comma-separated: video, image, other "
                         "(default: all three)")
    ap.add_argument("--min-video-size", type=float, default=1, metavar="MB",
                    help="ignore videos smaller than this many megabytes (default 1)")
    ap.add_argument("--min-image-size", type=float, default=100, metavar="KB",
                    help="ignore images smaller than this many kilobytes (default 100)")
    ap.add_argument("--all", action="store_true",
                    help="scan everything: dotfiles, dot-directories, and "
                         f"{', '.join(sorted(SKIP_DIRS))} (all skipped by default, "
                         "since files there are duplicated by design)")
    ap.add_argument("-l", "--list", action="store_true",
                    help="just list duplicates; don't ask which folder to keep "
                         "(automatic when stdin is not a terminal)")
    ap.add_argument("--rule-depth", type=int, default=1, metavar="N",
                    help="how broadly a remembered answer applies. Default 1 = the "
                         "top-level folder, covering every file nested anywhere beneath "
                         "it (the widest useful setting). Higher N narrows it to deeper "
                         "folders; 0 narrows it to each file's exact folder.")
    ap.add_argument("--delete", nargs="?", const="", metavar="PLAN.json",
                    help=f"delete the copies marked 'remove'. With no argument, the "
                         f"ones decided in this run (asks once to confirm); with a plan "
                         f"file, the ones already reviewed in it. Every file's hash is "
                         f"re-verified first.")
    ap.add_argument("--no-auto-junk", action="store_true",
                    help="don't auto-drop copies whose names match the built-in junk "
                         "patterns when a real name exists in the same group")
    ap.add_argument("--by-name", action="store_true",
                    help="ignore folders entirely: in every group keep the file with "
                         "the most English-looking name, wherever it lives")
    ap.add_argument("--same-folder", choices=("e", "n", "o", "ask"), default="e",
                    metavar="RULE",
                    help="how to resolve duplicates sharing a folder, where no folder "
                         "choice exists: e=keep the most English-looking name "
                         "(default), n=shortest, o=oldest, ask=one question each")
    ap.add_argument("--no-auto-kin", action="store_true",
                    help="don't auto-keep the family-named file when a pair of "
                         "same-folder copies has exactly one")
    ap.add_argument("--ask-every", action="store_true",
                    help="don't reuse answers; confirm every group individually")
    ap.add_argument("--fast", action="store_true",
                    help="trust the hash, skip the byte-for-byte confirmation")
    ap.add_argument("--clips", action="store_true",
                    help="also find videos that are a clip cut out of a longer "
                         "video. Reads only each video's keyframes (a full picture "
                         "every few seconds); later scans use the cache")
    ap.add_argument("--clip-tolerance", type=float, default=CLIP_TOLERANCE,
                    metavar="SEC",
                    help=f"--clips: how far apart in time a clip's picture and the "
                         f"long video's picture may be and still be compared "
                         f"(default {CLIP_TOLERANCE:g}). Raise it for videos with "
                         f"rare keyframes (screen recordings); lower is stricter. "
                         f"A video whose keyframes are on average more than twice "
                         f"this apart is read in full instead (slow, cached)")
    ap.add_argument("--video-distance", type=int, default=12, metavar="BITS",
                    help="how different two video frames may be and still match, in "
                         "bits out of 63 (default 12). Lower is stricter.")
    ap.add_argument("--image-distance", type=int, default=IMAGE_DISTANCE,
                    metavar="BITS",
                    help=f"how different two images may be and still match, in bits "
                         f"out of 63 (default {IMAGE_DISTANCE}, at most "
                         f"{IMAGE_DISTANCE_MAX}). Lower is stricter; burst shots of "
                         f"one scene can fall within it, so review image groups")
    ap.add_argument("--text", action="store_true",
                    help="print readable text instead of JSON, and save no "
                         "dedupe-report.json (JSON is the default)")
    args = ap.parse_args()
    # interactive by default, but only where there's a terminal to ask on
    args.interactive = not args.list and sys.stdin.isatty()
    IO_THREADS = max(1, args.io_threads)
    args.jobs = max(1, args.jobs)
    args.types = {t.strip() for t in args.types.split(",") if t.strip()}
    if not args.types or args.types - {"video", "image", "other"}:
        sys.exit("--types takes video, image and/or other, e.g. --types video,image")
    args.min_bytes = int(args.min_size * 1024 * 1024)
    args.min_video_bytes = int(args.min_video_size * 1024 * 1024)
    args.min_image_bytes = int(args.min_image_size * 1024)
    args.json = not args.text           # JSON is the default output

    def note(msg):
        print(msg, file=sys.stderr)

    # "--delete DIR" means the directory to scan, not a plan file: --delete takes
    # an optional argument, so a trailing path lands on it instead of on root.
    if args.delete and os.path.isdir(args.delete):
        saved = os.path.join(os.path.abspath(args.delete), PLAN_FILE)
        if os.path.isfile(saved):              # the folder's own saved plan
            apply_plan(saved, True, note)
            return
        if args.root == ".":
            args.root = args.delete
        args.delete = ""                       # no plan there: scan it, then delete

    if args.delete:                # --delete PLAN.json: no scan needed
        if not os.path.isfile(args.delete):
            sys.exit(f"no such plan file: {args.delete}")
        apply_plan(args.delete, False, note)   # a named plan was already reviewed
        return

    if not os.path.isdir(args.root):
        sys.exit(f"not a directory: {args.root}")

    if not (0.5 <= args.clip_tolerance <= 300):
        sys.exit("--clip-tolerance must be between 0.5 and 300 seconds")
    if not 0 <= args.video_distance <= 32:
        sys.exit("--video-distance must be between 0 and 32")
    if not 0 <= args.image_distance <= IMAGE_DISTANCE_MAX:
        sys.exit(f"--image-distance must be between 0 and {IMAGE_DISTANCE_MAX}")

    # Videos are compared by what they show, images byte for byte and then by what
    # they show, other files byte for byte. Without ffmpeg every file gets only the
    # byte-for-byte check.
    # one walk, shared by the media step and the byte-for-byte step: a second
    # walk lstat()s every file again (about 1 s per 120k files, more on a slow drive)
    listing = list(walk(args.root, args))
    vids, imgs, by_bytes = [], [], set()
    video_on = bool(shutil_which("ffmpeg") and shutil_which("ffprobe"))
    if video_on and NUMPY_MISSING:
        # checked before reading anything, so a scan never runs for minutes
        # and then fails at the matching step
        sys.exit(f"matching similar videos and images needs numpy 2 ({NUMPY_MISSING}): "
                 f"{sys.executable} -m pip install numpy")
    if video_on:
        vids, imgs, by_bytes = fingerprint_all(args.root, args, note, listing)
    else:
        note("ffmpeg not found: videos and images are only matched byte for byte "
             "(brew install ffmpeg to match re-encoded copies too)")
        if args.clips:
            sys.exit("--clips needs ffmpeg and ffprobe: brew install ffmpeg")

    def exact_candidate(size, path):
        if not video_on or size == 0:
            return True                 # empty files: identical by definition
        if os.path.splitext(path)[1].lower() not in VIDEO_EXT:
            return True
        return os.path.abspath(path) in by_bytes   # unreadable as video

    HASHES = filecache.FileCache(CACHE, "hashes")
    # stage 1 -- size
    by_size = defaultdict(list)
    total = 0
    for size, path in listing:
        if not exact_candidate(size, path):
            continue
        total += 1
        by_size[size].append(path)
    groups = [(s, ps) for s, ps in by_size.items() if len(ps) > 1]
    # zero-byte files are trivially identical -- no point reading them
    empty = [(s, ps) for s, ps in groups if s == 0]
    groups = [(s, ps) for s, ps in groups if s > 0]
    if empty:
        note(f"stage 1  {len(empty[0][1])} empty files (identical by definition)")
    note(f"stage 1  {total} files -> {sum(len(g[1]) for g in groups)} size collisions")

    try:
        if groups:
            # stage 2 -- head+tail probe
            n = sum(len(g[1]) for g in groups)
            groups = regroup(groups, counted("Quick check (head + tail)", n,
                                             lambda p, s: cached_digest(p, s, partial=True)))
            note(f"stage 2  after 128 KiB probe -> {sum(len(g[1]) for g in groups)} candidates")

        if groups:
            # stage 3 -- full hash
            n = sum(len(g[1]) for g in groups)
            groups = regroup(groups, counted("Hashing whole files", n,
                                             lambda p, s: cached_digest(p, s, partial=False)))
            note(f"stage 3  after full hash -> {sum(len(g[1]) for g in groups)} candidates")

            # stage 4 -- byte-for-byte
            if not args.fast:
                todo4 = groups
                step = counted("Comparing byte for byte", len(todo4),
                               lambda paths, size: confirm_cached(size, paths))
                groups = [g for res in pmap(lambda sp: step(sp[1], sp[0]), todo4) for g in res]
                note(f"stage 4  byte-compared -> {len(groups)} confirmed groups")
    finally:
        HASHES.prune(args.root)
        HASHES.save()       # kept even on a Cancel

    groups += empty
    groups.sort(key=lambda g: g[0] * (len(g[1]) - 1), reverse=True)
    for _, paths in groups:
        paths.sort()

    # A plan is [(size, keep[], remove[])]. Non-interactively, keep the first path.
    quit_ = False
    if not groups:
        plan = []
    elif args.interactive:
        plan, quit_ = select(groups, args.root, note, args.ask_every, args.rule_depth,
                             args.no_auto_kin, args.same_folder, args.by_name,
                             args.no_auto_junk)
    else:
        # Not a terminal (or -l): nobody to ask, so apply the automatic rules --
        # junk names lose, then the naming policy decides. Deterministic, and the
        # same answer the interactive run would reach without a folder preference.
        plan = []
        for size, paths in groups:
            keep = (None if args.no_auto_junk else auto_junk(paths)) \
                or min(paths, key=POLICIES[args.same_folder
                                           if args.same_folder != "ask" else "e"])
            plan.append((size, [keep], [p for p in paths if p != keep]))

    vplan, vfound = [], 0
    if video_on and not quit_:
        vplan, vfound, quit_ = video_select(vids, args, note)
    if video_on and not quit_:
        iplan, ifound = image_select(imgs, groups, plan, args, note)
        vplan += iplan
        vfound += ifound

    if not plan and not vplan:
        note("nothing selected" if groups or vfound else "no duplicates")
        return

    exact_doc = exact_groups(plan)
    reclaimable = (sum(size * len(remove) for size, _, remove in plan) +
                   sum(v["size"] for k, remove in vplan
                       if not k.get("hold") and safe_keep(k) for v in remove))
    plan_path = os.path.join(os.path.abspath(args.root), PLAN_FILE)
    write_plan(plan_path, args.root, exact_doc + video_doc(vplan), reclaimable, note)

    if args.json:
        text = json.dumps({
            "root": os.path.abspath(args.root),
            "files_scanned": total + len(vids),
            "groups": [{"kind": "exact", "size": s, "count": len(k) + len(r),
                        "reclaimable": s * len(r), "keep": k, "remove": r}
                       for s, k, r in plan] + video_json(vplan),
            "reclaimable_bytes": reclaimable,
        }, indent=2) + "\n"
        sys.stdout.write(text)
        save_report(args.root, text, note)
    else:
        for size, keep, remove in plan:
            n = len(keep) + len(remove)
            print(f"\n== {n} copies x {human(size)} (reclaim {human(size * len(remove))})")
            for p in keep:
                print(f"   keep    {p}")
            for p in remove:
                print(f"   remove  {p}")
        video_print(vplan)

    note(f"\n---\ngroups      : {len(plan) + len(vplan)}")
    note(f"reclaimable : {human(reclaimable)}")

    if args.delete == "":          # --delete with no plan file: apply what we just decided
        apply_plan(plan_path, True, note)      # decided just now -- confirm once
    else:
        note(f"nothing changed. To carry it out: "
             f"dedupe.py --delete {plan_path}")


if __name__ == "__main__":
    code = 0
    try:
        main()
    except KeyboardInterrupt:
        import signal
        signal.signal(signal.SIGINT, signal.SIG_IGN)    # a second Ctrl-C: still exit quietly
        code = 130
    # Exit without freeing every fingerprint one by one: for a big library that
    # teardown alone takes seconds, after a scan or a Cancel. Everything that
    # needs saving is written and closed by now.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
