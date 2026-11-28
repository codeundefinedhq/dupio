"""Per-file results remembered across scans (hashes, damage verdicts). An entry
holds only while its file's state is unchanged; see docs/performance.md, "Caches"."""
import json
import os
import sys
import threading

MISSING = object()


def state(path):
    """Size, mtime, ctime and inode. ctime moves on every write and can't be set
    back by a tool, so a file edited in place never reuses a stale result."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino]


class FileCache:
    """{abs path: {"state": [...], field: value}} in one JSON file beside the
    fingerprint cache. Saves merge into what is on disk under a lock, so scans
    running at the same time keep each other's results."""

    def __init__(self, beside, name):
        self.file = os.path.join(os.path.dirname(beside), name)
        self.lock = threading.Lock()
        self.entries = None
        self.dirty = set()

    def _read(self):
        try:
            with open(self.file, encoding="utf-8") as f:
                doc = json.load(f)
            return doc if isinstance(doc, dict) else {}
        except (OSError, ValueError):
            return {}       # none yet, or unreadable: results are worked out again

    def _entries(self):
        if self.entries is None:
            self.entries = self._read()
        return self.entries

    def get(self, path, field, st):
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

    def prune(self, root):
        """Forget files under `root` that no longer exist."""
        base = os.path.abspath(root) + os.sep
        with self.lock:
            es = self._entries()
            for p in [p for p in es if p.startswith(base) and not os.path.exists(p)]:
                del es[p]
                self.dirty.add(p)

    def save(self):
        import fcntl
        with self.lock:
            if not self.dirty:
                return
            try:
                os.makedirs(os.path.dirname(self.file), exist_ok=True)
                with open(self.file + ".lock", "w") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    disk = self._read()
                    for p in self.dirty:
                        if p in self.entries:
                            disk[p] = self.entries[p]
                        else:
                            disk.pop(p, None)
                    tmp = f"{self.file}.{os.getpid()}.tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.write(json.dumps(disk, separators=(",", ":")))
                    os.replace(tmp, self.file)
                self.entries, self.dirty = disk, set()
            except OSError as e:
                print(f"cannot write {self.file}: {e}", file=sys.stderr)
