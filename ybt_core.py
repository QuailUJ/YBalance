"""Y balance test 的流程與計算，不依賴相機和介面。

座標沿用 ZED 的 RIGHT_HANDED_Y_UP 世界座標（公尺、Y 朝上、地板為原點），
距離一律取地面上的水平距離，也就是只看 X、Z。
"""
import math

FEET = {"right": "右腳", "left": "左腳"}
DIRECTIONS = {"anterior": "往前", "posterior_right": "右後方", "posterior_left": "左後方"}
ORDER = [
    ("right", "anterior"), ("right", "posterior_right"), ("right", "posterior_left"),
    ("left", "anterior"), ("left", "posterior_left"), ("left", "posterior_right"),
]
ATTEMPTS = 3
REQUIRED = ("LEFT_HIP", "RIGHT_HIP", "LEFT_KNEE", "RIGHT_KNEE",
            "LEFT_ANKLE", "RIGHT_ANKLE", "LEFT_BIG_TOE", "RIGHT_BIG_TOE")
REST_TEXT = "請先站好稍事休息。"


def instruction(foot, direction, attempt):
    name = FEET[foot]
    if attempt > 1:
        return f"{name}{DIRECTIONS[direction]}，第{attempt}次。開始。"
    if direction == "anterior":
        return f"請伸出{name}往前到最遠處，腳尖觸地但不可以踩下去。開始。"
    return f"{name}往{DIRECTIONS[direction]}，用腳尖輕點線上最遠的地方，但不可以踩下去。開始。"


def _horizontal(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def calibrate(samples):
    """samples：立正時的多幀關鍵點。回傳（原點 (x, z)，腿長）。"""
    count = len(samples)
    ox = sum((s["LEFT_ANKLE"][0] + s["RIGHT_ANKLE"][0]) / 2 for s in samples) / count
    oz = sum((s["LEFT_ANKLE"][2] + s["RIGHT_ANKLE"][2]) / 2 for s in samples) / count
    leg = sum(
        math.dist(s[f"{side}_HIP"], s[f"{side}_KNEE"]) + math.dist(s[f"{side}_KNEE"], s[f"{side}_ANKLE"])
        for s in samples for side in ("LEFT", "RIGHT")
    ) / (2 * count)
    return (ox, oz), leg


class ReachTracker:
    """追蹤一次伸腳：離開起始位置算開始，回到起始位置附近停住算結束。"""

    def __init__(self, origin, start_threshold, settle_seconds):
        self.origin = origin
        self.start_threshold = start_threshold
        self.settle_seconds = settle_seconds
        self.home = None
        self.start_time = self.end_time = self.near_since = None
        self.distance = 0.0       # 目前腳尖到原點的距離
        self.max_distance = 0.0
        self.missing = 0          # 開始後抓不到腳尖的幀數

    def update(self, t, toe):
        if toe is None:
            if self.start_time is not None:
                self.missing += 1
            return None
        point = (toe[0], toe[2])
        self.distance = _horizontal(point, self.origin)
        if self.home is None:
            self.home = point
            return None
        away = _horizontal(point, self.home) > self.start_threshold
        if self.start_time is None:
            if not away:
                return None
            self.start_time = t
            self.max_distance = self.distance
            return "started"
        self.max_distance = max(self.max_distance, self.distance)
        if away:
            self.near_since = None
        elif self.near_since is None:
            self.near_since = t
        elif t - self.near_since >= self.settle_seconds:
            self.end_time = t
            return "finished"
        return None


class Session:
    """一位受測者的完整測驗。say(text) 播放指導語，播完後呼叫 on_speech_done()。"""

    def __init__(self, say, start_threshold=0.10, settle_seconds=0.5, calibration_seconds=1.0, rest_seconds=2.0):
        self.say = say
        self.start_threshold = start_threshold
        self.settle_seconds = settle_seconds
        self.calibration_seconds = calibration_seconds
        self.rest_seconds = rest_seconds
        self.plan = [(foot, direction, n) for foot, direction in ORDER for n in range(1, ATTEMPTS + 1)]
        self.phase = "calibrating"   # calibrating → instructing → waiting → moving → rest_speaking → resting → done
        self.samples = []
        self.calibration_start = None
        self.origin = self.leg_length = None
        self.index = 0
        self.results = []
        self.tracker = None
        self.rest_until = None
        self.last_t = 0.0
        self.t0 = None               # 測驗第一幀的時間，結果裡的時間以它為零點

    @property
    def current(self):
        return self.plan[min(self.index, len(self.plan) - 1)]

    def _instruct(self):
        self.tracker = None
        self.phase = "instructing"
        self.say(instruction(*self.plan[self.index]))

    def on_speech_done(self):
        if self.phase == "instructing":
            self.tracker = ReachTracker(self.origin, self.start_threshold, self.settle_seconds)
            self.phase = "waiting"
        elif self.phase == "rest_speaking":
            self.rest_until = self.last_t + self.rest_seconds
            self.phase = "resting"

    def on_frame(self, t, points):
        self.last_t = t
        if self.t0 is None:
            self.t0 = t
        if self.phase == "calibrating":
            if not all(name in points for name in REQUIRED):
                self.samples, self.calibration_start = [], None
                return
            if self.calibration_start is None:
                self.calibration_start = t
            self.samples.append(points)
            if t - self.calibration_start >= self.calibration_seconds:
                self.origin, self.leg_length = calibrate(self.samples)
                self._instruct()
        elif self.phase in ("waiting", "moving"):
            foot, direction, attempt = self.plan[self.index]
            event = self.tracker.update(t, points.get(f"{foot.upper()}_BIG_TOE"))
            if event == "started":
                self.phase = "moving"
            elif event == "finished":
                self.results.append({
                    "foot": foot, "direction": direction, "attempt": attempt,
                    "distance": self.tracker.max_distance,
                    "start_time": self.tracker.start_time, "end_time": self.tracker.end_time,
                    "missing": self.tracker.missing,
                })
                self.index += 1
                self.phase = "rest_speaking"
                self.say(REST_TEXT)
        elif self.phase == "resting" and t >= self.rest_until:
            if self.index >= len(self.plan):
                self.phase = "done"
            else:
                self._instruct()

    def redo(self):
        """重做：進行中就重來這一次，休息中就作廢剛完成的那一次。"""
        if self.phase in ("calibrating", "done"):
            return
        if self.phase in ("rest_speaking", "resting"):
            self.index -= 1
            self.results.pop()
        self._instruct()

    def best(self, foot, direction):
        values = [r["distance"] for r in self.results if r["foot"] == foot and r["direction"] == direction]
        return max(values) if values else None

    def summary(self):
        """各腳三個方向最大值的總和除以腿長，以及左右平均。"""
        scores = {}
        for foot in FEET:
            bests = [self.best(foot, direction) for f, direction in ORDER if f == foot]
            scores[foot] = None if None in bests else sum(bests) / self.leg_length
        both = None if None in scores.values() else (scores["right"] + scores["left"]) / 2
        return {"right": scores["right"], "left": scores["left"], "average": both, "leg_length": self.leg_length}
