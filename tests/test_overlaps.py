import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "scanner"))
import overlaps  # noqa: E402


class Chains(unittest.TestCase):
    def test_videos_linked_through_another_are_one_group(self):
        # 0-60, 25-85, 50-110 of one recording: 0 and 2 never pair directly
        durs = [60.0, 60.0, 60.0, 30.0]
        got = overlaps.chains([(0, 1, -25.0, 1.0, False), (1, 2, -25.0, 2.0, True)], durs)
        self.assertEqual(got, [[(0, 0.0, 60.0, 0.0, False), (1, 25.0, 85.0, 1.0, False),
                                (2, 50.0, 110.0, 2.0, True)]])

    def test_longest_first_and_the_earliest_start_is_zero(self):
        # b is the longer one and starts 20 s after a
        got = overlaps.chains([(0, 1, -20.0, 1.5, True)], [40.0, 50.0])
        self.assertEqual(got, [[(1, 20.0, 70.0, 0.0, False), (0, 0.0, 40.0, 1.5, True)]])

    def test_separate_recordings_stay_separate(self):
        got = overlaps.chains([(0, 1, -10.0, 1.0, False), (2, 3, -10.0, 1.0, False)], [30.0] * 4)
        self.assertEqual([[r[0] for r in c] for c in got], [[0, 1], [2, 3]])


if __name__ == "__main__":
    unittest.main()
