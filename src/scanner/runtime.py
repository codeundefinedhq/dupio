"""Shared plumbing: progress lines, thread and process pools, running ffmpeg,
and the numpy helpers (None when numpy is missing)."""

import os
import subprocess
import sys
import threading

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



PROGRESS = bool(os.environ.get("DEDUPE_PROGRESS"))


_progress_lock = threading.Lock()


def note(msg):
    """One line of the log the user reads (stderr; the app's Log)."""
    print(msg, file=sys.stderr)


def warn(msg):
    """Something the user may need to act on: the app's Log colours it by this word."""
    note(f"Warning: {msg}")


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def crash_line(error, deleting):
    """The last line of a scan that failed unexpectedly; the app shows it as the error."""
    stopped = ("moving files to the Trash stopped; check the Trash for what was moved"
               if deleting else "the scan stopped; no files were changed")
    return f"Error: {stopped} ({type(error).__name__}: {error})"
# files read at once by the byte-for-byte stages (2 with --gentle)
IO_THREADS = min(8, os.cpu_count() or 4)


def progress(phase, n, total, path=""):
    """One '@progress' line on stderr for the desktop app; silent otherwise."""
    if PROGRESS:
        with _progress_lock:
            sys.stderr.write(f"@progress\t{phase}\t{n}\t{total}\t{path}\n")
            sys.stderr.flush()


_steps = []


def plan_steps(names):
    """The scan's main steps in order, as this run's options make them."""
    _steps[:] = names


def begin_step(name):
    """One '@step<TAB>n<TAB>of<TAB>name' line for the app as a planned step starts;
    a step the options leave out of plan_steps() prints nothing."""
    if PROGRESS and name in _steps:
        with _progress_lock:
            sys.stderr.write(f"@step\t{_steps.index(name) + 1}\t{len(_steps)}\t{name}\n")
            sys.stderr.flush()


def found_groups(groups):
    """One '@groups' line on stderr for the desktop app: report groups that are final
    before the scan ends, shown as a preview while it runs; silent otherwise."""
    if PROGRESS and groups:
        import json
        with _progress_lock:
            sys.stderr.write("@groups\t" + json.dumps(groups) + "\n")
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
    """At most 3 digits before the point: 1000 KiB shows as 1.0 MiB."""
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1000 or unit == "TiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024
INTERRUPTED = "interrupted"     # an ffmpeg was killed by a signal: don't cache


popcount = getattr(int, "bit_count", None) or (lambda x: bin(x).count("1"))


class Killed(Exception):
    pass


_WHERE: dict[str, str] = {}


def _run(cmd, timeout):
    # posix_spawn, not fork: forking the scanner copied its memory map under the GIL
    # (21 ms a start, every other thread waiting). It needs a full path and close_fds=False;
    # Python's own files are non-inheritable, so ffmpeg still gets none of them
    exe = _WHERE.get(cmd[0]) or _WHERE.setdefault(cmd[0], shutil_which(cmd[0]) or cmd[0])
    try:
        r = subprocess.run([exe] + cmd[1:], capture_output=True, stdin=subprocess.DEVNULL,
                           timeout=timeout, close_fds=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode < 0:
        raise Killed()              # Ctrl-C reached ffmpeg: the result means nothing
    return r


MAX_WORKERS = 61 if sys.platform == "win32" else 10000     # Windows waits on 61 at most
CAN_FORK = sys.platform != "win32"


def _worker_init(module=None, state=None):
    import signal
    signal.signal(signal.SIGINT, signal.SIG_IGN)    # the parent handles Ctrl-C
    threading.Thread(target=_exit_with_parent, daemon=True).start()
    if module:                                      # no fork: the globals arrive pickled
        import importlib
        vars(importlib.import_module(module)).update(state or {})


def _exit_with_parent():
    """End this worker when the scanner is gone: a worker waits for work forever, so
    a killed or crashed scanner left its 16 idle for a day (ParentProcess has no join)."""
    import multiprocessing
    from multiprocessing.connection import wait
    parent = multiprocessing.parent_process()
    if parent is not None and parent.sentinel is not None:
        wait([parent.sentinel])
        os._exit(1)


def shared_pool(jobs, module, *names):
    """`jobs` workers that see `module`'s globals `names`. Forked workers share them
    in memory; Windows has no fork, so there each worker gets a copy."""
    import gc
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    jobs = min(jobs, MAX_WORKERS)
    if CAN_FORK:
        # frozen first: each worker's first collection walked every inherited
        # object, copying each page it touched (1.2 s, 20k videos)
        gc.freeze()
        return ProcessPoolExecutor(max_workers=jobs, initializer=_worker_init,
                                   mp_context=multiprocessing.get_context("fork"))
    state = {n: getattr(sys.modules[module], n) for n in names}
    return ProcessPoolExecutor(max_workers=jobs, initializer=_worker_init,
                               initargs=(module, state),
                               mp_context=multiprocessing.get_context("spawn"))


def stop_pool(pool):
    """Stop a process pool now, on Ctrl-C or Cancel. Further Ctrl-Cs are ignored
    so the cleanup that follows (saving the cache) isn't cut off by a traceback,
    and running workers are ended rather than waited for at exit."""
    import signal
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    for p in list((getattr(pool, "_processes", None) or {}).values()):
        p.terminate()
    pool.shutdown(wait=False, cancel_futures=True)


def shutil_which(name):
    import shutil
    return shutil.which(name)
