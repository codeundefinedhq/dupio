import os
import subprocess
import sys
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
