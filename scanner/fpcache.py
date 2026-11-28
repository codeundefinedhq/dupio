"""The fingerprint cache file (videos.marshal): load, save, prune."""

import os
import sys

import filecache
from media import FRAMES

CACHE = os.path.abspath(os.path.expanduser(
    os.environ.get("DEDUPE_CACHE") or "~/.cache/dedupe/videos.marshal"))
OLD_CACHE = os.path.join(os.path.dirname(CACHE), "videos.json")  # converted once
CACHE_VERSION = 3
CACHE_EVERY = 30     # seconds between cache saves while reading files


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
