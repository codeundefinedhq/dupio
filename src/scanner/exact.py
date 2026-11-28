"""Byte-for-byte duplicates: walking the folder, size, head+tail and full hashes,
and the byte compare that confirms every group."""

import hashlib
import json
import os
import stat
import sys
from collections import defaultdict

import filecache
from media import IMAGE_EXT, VIDEO_EXT
from runtime import pmap, progress

PROBE = 1 << 16      # 64 KiB from head and from tail
BLOCK = 1 << 22      # 4 MiB read block for full hashing
SKIP_DIRS = {".git", ".svn", "node_modules", ".venv", "__pycache__", ".Trash",
             "$RECYCLE.BIN", "System Volume Information"}


FULL_HASH = {}       # path -> full digest from stage 3, reused when the plan is written
HASHES: "filecache.FileCache" = None  # pyright: ignore[reportAssignmentType]  # FileCache of head/full digests and byte-compare results, set in main()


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
            if st.st_ino and key in seen_inodes:
                continue          # already a hardlink of a file we have
            seen_inodes.add(key if st.st_ino else path)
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
