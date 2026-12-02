import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import aftertrash  # noqa: E402
import filecache  # noqa: E402
import fpcache  # noqa: E402


def P(name):
    """A test path as the scanner writes them: absolute (on Windows, D:\\r\\x)."""
    return os.path.abspath(os.path.join(os.sep, "r", name))


def similar(keep, removes, hold=False):
    return {"kind": "similar", "media": "video", "hold": hold, "overlap": False, "keep": keep,
            "keep_info": "", "keep_size": 10, "keep_damage": None, "keep_checked": True,
            "remove": [{"path": p, "size": 10} for p in removes], "reclaimable": 10 * len(removes)}


class AfterTrash(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        p = mock.patch.object(fpcache, "CACHE", os.path.join(d.name, "cache", "videos.marshal"))
        p.start()
        self.addCleanup(p.stop)
        self.report = {"root": P(""), "files_scanned": 9, "reclaimable_bytes": 0, "groups": [
            {"kind": "exact", "size": 5, "count": 3, "reclaimable": 10, "keep": [P("a")], "remove": [P("b"), P("c")]},
            {"kind": "exact", "size": 5, "count": 2, "reclaimable": 5, "keep": [P("d")], "remove": [P("e")]},
            similar(P("x"), [P("y"), P("z")]),
            similar(P("v"), [P("w")]),
        ], "ticks": {P("b"): True, P("a"): False, P("w"): False}, "folds": {"all": False, "flip": [1, 3]}}
        sig = {p: [10, 0, 0] for p in (P("x"), P("y"), P("z"), P("v"), P("w"))}
        self.plan = {"tool": "dedupe.py", "version": 2, "root": P(""), "reclaimable_bytes": 0, "groups": [
            {"kind": "exact", "size": 5, "hash": "h", "keep": [P("a")], "remove": [P("b"), P("c")]},
            {"kind": "exact", "size": 5, "hash": "h", "keep": [P("d")], "remove": [P("e")]},
            {"kind": "similar", "keep": [P("x")], "remove": [P("y"), P("z")], "sig": sig},
            {"kind": "similar", "keep": [P("v")], "remove": [P("w")], "sig": sig},
        ]}
        self.pp = os.path.join(self.dir, "dedupe-plan.json")
        self.rp = os.path.join(self.dir, "dedupe-report.json")
        for path, doc in ((self.pp, self.plan), (self.rp, self.report)):
            with open(path, "w") as f:
                json.dump(doc, f)

    def load(self, path):
        with open(path) as f:
            return json.load(f)

    def test_keeps_groups_that_still_have_duplicates(self):
        # a: the exact keeper went, b and c are still copies; e: d is left alone;
        # y: x and z stay; v (a lead) went: w was only measured against it
        with mock.patch.object(aftertrash, "note"):
            self.assertTrue(aftertrash.drop_trashed(self.pp, {P("a"), P("e"), P("y"), P("v")}))
        rep, plan = self.load(self.rp), self.load(self.pp)
        self.assertEqual(len(rep["groups"]), 2)
        self.assertEqual(len(plan["groups"]), 2)
        self.assertEqual(rep["groups"][0]["keep"], [P("b")])
        self.assertEqual(rep["groups"][0]["remove"], [P("c")])
        self.assertEqual(rep["groups"][0]["count"], 2)
        self.assertEqual([r["path"] for r in rep["groups"][1]["remove"]], [P("z")])
        self.assertEqual(plan["groups"][0]["keep"], [])
        self.assertEqual(plan["groups"][0]["remove"], [P("b"), P("c")])
        self.assertEqual(sorted(plan["groups"][1]["sig"]), [P("w"), P("x"), P("z")])
        self.assertEqual(rep["reclaimable_bytes"], 5 + 10)
        self.assertEqual(plan["reclaimable_bytes"], 10 + 10)
        self.assertEqual(rep["ticks"], {P("b"): True, P("w"): False})
        self.assertEqual(rep["folds"]["flip"], [])   # groups 1 and 3 went

    def test_mismatched_report_changes_nothing(self):
        self.report["groups"].pop()
        with open(self.rp, "w") as f:
            json.dump(self.report, f)
        with mock.patch.object(aftertrash, "warn"):
            self.assertFalse(aftertrash.drop_trashed(self.pp, {P("a")}))
        self.assertEqual(self.load(self.pp), self.plan)
        self.assertEqual(self.load(self.rp), self.report)

    def test_forgets_only_the_trashed_files_in_every_cache(self):
        a, b = os.path.join(self.dir, "a"), os.path.join(self.dir, "b")
        for p in (a, b):
            open(p, "w").close()
        for name in aftertrash.PER_FILE_CACHES:
            c = filecache.FileCache(fpcache.CACHE, name)
            for p in (a, b):
                c.put(p, "f", 1, filecache.state(p))
            c.save()
        aftertrash.forget_cached([a])
        for name in aftertrash.PER_FILE_CACHES:
            c = filecache.FileCache(fpcache.CACHE, name)
            self.assertIs(c.get(a, "f", filecache.state(a)), filecache.MISSING, name)
            self.assertEqual(c.get(b, "f", filecache.state(b)), 1, name)

    def test_forgets_what_the_copy_left_says_about_the_trashed_ones(self):
        """A clip check on the kept copy, naming a trashed video, stayed in the cache for good."""
        a, b = os.path.join(self.dir, "a"), os.path.join(self.dir, "b")
        for p in (a, b):
            open(p, "w").close()
        c = filecache.FileCache(fpcache.CACHE, "clipchecks")
        c.put(b, f"{a}|[1]|3.00|0|1", [2.0, 0], filecache.state(b))
        c.put(b, f"at|{a}|[1]|3.00|0", 3.04, filecache.state(b))
        c.put(b, f"{b}x|[1]|3.00|0|1", [1.0, 0], filecache.state(b))
        c.save()
        aftertrash.forget_cached([a])
        c = filecache.FileCache(fpcache.CACHE, "clipchecks")
        st = filecache.state(b)
        self.assertIs(c.get(b, f"{a}|[1]|3.00|0|1", st), filecache.MISSING)
        self.assertIs(c.get(b, f"at|{a}|[1]|3.00|0", st), filecache.MISSING)
        self.assertEqual(c.get(b, f"{b}x|[1]|3.00|0|1", st), [1.0, 0])


if __name__ == "__main__":
    unittest.main()
