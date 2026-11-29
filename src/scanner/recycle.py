"""Moving files to the system's Trash: Finder on macOS, `gio trash` on Linux, the
Recycle Bin on Windows. A file that can't be trashed stays where it is."""

import os
import subprocess
import sys

from runtime import warn


def trash(paths):
    """Move files to the Trash, never unlink them. Returns the paths actually trashed."""
    if not paths:
        return []
    if sys.platform == "darwin":
        return _finder(paths)
    if sys.platform == "win32":
        return _recycle_bin(paths)
    return _gio(paths)


def _cannot(path, why):
    warn(f"could not move {path} to the Trash: {why}")


def _finder(paths):
    """Finder is asked in batches (fast, and gives a working "Put Back"); if that
    is unavailable, the file is moved into ~/.Trash by hand."""
    done = []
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
        done += _mac_trash_by_hand(chunk)
    return done


def _mac_trash_by_hand(paths):
    """Last resort on macOS: rename into ~/.Trash, keeping names unique."""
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
            _cannot(p, e)
    return done


def _gio(paths):
    """The freedesktop Trash (file managers can restore from it). One call per
    file, so one that can't be trashed doesn't hide the others' result."""
    done = []
    for p in paths:
        try:
            r = subprocess.run(["gio", "trash", "--", os.path.abspath(p)],
                               capture_output=True, text=True, stdin=subprocess.DEVNULL,
                               timeout=300)
        except FileNotFoundError:
            _cannot(p, "'gio' is not installed (install glib)")
            continue
        except (OSError, subprocess.TimeoutExpired) as e:
            _cannot(p, e)
            continue
        if r.returncode == 0 and not os.path.lexists(p):
            done.append(p)
        else:
            _cannot(p, r.stderr.strip() or "gio trash failed")
    return done


def _recycle_bin(paths):
    """IFileOperation with a sink that refuses any item Windows would delete for
    good (network drive, removable disk, too big for the bin)."""
    if sys.platform != "win32":
        raise OSError("the Recycle Bin is Windows only")
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD),
                    ("d", ctypes.c_ubyte * 8)]

    ole = ctypes.oledll.ole32
    shell = ctypes.oledll.shell32

    def guid(text):
        g = GUID()
        ole.CLSIDFromString(text, ctypes.byref(g))
        return g

    def method(obj, index, *argtypes):
        """Method `index` of a COM object's vtable; a failure HRESULT raises."""
        vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        proto = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)
        return lambda *args: proto(vtable[index])(obj, *args)

    S_OK, E_ABORT, E_NOINTERFACE = 0, -2147467260, -2147467262
    RECYCLE_IF_POSSIBLE = 0x80          # TSF_DELETE_RECYCLE_IF_POSSIBLE
    LONG, PTR, DWORD = ctypes.c_long, ctypes.c_void_p, wintypes.DWORD
    refused = []

    def query(this, iid, out):
        known = (bytes(guid("{00000000-0000-0000-C000-000000000046}")),
                 bytes(guid("{04B0F1A7-9490-44BC-96E1-4296A31252E2}")))
        found = ctypes.string_at(iid, 16) in known
        out[0] = this if found else None
        return S_OK if found else E_NOINTERFACE

    def pre_delete(this, flags, item):
        if flags & RECYCLE_IF_POSSIBLE:
            return S_OK
        refused.append(True)
        return E_ABORT

    def ok(*_):
        return S_OK

    def slot(fn, *argtypes, result=LONG):
        return ctypes.WINFUNCTYPE(result, PTR, *argtypes)(fn)

    # IUnknown, then IFileOperationProgressSink's 16 methods in vtable order
    hr = ctypes.c_long
    slots = [
        slot(query, PTR, ctypes.POINTER(PTR)),
        slot(lambda _: 1, result=DWORD),
        slot(lambda _: 1, result=DWORD),
        slot(ok), slot(ok, hr),
        slot(ok, DWORD, PTR, PTR), slot(ok, DWORD, PTR, PTR, hr, PTR),
        slot(ok, DWORD, PTR, PTR, PTR), slot(ok, DWORD, PTR, PTR, PTR, hr, PTR),
        slot(ok, DWORD, PTR, PTR, PTR), slot(ok, DWORD, PTR, PTR, PTR, hr, PTR),
        slot(pre_delete, DWORD, PTR), slot(ok, DWORD, PTR, hr, PTR),
        slot(ok, DWORD, PTR, PTR), slot(ok, DWORD, PTR, PTR, PTR, DWORD, hr, PTR),
        slot(ok, DWORD, DWORD), slot(ok), slot(ok), slot(ok),
    ]
    vtable = (PTR * len(slots))(*[ctypes.cast(s, PTR) for s in slots])
    sink_object = PTR(ctypes.addressof(vtable))
    sink = ctypes.addressof(sink_object)

    flags = (0x4 | 0x10 | 0x40 | 0x400          # silent, no confirmation, allow undo, no error UI
             | 0x00080000 | 0x00100000)         # recycle on delete, stop at the first failure
    clsid = guid("{3AD05575-8857-4850-9277-11B85BDB8E09}")
    iid_operation = guid("{947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8}")
    iid_item = guid("{43826D1E-E718-42EE-BC55-A1E261C37BFE}")
    done = []
    ole.CoInitialize(None)
    try:
        for p in paths:
            operation, item = PTR(), PTR()
            del refused[:]
            try:
                ole.CoCreateInstance(ctypes.byref(clsid), None, 0x17,
                                     ctypes.byref(iid_operation), ctypes.byref(operation))
                method(operation, 5, DWORD)(flags)
                shell.SHCreateItemFromParsingName(
                    ctypes.c_wchar_p(os.path.abspath(p)), None,
                    ctypes.byref(iid_item), ctypes.byref(item))
                method(operation, 18, PTR, PTR)(item, sink)         # DeleteItem
                method(operation, 21)()                             # PerformOperations
                if not refused and not os.path.lexists(p):
                    done.append(p)
                else:
                    _cannot(p, "the Recycle Bin can't hold it" if refused else "it is still there")
            except OSError as e:
                _cannot(p, "the Recycle Bin can't hold it" if refused else e)
            finally:
                for obj in (item, operation):
                    if obj:
                        vt = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(PTR)))[0]
                        ctypes.WINFUNCTYPE(DWORD, PTR)(vt[2])(obj)  # Release
    finally:
        ole.CoUninitialize()
    return done
