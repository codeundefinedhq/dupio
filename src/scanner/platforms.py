"""What differs between macOS, Linux and Windows, apart from the Trash (recycle.py):
file locks, low priority and console encoding."""

import contextlib
import os
import sys


@contextlib.contextmanager
def locked(path):
    """Hold an exclusive lock on `path` (created if missing) across processes."""
    with open(path, "w") as f:
        if sys.platform == "win32":
            import msvcrt
            while True:
                try:        # LK_LOCK gives up after 10 s: keep waiting, as flock does
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    pass
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
            yield


def lower_priority():
    """Run this process, and those it starts, below normal priority."""
    if sys.platform == "win32":
        import ctypes
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)   # BELOW_NORMAL
    else:
        os.nice(10)


def utf8_streams():
    """File names print as they are: a Windows pipe would otherwise use cp1252."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8")
