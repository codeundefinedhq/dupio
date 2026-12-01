import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest

SCANNER = os.path.join(os.path.dirname(__file__), "..", "src", "scanner")
# a parent that starts 3 workers the way the scanner does, prints their pids, and waits
PARENT = """
import multiprocessing, os, sys, time
sys.path.insert(0, sys.argv[1])
from concurrent.futures import ProcessPoolExecutor
import runtime
def init(b):
    global BARRIER
    BARRIER = b
    runtime._worker_init()
def pid(_):
    BARRIER.wait(30)            # each job waits for the other two: 3 workers, one job each
    return os.getpid()          # (a sleep let one slow-to-spawn worker run two, on CI)
if __name__ == "__main__":
    ctx = multiprocessing.get_context(sys.argv[2])
    pool = ProcessPoolExecutor(3, initializer=init, initargs=(ctx.Barrier(3),), mp_context=ctx)
    print(" ".join(map(str, sorted(set(pool.map(pid, range(3)))))), flush=True)
    time.sleep(60)
"""


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # a dead child not yet reaped by launchd/init still answers kill(0) briefly
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
    return bool(st.strip()) and not st.strip().startswith("Z")


@unittest.skipIf(sys.platform == "win32", "no SIGKILL; the app ends the whole tree there")
class WorkersEndWithTheScanner(unittest.TestCase):
    def check(self, how):
        """A killed scanner left its pool workers waiting for work forever: 16 idle for a day."""
        # a file, not -c: spawned workers import the parent's main module by its path
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(PARENT)
        self.addCleanup(os.unlink, f.name)
        p = subprocess.Popen([sys.executable, f.name, SCANNER, how], stdout=subprocess.PIPE, text=True)
        try:
            assert p.stdout is not None
            workers = [int(x) for x in p.stdout.readline().split()]
            self.assertEqual(len(workers), 3)
            os.kill(p.pid, signal.SIGKILL)
            p.wait()
            for _ in range(50):
                if not any(alive(w) for w in workers):
                    break
                time.sleep(0.1)
            left = [w for w in workers if alive(w)]
            for w in left:
                os.kill(w, signal.SIGKILL)  # this test's own workers only
            self.assertEqual(left, [])
        finally:
            if p.poll() is None:
                p.kill()

    def test_spawned_workers(self):
        self.check("spawn")

    def test_forked_workers(self):
        self.check("fork")


if __name__ == "__main__":
    unittest.main()
