import io
import json
import os
import sys
import unittest
from unittest import mock

SCANNER = os.path.join(os.path.dirname(__file__), "..", "src", "scanner")
sys.path.insert(0, SCANNER)
import present  # noqa: E402
import runtime  # noqa: E402


class FoundGroups(unittest.TestCase):
    def test_one_line_for_the_app_and_nothing_in_a_terminal(self):
        """Groups were only shown once the whole scan ended; the app now gets each batch as it is final."""
        groups = present.exact_json([(5, ["/a"], ["/b", "/c"])])
        for on, want in ((True, ["@groups\t" + json.dumps(groups)]), (False, [])):
            err = io.StringIO()
            with mock.patch.object(runtime, "PROGRESS", on), mock.patch.object(sys, "stderr", err):
                runtime.found_groups(groups)
                runtime.found_groups([])            # nothing found: no line at all
            self.assertEqual(err.getvalue().splitlines(), want)

    def test_steps_count_only_the_planned_ones(self):
        """The progress bar gave no sense of how far a scan was: each main step now says which of how many it is."""
        err = io.StringIO()
        with mock.patch.object(runtime, "PROGRESS", True), mock.patch.object(sys, "stderr", err):
            runtime.plan_steps(["Listing files", "Comparing byte for byte", "Saving the plan"])
            runtime.begin_step("Listing files")
            runtime.begin_step("Voting for clips")    # left out by the options: not counted, no line
            runtime.begin_step("Saving the plan")
        self.assertEqual(err.getvalue().splitlines(),
                         ["@step\t1\t3\tListing files", "@step\t3\t3\tSaving the plan"])

    def test_every_step_runs_in_its_planned_place(self):
        """Steps begun out of the planned order would make the count go back; an empty
        folder with every option on still passes each one (nothing to save ends the scan)."""
        import shutil
        import subprocess
        import tempfile
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            self.skipTest("needs ffmpeg")
        with tempfile.TemporaryDirectory() as root:
            env = dict(os.environ, DEDUPE_PROGRESS="1", DEDUPE_CACHE=os.path.join(root, "cache", "videos.marshal"))
            os.mkdir(os.path.join(root, "files"))
            r = subprocess.run([sys.executable, os.path.join(SCANNER, "dedupe.py"), os.path.join(root, "files"),
                                "--clips", "--cropped-clips"], env=env, capture_output=True, text=True, timeout=120)
        steps = [line.split("\t") for line in r.stderr.splitlines() if line.startswith("@step\t")]
        self.assertEqual([int(x[1]) for x in steps], list(range(1, int(steps[0][2]))))
        self.assertEqual(steps[-1][3], "Checking kept images for damage")

    def test_exact_json_is_the_report_format(self):
        self.assertEqual(present.exact_json([(5, ["/a"], ["/b", "/c"])]),
                         [{"kind": "exact", "size": 5, "count": 3, "reclaimable": 10, "keep": ["/a"], "remove": ["/b", "/c"]}])


if __name__ == "__main__":
    unittest.main()
