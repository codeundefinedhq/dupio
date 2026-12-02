import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import verify  # noqa: E402


class Verdicts(unittest.TestCase):
    def test_sound_hevc_with_b_frames_reads_sound_by_keyframes(self):
        """The null muxer's dts complaint about the keyframe-only output was read as
        damage: a sound libx265 file lost to a worse copy."""
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "a.mov")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=12",
                            "-c:v", "libx265", "-x265-params", "log-level=error", "-tag:v", "hvc1", f], check=True)
            self.assertEqual(verify.damage(verify.command({"path": f, "codec": "hevc"})), (None, True))

    def test_a_full_read_answers_a_deep_check_from_the_cache(self):
        """Files read in full in both modes (AVI, .ts, images) were stored as keyframe
        verdicts, so every deep check read them again."""
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "a.avi")
            open(f, "wb").write(b"x" * 10)
            cache = os.path.join(d, "videos.marshal")
            reads = []
            with mock.patch.object(verify, "damage", lambda cmd: reads.append(cmd) or (None, True)), \
                    mock.patch.object(verify, "_cache", None), mock.patch.object(verify, "_verdict", {}):
                verify.check([{"path": f, "codec": "mpeg4"}], cache, 1, deep=True)
                verify._cache.save()
            with mock.patch.object(verify, "damage", lambda cmd: reads.append(cmd) or (None, True)), \
                    mock.patch.object(verify, "_cache", None), mock.patch.object(verify, "_verdict", {}):
                verify.check([{"path": f, "codec": "mpeg4"}], cache, 1, deep=True)
            self.assertEqual(len(reads), 1)


if __name__ == "__main__":
    unittest.main()
