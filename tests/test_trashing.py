import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import trashing  # noqa: E402
import verify  # noqa: E402
from media import signature  # noqa: E402
from plan import READABLE_PLANS  # noqa: E402


class KeeperChangedSinceTheScan(unittest.TestCase):
    def run_plan(self, d, edit):
        keep, other = os.path.join(d, "keep.mp4"), os.path.join(d, "other.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=8",
                        "-c:v", "libx264", "-g", "25", "-movflags", "+faststart", keep], check=True)
        shutil.copy(keep, other)
        cache = os.path.join(d, "videos.marshal")
        with mock.patch.object(verify, "_cache", None), mock.patch.object(verify, "_verdict", {}):
            self.assertEqual(verify.check([{"path": keep, "codec": "h264"}], cache, 1), {})   # the scan's check
        plan = os.path.join(d, "dedupe-plan.json")
        json.dump({"tool": "dedupe.py", "version": max(READABLE_PLANS), "reclaimable_bytes": 1,
                   "groups": [{"kind": "similar", "keep": [keep], "remove": [other],
                               "sig": {keep: signature(keep), other: signature(other)}}]}, open(plan, "w"))
        edit(keep)
        trashed = []
        with mock.patch.object(trashing, "trash", lambda ps: trashed.extend(ps) or list(ps)), \
                mock.patch.object(trashing, "forget_cached", lambda gone: None), \
                mock.patch.object(trashing, "drop_trashed", lambda *a: False), \
                mock.patch.object(trashing.fpcache, "CACHE", cache), \
                mock.patch.object(verify, "_cache", None), mock.patch.object(verify, "_verdict", {}):
            trashing.apply_plan(plan)
        return trashed

    @unittest.skipIf(sys.platform == "win32", "Windows has no change time in os.stat: st_ctime is the creation time")
    def test_a_keeper_damaged_with_its_mtime_set_back_saves_the_group(self):
        """The plan's signature (size, mtime, inode) passed it, and the only sound copy was trashed."""
        def damage(p):
            st = os.stat(p)
            with open(p, "r+b") as f:
                f.seek(os.path.getsize(p) // 2)
                f.write(b"\xff" * 3000)
            os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_plan(d, damage), [])

    def test_an_unchanged_keeper_lets_the_group_go(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual([os.path.basename(p) for p in self.run_plan(d, lambda p: None)], ["other.mp4"])


if __name__ == "__main__":
    unittest.main()
