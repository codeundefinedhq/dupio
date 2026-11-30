"""Results of a whole-library step (the clip vote, similar-video and image
matching), kept for one exact set of inputs: everything the step reads, in
order, and the code that reads it. Any change gives a new key and a full run;
see docs/performance.md, "Caches"."""
import hashlib
import marshal
import os
import time

import filecache
import fpcache
from platforms import locked
from runtime import warn

KEEP = 4    # newest keys kept per step: scanning a few folders in turn doesn't drop each other's results
HERE = os.path.dirname(os.path.abspath(__file__))


def key(code, parts, rows=()):
    """A digest of the modules in `code`, `parts` and each of `rows` (hashed one
    at a time, so a library's keyframes never sit in memory twice); None when it
    can't be worked out, and then nothing is cached."""
    try:
        h = hashlib.blake2b(digest_size=16)
        for name in code:
            with open(os.path.join(HERE, name), "rb") as f:
                h.update(f.read())
        h.update(marshal.dumps(parts))
        for x in rows:
            h.update(marshal.dumps(x))
        return h.hexdigest()
    except (OSError, ValueError, TypeError) as e:
        warn(f"not cached: {e}")
        return None


def _path(name):
    return os.path.join(os.path.dirname(fpcache.CACHE), f"{name}.marshal")


def load(name, k):
    """{row: result} saved under key k in `name`.marshal; {} when none."""
    if k is None:
        return {}
    try:
        doc = filecache.read(_path(name))[1]
    except OSError as e:
        warn(f"cannot read {_path(name)}: {e}")
        return {}
    entry = doc.get(k) if isinstance(doc, dict) else None
    done = entry.get("done") if isinstance(entry, dict) else None
    return dict(done) if isinstance(done, dict) else {}


def save(name, k, done):
    """Merge `done` into what is saved under k, keeping the KEEP newest keys."""
    if k is None or not done:
        return
    path = _path(name)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with locked(path + ".lock"):
            doc = filecache.read(path)[1]
            if not isinstance(doc, dict):
                doc = {}
            entry = doc.get(k)
            old = entry.get("done") if isinstance(entry, dict) else None
            merged = dict(old) if isinstance(old, dict) else {}
            merged.update(done)
            doc[k] = {"at": time.time(), "done": merged}
            for stale in sorted(doc, key=lambda x: doc[x].get("at", 0) if isinstance(doc[x], dict) else 0)[:-KEEP]:
                del doc[stale]
            filecache.write(path, doc)
    except (OSError, ValueError) as e:
        warn(f"cannot write {path}: {e}")


class Run:
    """One step's results as they finish: `done` starts with what was saved under
    k, add() records each new one and saves every CACHE_EVERY seconds, close()
    saves the rest (call it in a finally, so a Cancel keeps what finished)."""

    def __init__(self, name, k, valid=lambda row, value: True):
        self.name, self.k = name, k
        self.done = {r: v for r, v in load(name, k).items() if valid(r, v)}
        self.fresh, self.saved_at = {}, time.monotonic()

    def add(self, row, value):
        self.done[row] = self.fresh[row] = value
        if time.monotonic() - self.saved_at > filecache.CACHE_EVERY:
            self.close()

    def close(self):
        save(self.name, self.k, self.fresh)
        self.fresh, self.saved_at = {}, time.monotonic()
