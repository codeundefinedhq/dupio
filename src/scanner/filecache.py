"""Per-file results remembered across scans (hashes, damage verdicts), and the
marshal file reads and writes every cache uses. An entry holds only while its
file's state is unchanged; see docs/performance.md, "Caches"."""
import gc
import json
import marshal
import os
import threading
import time
from typing import Any

from platforms import locked
from runtime import warn

MISSING = object()
MARSHAL_VERSION = 4     # readable by every Python 3.4+, so a Python upgrade keeps the caches
CACHE_EVERY = 30        # seconds between cache saves while a step runs: a killed scan resumes from there


def read(path):
    """(stat, object) marshalled in `path`; (None, None) when there is no file,
    (stat, None) when it can't be read back."""
    try:
        with open(path, "rb") as f:
            st, data = os.fstat(f.fileno()), f.read()
    except OSError:
        return None, None
    # the collector re-scans every object built so far as millions are made:
    # off, a 200 MB load takes 1.1 s instead of 1.6 s
    was = gc.isenabled()
    gc.disable()
    try:
        return st, marshal.loads(data)
    except (ValueError, EOFError, TypeError):
        return st, None
    finally:
        if was:
            gc.enable()


def write(path, obj):
    """Replace `path` with `obj` marshalled, through a temp file and a rename so a
    kill mid-write leaves the old file whole. Returns the new file's stat."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(marshal.dumps(obj, MARSHAL_VERSION))
            f.flush()
            st = os.fstat(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)      # a full disk would leave a partial file behind
        except OSError:
            pass                # never created
        raise
    return st


def read_or_convert(path, old):
    """read(path); when there is no file but the JSON file `old` is there, converts
    it once under the lock (same content, now marshalled) and removes it."""
    st, obj = read(path)
    if st is not None or old == path or not os.path.exists(old):
        return st, obj
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with locked(path + ".lock"):
        st, obj = read(path)
        if st is not None:              # another scan converted it meanwhile
            return st, obj
        try:
            with open(old, encoding="utf-8") as f:
                obj = json.load(f)
        except OSError:
            return None, None           # can't be opened: kept, and the scan starts empty
        except ValueError:
            obj = None                  # unparsable: dropped like any lost cache
        st = write(path, obj) if obj is not None else None
        os.remove(old)
        try:
            os.remove(old + ".lock")
        except OSError:
            pass                        # none: it held no data anyway
        return st, obj


def plain(x):
    """x as JSON would store it: tuples become lists. marshal keeps tuples, and a
    tuple read back never == the list a fresh result is compared with."""
    if isinstance(x, dict):
        return {k: plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    return x


def ctime(path):
    """The file's ctime (see state()); None when it cannot be read."""
    try:
        return os.stat(path).st_ctime_ns
    except OSError:
        return None


def state(path):
    """Size, mtime, ctime and inode. ctime moves on every write and can't be set
    back by a tool, so a file edited in place never reuses a stale result (not on
    Windows, where st_ctime is the creation time: docs/architecture.md)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino]


class FileCache:
    """{abs path: {"state": [...], field: value}} in `name`.marshal beside the
    fingerprint cache. Saves merge into what is on disk under a lock, so scans
    running at the same time keep each other's results. put() saves every
CACHE_EVERY seconds: a SIGKILL (the app's 15 s Cancel fallback) lost hours of clip checks."""

    def __init__(self, beside, name):
        base = os.path.join(os.path.dirname(beside), name)
        self.file, self.old = base + ".marshal", base + ".json"
        self.lock = threading.Lock()
        self.entries: dict | None = None
        self.dirty = set()
        self.saved_at = time.monotonic()

    def _entries(self):
        if self.entries is None:
            try:
                doc = read_or_convert(self.file, self.old)[1]
            except OSError as e:
                warn(f"cannot read {self.file}: {e}")
                doc = None
            # none yet, or unreadable: results are worked out again
            self.entries = doc if isinstance(doc, dict) else {}
        return self.entries

    def get(self, path, field, st) -> Any:
        """The value saved for this file in this exact state, or MISSING."""
        with self.lock:
            e = self._entries().get(os.path.abspath(path))
            if st is None or not isinstance(e, dict) or e.get("state") != st:
                return MISSING
            return e.get(field, MISSING)

    def put(self, path, field, value, st):
        if st is None:
            return
        ap = os.path.abspath(path)
        with self.lock:
            es = self._entries()
            e = es.get(ap)
            if not isinstance(e, dict) or e.get("state") != st:
                e = es[ap] = {"state": st}      # the file changed: drop every old field
            e[field] = value
            self.dirty.add(ap)
            due = time.monotonic() - self.saved_at > CACHE_EVERY
        if due:
            self.save()

    def prune(self, root):
        """Forget files under `root` that no longer exist."""
        base = os.path.abspath(root) + os.sep
        with self.lock:
            es = self._entries()
            for p in [p for p in es if p.startswith(base) and not os.path.exists(p)]:
                del es[p]
                self.dirty.add(p)

    def forget(self, paths):
        """Drops these files, and every other file's answers about them (a clip check's
        field names its long video): a group trashed down to one copy leaves nothing."""
        gone = set(paths)
        with self.lock:
            es = self._entries()
            for p in gone:
                es.pop(p, None)
                self.dirty.add(p)
            for p, e in es.items():
                if isinstance(e, dict):
                    dead = [f for f in e if f != "state" and not gone.isdisjoint(f.split("|"))]
                    for f in dead:
                        del e[f]
                    if dead:
                        self.dirty.add(p)

    def save(self):
        with self.lock:
            if not self.dirty:
                return
            try:
                os.makedirs(os.path.dirname(self.file), exist_ok=True)
                with locked(self.file + ".lock"):
                    disk = read(self.file)[1]
                    if not isinstance(disk, dict):
                        disk = {}
                    entries = self._entries()     # loaded already: something changed
                    for p in self.dirty:
                        if p in entries:
                            disk[p] = plain(entries[p])
                        else:
                            disk.pop(p, None)
                    write(self.file, disk)
                self.entries, self.dirty = disk, set()
                self.saved_at = time.monotonic()
            except (OSError, ValueError) as e:
                warn(f"cannot write {self.file}: {e}")
