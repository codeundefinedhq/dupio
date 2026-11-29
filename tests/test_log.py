import io
import os
import sys
import unittest
from contextlib import redirect_stderr

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import runtime  # noqa: E402


class LogLines(unittest.TestCase):
    def test_warning_prefix(self):
        """The app colours a line by this prefix."""
        out = io.StringIO()
        with redirect_stderr(out):
            runtime.warn("skipped a.mp4: Permission denied")
        self.assertEqual(out.getvalue(), "Warning: skipped a.mp4: Permission denied\n")

    def test_crash_line(self):
        """A crash showed only "KeyError: 'pts_time'" as the app's error."""
        self.assertEqual(runtime.crash_line(KeyError("pts_time"), False),
                         "Error: the scan stopped; no files were changed (KeyError: 'pts_time')")
        self.assertIn("check the Trash", runtime.crash_line(OSError("x"), True))


if __name__ == "__main__":
    unittest.main()
