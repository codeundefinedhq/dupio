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
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:  # Windows: ffmpeg's handle lingers
            f = os.path.join(d, "a.mov")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=12",
                            "-c:v", "libx265", "-x265-params", "log-level=error", "-tag:v", "hvc1", f], check=True)
            self.assertEqual(verify.damage(verify.command({"path": f, "codec": "hevc"})), (None, True))

    def test_a_full_read_answers_a_deep_check_from_the_cache(self):
        """Files read in full in both modes (AVI, .ts, images) were stored as keyframe
        verdicts, so every deep check read them again."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:  # Windows: ffmpeg's handle lingers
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


def blot(path, at, n=3000):
    with open(path, "r+b") as f:
        f.seek(int(os.path.getsize(path) * at))
        f.write(b"\xff" * n)


class StreamEdges(unittest.TestCase):
    def ts(self, d, name):
        f = os.path.join(d, name)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=20",
                        "-c:v", "libx264", "-g", "50", "-f", "mpegts", f], check=True)
        return f

    def test_damage_in_the_first_or_last_gop_of_a_ts_is_not_proven_sound(self):
        """Errors there were ignored (as a recording joined or stopped mid-stream), so a
        damaged .ts read as sound and was kept over a sound copy, which was auto-ticked."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:  # Windows: ffmpeg's handle lingers
            for at in (0.03, 0.97):
                f = self.ts(d, f"{at}.ts")
                blot(f, at)
                why, final = verify.damage(verify.command({"path": f, "codec": "h264"}))
                self.assertTrue(why and why.startswith("not proven sound"), (at, why))
                self.assertTrue(final)

    def test_a_clean_ts_and_mid_file_damage_read_as_before(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:  # Windows: ffmpeg's handle lingers
            f = self.ts(d, "a.ts")
            self.assertEqual(verify.damage(verify.command({"path": f, "codec": "h264"})), (None, True))
            blot(f, 0.5)
            why, _ = verify.damage(verify.command({"path": f, "codec": "h264"}))
            self.assertTrue(why and not why.startswith("not proven"), why)


if __name__ == "__main__":
    unittest.main()
