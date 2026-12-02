import os
import subprocess
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import merge  # noqa: E402


class Segments(unittest.TestCase):
    def test_each_join_mid_way_and_lined_up_to_the_frame(self):
        # 0-60, ~25-85, ~50-110: the scan's places are off by a little
        calls = []

        def align(i, j, cut, rough):
            calls.append((i, j, cut, rough))
            return {1: 25.04, 2: 24.96}[j]
        segs, pos = merge.segments([(0.0, False), (26.0, False), (51.0, False)], [60.0, 60.0, 60.0], align)
        self.assertEqual(calls[0], (0, 1, 43.0, 26.0))
        self.assertEqual(segs[0], (0, 0.0, 43.0))
        self.assertEqual(segs[1][0], 1)
        self.assertAlmostEqual(segs[1][1], 43.0 - 25.04)
        self.assertEqual(pos, {0: 0.0, 1: 25.04, 2: 25.04 + 24.96})
        self.assertEqual(segs[-1][2], 60.0)

    def test_a_part_already_covered_is_skipped(self):
        segs, pos = merge.segments([(0.0, False), (10.0, False), (40.0, False)], [60.0, 30.0, 60.0],
                                   lambda i, j, cut, rough: rough)
        self.assertEqual([s[0] for s in segs], [0, 2])
        self.assertEqual(pos[1], 10.0)

    def test_the_sharper_part_plays_wherever_it_has_footage(self):
        # a long 640x360 part 0-100 with a sharper 1280x720 part at 30-60 inside it
        segs, pos = merge.segments([(0.0, False), (30.0, False)], [100.0, 30.0],
                                   lambda i, j, cut, rough: rough, [(True, 1), (True, 4)])
        self.assertEqual([s[0] for s in segs], [0, 1, 0])
        self.assertEqual(segs[0], (0, 0.0, 34.0))
        self.assertEqual(segs[1], (1, 4.0, 26.0))
        self.assertEqual(segs[2], (0, 56.0, 100.0))
        self.assertEqual(pos, {0: 0.0, 1: 30.0})

    def test_a_damaged_part_plays_only_where_nothing_else_has_footage(self):
        segs, _ = merge.segments([(0.0, False), (20.0, False)], [60.0, 60.0],
                                 lambda i, j, cut, rough: rough, [(False, 4), (True, 1)])
        self.assertEqual(segs, [(0, 0.0, 24.0), (1, 4.0, 60.0)])

    def test_a_sharper_stretch_too_short_to_join_is_not_used(self):
        segs, _ = merge.segments([(0.0, False), (30.0, False)], [100.0, 5.0],
                                 lambda i, j, cut, rough: rough, [(True, 1), (True, 4)])
        self.assertEqual(segs, [(0, 0.0, 100.0)])

    def test_no_match_at_a_join_fails_the_merge(self):
        with self.assertRaises(merge.MergeFailed):
            merge.segments([(0.0, False), (30.0, False)], [60.0, 60.0], lambda *a: None)


SDR_PART = {"w": 640, "h": 360, "fps": 25.0, "audio": True, "dur": 60.0,
            "colour": (None, None, None), "created": None, "full_range": False, "interlaced": False, "channels": 2,
            "bits": 8}
HLG_PART = dict(SDR_PART, colour=("arib-std-b67", "bt2020", "bt2020nc"), bits=10)
PQ_PART = dict(SDR_PART, colour=("smpte2084", "bt2020", "bt2020nc"), bits=10)
FFMPEG_8 = {"encoder=libx265": "Encoder libx265 [libx265 H.265 / HEVC]:", "filter=scale": "intent"}


class Colour(unittest.TestCase):
    SEGS = [(0, 0.0, 30.0), (1, 10.0, 40.0)]

    def chains(self, parts, ffmpeg=FFMPEG_8):
        with mock.patch.object(merge, "_ffmpeg_help", lambda topic: ffmpeg.get(topic, "")):
            cmd = merge.command(["a", "b"], parts, self.SEGS, [False, False], "out.mp4")
        return cmd, cmd[cmd.index("-filter_complex") + 1].split(";")

    def test_an_hdr_part_keeps_the_merged_video_hdr(self):
        """HDR beside SDR came out SDR: the better part lost its HDR to the lesser one."""
        for part, trc in ((HLG_PART, "arib-std-b67"), (PQ_PART, "smpte2084")):
            cmd, ch = self.chains([SDR_PART, part])
            self.assertIn(f"in_transfer=bt709:in_primaries=smpte170m:in_color_matrix=bt601:out_transfer={trc}", ch[0])
            self.assertNotIn("out_transfer", ch[2])
            self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx265")
            self.assertEqual(cmd[cmd.index("-color_trc") + 1], trc)

    def test_an_untagged_hd_part_is_taken_as_bt709_on_its_way_up(self):
        _, ch = self.chains([dict(SDR_PART, w=1280, h=720), HLG_PART])
        self.assertIn("in_primaries=bt709:in_color_matrix=bt709:", ch[0])

    def test_a_10_bit_part_keeps_the_merged_video_10_bit(self):
        """ffmpeg ignored -color_trc and -color_primaries: the result had no transfer or primaries."""
        cmd, ch = self.chains([SDR_PART, dict(SDR_PART, bits=10, colour=("bt709", "bt709", "bt709"))])
        self.assertIn("setparams=color_trc=bt709:color_primaries=bt709:colorspace=bt709:range=tv,format=yuv420p10le", ch[0])
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx265")
        self.assertEqual(cmd[cmd.index("-color_trc") + 1], "bt709")

    def test_surround_sound_is_kept(self):
        """A 5.1 part was mixed down to stereo."""
        cmd, ch = self.chains([dict(SDR_PART, channels=6), dict(SDR_PART, audio=False, channels=0)])
        self.assertIn("aformat=channel_layouts=5.1", ch[1])
        self.assertIn("anullsrc=r=48000:cl=5.1", cmd)
        self.assertEqual(cmd[cmd.index("-b:a") + 1], "384k")

    def test_without_colour_management_parts_of_one_hdr_kind_stay_hdr(self):
        cmd, ch = self.chains([HLG_PART, HLG_PART], {"encoder=libx265": FFMPEG_8["encoder=libx265"]})
        self.assertEqual(cmd[cmd.index("-color_trc") + 1], "arib-std-b67")

    def test_parts_all_of_one_hdr_kind_stay_hdr(self):
        cmd, ch = self.chains([HLG_PART, HLG_PART])
        self.assertNotIn("out_transfer", ";".join(ch))
        self.assertIn("format=yuv420p10le", ch[0])
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx265")
        self.assertEqual(cmd[cmd.index("-color_trc") + 1], "arib-std-b67")

    def test_pq_beside_hlg_meets_in_hlg(self):
        cmd, ch = self.chains([PQ_PART, HLG_PART])
        self.assertIn("out_transfer=arib-std-b67", ch[0])
        self.assertNotIn("out_transfer", ch[2])
        self.assertEqual(cmd[cmd.index("-color_trc") + 1], "arib-std-b67")

    def test_without_libx265_hdr_parts_are_converted(self):
        cmd, ch = self.chains([HLG_PART, HLG_PART], {"filter=scale": "intent"})
        self.assertIn("libx264", cmd)
        self.assertIn("out_transfer=bt709", ch[0])

    def test_an_ffmpeg_that_cannot_convert_hdr_refuses_the_merge(self):
        with self.assertRaises(merge.MergeFailed):
            self.chains([SDR_PART, HLG_PART], {})

    def test_sdr_parts_are_left_as_they_are(self):
        cmd, ch = self.chains([SDR_PART, SDR_PART], {})
        self.assertNotIn("out_transfer", ";".join(ch))

    def test_the_first_part_s_recording_date_is_kept(self):
        """ffmpeg drops creation_time: the merged video was filed under the day it was made."""
        cmd, _ = self.chains([dict(SDR_PART, created="2019-06-01T10:00:00.000000Z"), SDR_PART])
        self.assertIn("creation_time=2019-06-01T10:00:00.000000Z", cmd)
        cmd, _ = self.chains([SDR_PART, SDR_PART])
        self.assertNotIn("creation_time", " ".join(cmd))

    def test_an_iphone_s_place_and_camera_are_kept(self):
        """The .mp4 muxer dropped com.apple.quicktime.* tags unless told to keep them."""
        cmd, _ = self.chains([SDR_PART, SDR_PART])
        self.assertIn("use_metadata_tags", cmd[cmd.index("-movflags") + 1])


class DamagedParts(unittest.TestCase):
    def group(self, n, report_damage=None):
        places = [[0.0, 35.0], [12.0, 47.0], [25.0, 60.0]][:n]
        names = "abc"[:n]
        g = {"keep": "a", "keep_place": places[0], "keep_damage": None, "keep_size": 1, "keep_info": "",
             "remove": [{"path": x, "place": pl, "mirrored": False, "damage": report_damage if x == "b" else None,
                         "size": 1, "info": ""} for x, pl in zip(names[1:], places[1:])]}
        pg = {"sig": {os.path.abspath(x): ["s"] for x in names}}
        info = {x: dict(SDR_PART, dur=35.0, w=1280 if x == "b" else 640, h=720 if x == "b" else 360) for x in names}
        return g, pg, info

    def merge(self, n, deep_verdict):
        g, pg, info = self.group(n)
        encoded = []
        with mock.patch.object(merge, "facts", lambda p: info[os.path.basename(p)]), \
                mock.patch.object(merge, "signature", lambda p: ["s"]), \
                mock.patch.object(merge.verify, "check", lambda vs, *a, **k: {
                    v["path"]: deep_verdict for v in vs if os.path.basename(v["path"]) == "b"}), \
                mock.patch.object(merge, "_aligner", lambda *a: lambda i, j, cut, rough: rough), \
                mock.patch.object(merge, "_encode", lambda cmd, *a: encoded.append(cmd) or (_ for _ in ()).throw(merge.MergeFailed("stop"))):
            with self.assertRaises(merge.MergeFailed) as e:
                merge.merge_group(g, pg, "Merging")
        return str(e.exception), encoded

    def test_a_part_damaged_between_keyframes_is_not_merged_in(self):
        """The scan's keyframe read passed it, ffmpeg concealed its broken frames and the
        clean re-encode passed the merged file's own check: the damage was baked in."""
        why, encoded = self.merge(2, "concealing 3350 DC errors in P frame")
        self.assertIn("b is damaged (concealing 3350 DC errors in P frame)", why)
        self.assertEqual(encoded, [])

    def test_a_damaged_part_the_sound_ones_cover_is_left_out(self):
        why, encoded = self.merge(3, "concealing errors")
        self.assertEqual(why, "stop")
        inputs = [encoded[0][k + 1] for k, x in enumerate(encoded[0]) if x == "-i"]
        self.assertEqual([os.path.basename(x) for x in inputs], ["a", "c"])

    def test_the_preview_already_refuses_a_part_the_scan_found_damaged(self):
        g, pg, info = self.group(2, report_damage="cut short")
        with mock.patch.object(merge, "facts", lambda p: info[os.path.basename(p)]), \
                mock.patch.object(merge, "signature", lambda p: ["s"]), \
                mock.patch.object(merge.verify, "check", lambda *a, **k: {}):
            with self.assertRaises(merge.MergeFailed):
                merge.preview_group(g, pg)


class PartsMeetOnOneGround(unittest.TestCase):
    SEGS = [(0, 0.0, 30.0), (1, 10.0, 40.0)]

    def cmd(self, a, b):
        with mock.patch.object(merge, "_ffmpeg_help", lambda topic: FFMPEG_8.get(topic, "")):
            c = merge.command(["a", "b"], [a, b], self.SEGS, [False, False], "out.mp4")
        return c, c[c.index("-filter_complex") + 1].split(";")

    def test_a_dvd_part_plays_at_its_shape(self):
        """720x576 at 64:45 pixels was fitted as square pixels: the picture came out squashed."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "a.mpg")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=720x576:r=25:d=1",
                            "-vf", "setsar=64/45", "-c:v", "mpeg2video", f], check=True)
            self.assertEqual((merge.facts(f)["w"], merge.facts(f)["h"]), (1024, 576))
        _, ch = self.cmd(SDR_PART, SDR_PART)
        self.assertIn("reset_sar=1", ch[0])

    def test_an_interlaced_part_is_deinterlaced(self):
        _, ch = self.cmd(dict(SDR_PART, interlaced=True), SDR_PART)
        self.assertTrue(ch[0].startswith("[0:v:0]bwdif="))
        self.assertNotIn("bwdif", ch[2])

    def test_a_bt601_or_full_range_part_is_converted_and_the_result_tagged(self):
        """The merged video took the first part's BT.601 tag: the BT.709 part's stretch shifted colour."""
        for odd in (dict(SDR_PART, colour=("smpte170m", "smpte170m", "smpte170m")), dict(SDR_PART, full_range=True)):
            cmd, ch = self.cmd(odd, dict(SDR_PART, colour=("bt709", "bt709", "bt709")))
            self.assertIn("out_color_matrix=bt709:out_range=tv", ch[0])
            self.assertEqual(cmd[cmd.index("-colorspace") + 1], "bt709")

    def test_untagged_parts_are_left_as_they_are(self):
        cmd, ch = self.cmd(SDR_PART, SDR_PART)
        self.assertNotIn("out_color_matrix", ";".join(ch))
        self.assertNotIn("-colorspace", cmd)

    def test_a_part_read_from_its_start_is_not_seeked(self):
        """`-ss 0` in an FLV landed 1.5 s in: the merged video lost its start and repeated a stretch."""
        cmd, _ = self.cmd(SDR_PART, SDR_PART)
        self.assertEqual(cmd[cmd.index("-i") - 2:cmd.index("-i")], ["-t", "30.000"])
        self.assertEqual(cmd.count("-ss"), 1)


class Lost(unittest.TestCase):
    def test_what_the_merged_video_does_not_hold_of_a_part(self):
        hdr = {"hdr": HLG_PART["colour"], "deep": True, "layout": ("5.1", "384k")}
        sdr = {"hdr": None, "deep": False, "layout": ("stereo", "192k")}
        self.assertEqual(merge.lost(SDR_PART, sdr), [])
        self.assertEqual(merge.lost(HLG_PART, hdr), [])
        self.assertEqual(merge.lost(PQ_PART, hdr), [])
        self.assertEqual(merge.lost(dict(SDR_PART, channels=6), hdr), [])
        self.assertEqual(merge.lost(HLG_PART, sdr), ["its HDR (HLG) became SDR", "its 10-bit colour became 8-bit"])
        self.assertEqual(merge.lost(dict(SDR_PART, channels=6), sdr), ["its 6-channel sound became stereo"])


class Quality(unittest.TestCase):
    def test_the_better_part_ranks_higher(self):
        q = lambda x, t=0: merge.quality(x, False, t)  # noqa: E731
        self.assertGreater(q(dict(SDR_PART, w=1280, h=720)), q(HLG_PART))     # pixels first
        self.assertGreater(q(HLG_PART), q(SDR_PART))                          # then HDR
        self.assertGreater(q(dict(SDR_PART, bits=10)), q(SDR_PART))           # then bits
        self.assertGreater(q(dict(SDR_PART, fps=60.0)), q(dict(SDR_PART, fps=30.0)))
        self.assertEqual(q(dict(SDR_PART, fps=25.0)), q(dict(SDR_PART, fps=30.0)))
        self.assertGreater(q(SDR_PART, 1), q(SDR_PART, 0))                    # then a clearly higher bitrate
        self.assertLess(merge.quality(SDR_PART, True, 5), q(SDR_PART))        # a damaged part is last

    def test_bitrates_a_few_percent_apart_share_a_tier(self):
        """Ranking by the bitrate itself moved every join of one encode's copies off mid-way."""
        self.assertEqual(merge.tiers([1.0, 1.04, 0.97]), [0, 0, 0])
        self.assertEqual(merge.tiers([1.0, 2.0, 1.1, 4.0]), [0, 1, 0, 2])


class Preview(unittest.TestCase):
    def test_says_what_merging_makes_without_encoding(self):
        info = {"a": dict(SDR_PART, audio=True), "b": dict(HLG_PART, w=1280, h=720, fps=30.0, audio=False)}
        g = {"keep": "a", "keep_place": [0.0, 60.0], "keep_damage": None,
             "remove": [{"path": "b", "place": [40.0, 100.0], "mirrored": True, "damage": None}]}
        pg = {"sig": {os.path.abspath(p): ["s"] for p in info}}
        with mock.patch.object(merge, "facts", lambda p: info[os.path.basename(p)]), \
                mock.patch.object(merge, "signature", lambda p: ["s"]), \
                mock.patch.object(merge.verify, "check", lambda *a, **k: {}), \
                mock.patch.object(merge, "_ffmpeg_help", lambda topic: FFMPEG_8.get(topic, "")):
            m = merge.preview_group(g, pg)
        self.assertEqual((m["w"], m["h"], m["fps"], m["sound"], m["length"]), (1280, 720, 30.0, True, 100.0))
        # b is sharper: it takes over 4 s into the shared 40-60, not mid-way
        self.assertEqual(m["used"], [{"part": 0, "from": 0.0, "to": 44.0}, {"part": 1, "from": 44.0, "to": 100.0}])
        self.assertEqual([(p["start"], p["flipped"]) for p in m["parts"]], [(0.0, False), (40.0, True)])
        self.assertEqual((m["hdr"], [p["hdr"] for p in m["parts"]]), ("HLG", [None, "HLG"]))

    def test_a_changed_part_cannot_merge(self):
        g = {"keep": "a", "keep_place": [0.0, 60.0], "remove": []}
        with self.assertRaises(merge.MergeFailed):
            merge.preview_group(g, {"sig": {}})


class Target(unittest.TestCase):
    def test_a_chosen_folder_takes_the_merged_video(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(merge.target("/x/parts/a.mov", d), os.path.join(d, "a (merged).mp4"))

    def test_a_folder_that_cannot_take_it_is_refused_before_any_read(self):
        """A missing or read-only folder failed only after every part was checked and lined up."""
        g = {"keep": "a", "keep_place": [0.0, 60.0], "keep_damage": None, "remove": []}
        with mock.patch.object(merge, "_parts", side_effect=AssertionError("read")):
            # Windows reports every folder writable (it ignores a folder's read-only flag):
            # there ffmpeg's own failure to write refuses it, later
            for bad in ("/nonexistent/folder",) + (() if sys.platform == "win32" else ("/",)):
                for call in (lambda: merge.preview_group(g, {"sig": {}}, bad), lambda: merge.merge_group(g, {"sig": {}}, "M", bad)):
                    with self.assertRaises(merge.FolderRefused):
                        call()

    def test_never_overwrites_an_earlier_merge(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            first = os.path.join(d, "a.mov")
            self.assertEqual(merge.target(first), os.path.join(d, "a (merged).mp4"))
            open(os.path.join(d, "a (merged).mp4"), "w").close()
            self.assertEqual(merge.target(first), os.path.join(d, "a (merged) 2.mp4"))


class BestOffset(unittest.TestCase):
    def test_finds_the_offset_to_the_frame_and_through_a_mirror(self):
        rng = np.random.default_rng(1)
        h = rng.integers(0, 2**63, size=(200, 2), dtype=np.uint64)
        ta = np.arange(100, 150) * 0.04
        tb = np.arange(0, 200) * 0.04
        ha = h[100:150]
        self.assertEqual(merge.best_offset(ta, ha, tb, h, 0.5, False), 0.0)
        self.assertIsNone(merge.best_offset(ta, ha, tb, h, 10.0, False, tol=1.0))
        mirror = h[:, ::-1].copy()
        self.assertEqual(merge.best_offset(ta, ha, tb, mirror, 0.0, True), 0.0)



class FactsCache(unittest.TestCase):
    def test_a_preview_and_its_merge_probe_each_part_once(self):
        """facts() ran ffprobe again for every part on every preview and merge."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "a.mp4")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=1", video], check=True)
            calls = []
            real = merge._probe
            with mock.patch.object(merge.fpcache, "CACHE", os.path.join(d, "videos.marshal")), \
                    mock.patch.object(merge, "_facts_cache", None), \
                    mock.patch.object(merge, "_probe", lambda p: calls.append(p) or real(p)):
                first = merge.facts(video)
                again = merge.facts(video)
            self.assertEqual(len(calls), 1)
            self.assertEqual(first, again)
            self.assertIsInstance(again["colour"], tuple)


class JoinFrameCache(unittest.TestCase):
    def test_a_join_read_once_is_not_read_again(self):
        """A merge tried again (cancelled, a failed encode) decoded every join's frames again."""
        import tempfile
        import filecache
        with tempfile.TemporaryDirectory() as root:
            video = os.path.join(root, "a.mp4")
            with open(video, "wb") as f:
                f.write(b"x")
            reads = []

            def hashed(path, span):
                reads.append(span)
                return np.array([1.0, 1.04]), np.array([[5, 6], [7, 2**63 + 1]], np.uint64)
            with mock.patch.object(merge, "_hashed", hashed):
                cache = filecache.FileCache(os.path.join(root, "videos.marshal"), "framehashes")
                merge._cached_hashed(cache, video, (1.0, 6.0))
                cache.save()
                again = filecache.FileCache(os.path.join(root, "videos.marshal"), "framehashes")
                t, h = merge._cached_hashed(again, video, (1.0, 6.0))
            self.assertEqual(reads, [(1.0, 6.0)])
            self.assertEqual(t.tolist(), [1.0, 1.04])
            self.assertEqual(h.tolist(), [[5, 6], [7, 2**63 + 1]])

    def test_nothing_read_is_read_again(self):
        """A failed ffmpeg run cached as "no frames" would fail that join for good."""
        import tempfile
        import filecache
        with tempfile.TemporaryDirectory() as root:
            video = os.path.join(root, "a.mp4")
            with open(video, "wb") as f:
                f.write(b"x")
            reads = []

            def hashed(path, span):
                reads.append(span)
                return np.array([]), np.zeros((0, 2), np.uint64)
            with mock.patch.object(merge, "_hashed", hashed):
                cache = filecache.FileCache(os.path.join(root, "videos.marshal"), "framehashes")
                merge._cached_hashed(cache, video, (1.0, 6.0))
                merge._cached_hashed(cache, video, (1.0, 6.0))
            self.assertEqual(len(reads), 2)


if __name__ == "__main__":
    unittest.main()
