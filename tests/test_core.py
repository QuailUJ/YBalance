import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ybt_core import ATTEMPTS, ORDER, REST_TEXT, ReachTracker, Session, calibrate


def standing(toe=None, foot="right"):
    """立正姿勢：腳踝中點在 (0, -3)，大腿 0.4、小腿 0.4。"""
    points = {
        "LEFT_HIP": (0.1, 0.8, -3.0), "RIGHT_HIP": (-0.1, 0.8, -3.0),
        "LEFT_KNEE": (0.1, 0.4, -3.0), "RIGHT_KNEE": (-0.1, 0.4, -3.0),
        "LEFT_ANKLE": (0.1, 0.0, -3.0), "RIGHT_ANKLE": (-0.1, 0.0, -3.0),
        "LEFT_BIG_TOE": (0.1, 0.0, -2.85), "RIGHT_BIG_TOE": (-0.1, 0.0, -2.85),
    }
    if toe is not None:
        points[f"{foot.upper()}_BIG_TOE"] = toe
    return points


class CalibrateTest(unittest.TestCase):
    def test_origin_is_ankle_midpoint_and_leg_is_thigh_plus_shank(self):
        origin, leg = calibrate([standing(), standing()])
        self.assertAlmostEqual(origin[0], 0.0)
        self.assertAlmostEqual(origin[1], -3.0)
        self.assertAlmostEqual(leg, 0.8)


class ReachTrackerTest(unittest.TestCase):
    def make(self):
        return ReachTracker((0.0, 0.0), 0.10, 0.5)

    def test_small_sway_does_not_start(self):
        tracker = self.make()
        self.assertIsNone(tracker.update(0.0, (0.0, 0.0, 0.15)))
        self.assertIsNone(tracker.update(0.1, (0.0, 0.0, 0.20)))
        self.assertIsNone(tracker.start_time)

    def test_reach_and_return(self):
        tracker = self.make()
        tracker.update(0.0, (0.0, 0.0, 0.15))
        self.assertEqual(tracker.update(1.0, (0.0, 0.0, 0.40)), "started")
        tracker.update(1.5, (0.0, 0.0, 0.90))
        tracker.update(1.6, None)
        tracker.update(2.0, (0.0, 0.0, 0.50))
        self.assertIsNone(tracker.update(2.5, (0.0, 0.0, 0.16)))
        self.assertIsNone(tracker.update(2.8, (0.0, 0.0, 0.16)))
        self.assertEqual(tracker.update(3.0, (0.0, 0.0, 0.15)), "finished")
        self.assertEqual(tracker.start_time, 1.0)
        self.assertEqual(tracker.end_time, 3.0)
        self.assertAlmostEqual(tracker.max_distance, 0.90)
        self.assertEqual(tracker.missing, 1)

    def test_leaving_again_resets_the_settle_timer(self):
        tracker = self.make()
        tracker.update(0.0, (0.0, 0.0, 0.15))
        tracker.update(1.0, (0.0, 0.0, 0.60))
        tracker.update(2.0, (0.0, 0.0, 0.15))
        tracker.update(2.3, (0.0, 0.0, 0.60))
        self.assertIsNone(tracker.update(2.6, (0.0, 0.0, 0.15)))
        self.assertIsNone(tracker.update(3.0, (0.0, 0.0, 0.15)))
        self.assertEqual(tracker.update(3.1, (0.0, 0.0, 0.15)), "finished")

    def test_distance_is_horizontal_only(self):
        tracker = self.make()
        tracker.update(0.0, (0.0, 0.0, 0.15))
        tracker.update(1.0, (0.3, 0.5, 0.40))
        self.assertAlmostEqual(tracker.max_distance, 0.5)


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.spoken = []
        self.session = Session(self.spoken.append)
        self.t = 0.0

    def frame(self, points, dt=0.1):
        self.t += dt
        self.session.on_frame(self.t, points)

    def calibrate(self):
        for _ in range(12):
            self.frame(standing())
        self.assertEqual(self.session.phase, "instructing")

    def reach(self, distance):
        """做完一次伸腳，腳尖最遠到原點前方 distance 公尺。"""
        foot = self.session.current[0]
        x = -0.1 if foot == "right" else 0.1
        self.session.on_speech_done()
        self.frame(standing())
        self.frame(standing((x, 0.0, -3.0 + distance), foot))
        for _ in range(7):
            self.frame(standing())
        self.assertEqual(self.session.phase, "rest_speaking")
        self.session.on_speech_done()
        self.frame(standing(), dt=2.5)

    def test_incomplete_body_restarts_calibration(self):
        for _ in range(6):
            self.frame(standing())
        self.frame({})
        for _ in range(6):
            self.frame(standing())
        self.assertEqual(self.session.phase, "calibrating")

    def test_full_run_and_scores(self):
        self.calibrate()
        self.assertIn("右腳往前", self.spoken[0])
        for foot, direction in ORDER:
            for attempt in range(ATTEMPTS):
                self.assertEqual(self.session.current, (foot, direction, attempt + 1))
                self.reach(0.5 + 0.1 * attempt)
        self.assertEqual(self.session.phase, "done")
        self.assertEqual(len(self.session.results), 18)
        self.assertEqual(self.spoken.count(REST_TEXT), 18)
        summary = self.session.summary()
        # 腳尖在原點側邊 0.1，所以最大距離是 hypot(0.1, 0.7)；三個方向相加再除以腿長 0.8。
        expected = 3 * (0.1 ** 2 + 0.7 ** 2) ** 0.5 / 0.8
        self.assertAlmostEqual(summary["right"], expected)
        self.assertAlmostEqual(summary["left"], expected)
        self.assertAlmostEqual(summary["average"], expected)

    def test_redo_during_rest_discards_last_attempt(self):
        self.calibrate()
        self.session.on_speech_done()
        self.frame(standing())
        self.frame(standing((-0.1, 0.0, -2.0)))
        for _ in range(7):
            self.frame(standing())
        self.assertEqual(len(self.session.results), 1)
        self.session.redo()
        self.assertEqual(self.session.results, [])
        self.assertEqual(self.session.current, ("right", "anterior", 1))
        self.assertEqual(self.session.phase, "instructing")

    def test_redo_while_moving_restarts_same_attempt(self):
        self.calibrate()
        self.session.on_speech_done()
        self.frame(standing())
        self.frame(standing((-0.1, 0.0, -2.0)))
        self.assertEqual(self.session.phase, "moving")
        self.session.redo()
        self.assertEqual(self.session.phase, "instructing")
        self.assertEqual(self.session.results, [])

    def test_summary_is_empty_until_every_direction_has_a_value(self):
        self.calibrate()
        self.reach(0.5)
        self.assertIsNone(self.session.summary()["right"])
        self.assertIsNone(self.session.summary()["average"])


if __name__ == "__main__":
    unittest.main()
