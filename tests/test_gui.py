"""不接相機、不出聲，用假的相機與語音把整個介面流程跑一遍。"""
import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

import ybalance
from test_core import standing


class FakeCamera:
    def __init__(self, events):
        self.events = events

    def start(self):
        self.events.put(("camera_ready", None))

    def snapshot(self):
        return np.zeros((720, 1280, 3), np.uint8), None, [], 1

    def close(self):
        pass

    def join(self, timeout=None):
        pass


class FakeSpeaker:
    def __init__(self, events):
        self.events = events
        self.spoken = []

    def start(self):
        pass

    def say(self, text):
        self.spoken.append(text)
        self.events.put(("speech_done", None))

    def close(self):
        pass


class FakeListener(FakeSpeaker):
    pass


class GuiFlowTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.saved = (ybalance.Camera, ybalance.Speaker, ybalance.Listener, ybalance.RESULTS_DIR, ybalance.run_checks)
        self.check_args = []
        ybalance.run_checks = lambda folder, in_use, error: self.check_args.append((in_use, error)) or [
            {"name": "ZED MINI 相機", "state": ybalance.FAIL, "detail": "沒有偵測到相機。", "fix": "換插孔"},
            {"name": "ZED SDK", "state": ybalance.OK, "detail": "版本 5.4.1", "fix": ""},
        ]
        ybalance.Camera, ybalance.Speaker, ybalance.Listener = FakeCamera, FakeSpeaker, FakeListener
        ybalance.RESULTS_DIR = Path(self.folder.name)
        self.app = ybalance.App()
        self.t = 100.0

    def tearDown(self):
        self.app.close()
        ybalance.Camera, ybalance.Speaker, ybalance.Listener, ybalance.RESULTS_DIR, ybalance.run_checks = self.saved
        self.folder.cleanup()

    def pump(self):
        """讓介面處理完佇列裡的事件。"""
        self.app.update()
        while not self.app.events.empty():
            self.app.poll_once()
        self.app.update()

    def frame(self, points, dt=0.1):
        self.t += dt
        self.app.events.put(("frame", (self.t, points)))
        self.pump()

    def shown(self, widget):
        return bool(widget.winfo_manager())

    def test_voice_start_full_run_and_csv(self):
        self.pump()
        self.assertTrue(self.shown(self.app.start_button))
        self.assertFalse(self.shown(self.app.redo_button))
        self.app.subject.set("C 01")
        self.app.events.put(("heard", None))
        self.pump()
        self.assertTrue(self.app.running())
        self.assertFalse(self.shown(self.app.start_button))
        self.assertTrue(self.shown(self.app.redo_button))
        for _ in range(12):
            self.frame(standing())
        for index in range(18):
            foot = self.app.session.current[0]
            self.frame(standing())
            self.frame(standing((-0.1 if foot == "right" else 0.1, 0.0, -2.3), foot))
            if index == 0:
                self.assertIn("目前", self.app.live.get())
            for _ in range(7):
                self.frame(standing())
            self.frame(standing(), dt=2.5)
        self.assertEqual(self.app.session.phase, "done")
        self.assertTrue(self.shown(self.app.start_button))
        files = list(Path(self.folder.name).glob("C_01_*.csv"))
        self.assertEqual(len(files), 1)
        with files[0].open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[1], ["腿長_cm", "80.0"])
        self.assertEqual(len(rows), 7 + 18)
        self.assertEqual(rows[7][:4], ["右腳", "往前", "1", "70.7"])
        self.assertIn(str(files[0]), self.app.message.get())
        self.assertEqual(self.app.table.item("left/posterior_right", "values")[-1], "70.7")

    def test_start_speaks_and_reminds_when_feet_not_visible(self):
        self.pump()
        self.app.start_test()
        self.pump()
        self.assertEqual(self.app.speaker.spoken, [ybalance.STAND_TEXT])
        self.frame({})                      # 看不到腳，取不到原點
        self.assertEqual(len(self.app.speaker.spoken), 1)   # 還沒到提醒時間
        self.app.remind_at = 0
        self.frame({})
        self.assertEqual(self.app.speaker.spoken[-1], ybalance.CANNOT_SEE_TEXT)
        self.assertEqual(self.app.message.get(), ybalance.CANNOT_SEE_TEXT)
        for _ in range(12):                 # 站好之後照常進入第一個指導語
            self.frame(standing())
        self.assertIn("右腳往前", self.app.speaker.spoken[-1])
        self.assertEqual(self.app.session.phase, "waiting")

    def test_abort_returns_to_start(self):
        self.pump()
        self.app.start_test()
        self.pump()
        self.app.abort()
        self.assertIsNone(self.app.session)
        self.assertTrue(self.shown(self.app.start_button))
        self.assertEqual(list(Path(self.folder.name).iterdir()), [])

    def test_camera_error_hides_start(self):
        self.pump()
        self.app.events.put(("camera_error", "拔線"))
        self.pump()
        self.assertFalse(self.shown(self.app.start_button))
        self.assertIn("拔線", self.app.device.get())
        self.assertTrue(self.shown(self.app.connect_button))
        # 相機出錯會自動開啟環境檢查，結果由背景執行緒送回。
        import time
        deadline = time.time() + 5
        while not hasattr(self.app.check_window, "checks") and time.time() < deadline:
            self.pump()
        texts = [w.cget("text") for row in self.app.check_window.body.winfo_children() for w in row.winfo_children()]
        self.assertIn("有問題　ZED MINI 相機", texts)
        self.assertIn("處理方法：換插孔", texts)
        # 失敗後的檢查不能當成本程式使用中，而且要帶著 SDK 回的錯誤訊息。
        self.assertEqual(self.check_args[-1], (False, "拔線"))
        self.assertEqual(len(texts), 5)
        self.app.check_window.copy_button.invoke()
        self.assertIn("[有問題] ZED MINI 相機：沒有偵測到相機。", self.app.clipboard_get())
        self.app.connect_button.invoke()
        self.pump()
        self.assertTrue(self.shown(self.app.start_button))
        self.assertFalse(self.shown(self.app.connect_button))


if __name__ == "__main__":
    unittest.main()
