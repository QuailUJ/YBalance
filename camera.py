"""ZED 相機與人體追蹤，跑在自己的執行緒；介面不直接呼叫 SDK。"""
import os
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from ybt_core import REQUIRED

_DLL_DIRECTORIES = []


def sdk_root():
    return Path(os.environ.get("ZED_SDK_ROOT_DIR", r"C:\Program Files (x86)\ZED SDK"))


def prepare_zed_sdk():
    """讓 Python API 找得到電腦上已安裝的 ZED SDK 元件。"""
    if os.name != "nt":
        return
    bin_dir = sdk_root() / "bin"
    missing = [name for name in ("sl_zed64.dll", "sl_ai64.dll") if not (bin_dir / name).is_file()]
    if missing:
        raise RuntimeError(f"找不到 ZED SDK 元件：{', '.join(missing)}。請先安裝 ZED SDK。")
    _DLL_DIRECTORIES.append(os.add_dll_directory(str(bin_dir)))


class Camera(threading.Thread):
    """每幀送出 ("frame", (時間秒, {關鍵點名稱: (x, y, z)}))；畫面另由 snapshot() 取得。"""

    def __init__(self, events):
        super().__init__(daemon=True)
        self.events = events
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.latest = None

    def snapshot(self):
        with self.lock:
            return self.latest

    def close(self):
        self.stop_event.set()
        if self.is_alive():
            self.join(5)

    def run(self):
        camera = None
        try:
            self.events.put(("camera_status", "正在開啟相機…"))
            prepare_zed_sdk()
            import pyzed.sl as sl
            index = {part.name: part.value for part in sl.BODY_38_PARTS if part.name in REQUIRED}
            bones = [(a.value, b.value) for a, b in sl.BODY_38_BONES]
            camera = sl.Camera()
            init = sl.InitParameters()
            init.coordinate_units = sl.UNIT.METER
            init.coordinate_system = sl.COORDINATE_SYSTEM.RIGHT_HANDED_Y_UP
            init.depth_mode = sl.DEPTH_MODE.NEURAL
            init.camera_resolution = sl.RESOLUTION.HD720
            init.camera_fps = 30
            status = camera.open(init)
            if status != sl.ERROR_CODE.SUCCESS:
                raise RuntimeError(f"無法開啟 ZED 相機：{status}")
            positional = sl.PositionalTrackingParameters()
            positional.set_floor_as_origin = True
            positional.set_gravity_as_origin = True
            status = camera.enable_positional_tracking(positional)
            if status != sl.ERROR_CODE.SUCCESS:
                raise RuntimeError(f"無法啟用位置追蹤：{status}")
            self.events.put(("camera_status", "正在載入人體追蹤…第一次使用要下載並最佳化模型，可能要等幾分鐘，請不要關閉。"))
            params = sl.BodyTrackingParameters()
            params.enable_tracking = True
            params.enable_body_fitting = True
            params.body_format = sl.BODY_FORMAT.BODY_38
            params.detection_model = sl.BODY_TRACKING_MODEL.HUMAN_BODY_ACCURATE
            status = camera.enable_body_tracking(params)
            if status != sl.ERROR_CODE.SUCCESS:
                raise RuntimeError(f"無法啟用人體追蹤：{status}")
            runtime = sl.RuntimeParameters()
            runtime.measure3D_reference_frame = sl.REFERENCE_FRAME.WORLD
            body_runtime = sl.BodyTrackingRuntimeParameters()
            body_runtime.detection_confidence_threshold = 40
            body_runtime.skeleton_smoothing = 0.7
            bodies, image = sl.Bodies(), sl.Mat()
            self.events.put(("camera_ready", None))
            last_success = time.monotonic()
            while not self.stop_event.is_set():
                if camera.grab(runtime) != sl.ERROR_CODE.SUCCESS:
                    if time.monotonic() - last_success > 3:
                        raise RuntimeError("相機影像中斷")
                    self.stop_event.wait(0.01)
                    continue
                last_success = time.monotonic()
                camera.retrieve_image(image, sl.VIEW.LEFT)
                t = camera.get_timestamp(sl.TIME_REFERENCE.IMAGE).get_nanoseconds() / 1e9
                bgr = cv2.cvtColor(image.get_data(), cv2.COLOR_BGRA2BGR)
                tracked = []
                if camera.retrieve_bodies(bodies, body_runtime) == sl.ERROR_CODE.SUCCESS:
                    tracked = [b for b in bodies.body_list if b.tracking_state == sl.OBJECT_TRACKING_STATE.OK]
                # 畫面裡只能有受測者一人；多於一人時當作沒有資料，避免量到別人。
                body = tracked[0] if len(tracked) == 1 else None
                points = {}
                if body is not None:
                    for name, i in index.items():
                        point = body.keypoint[i]
                        if np.isfinite(point).all() and body.keypoint_confidence[i] >= 20:
                            points[name] = tuple(map(float, point))
                with self.lock:
                    self.latest = (bgr, None if body is None else np.array(body.keypoint_2d), bones, len(tracked))
                self.events.put(("frame", (t, points)))
        except Exception as exc:
            self.events.put(("camera_error", str(exc)))
        finally:
            if camera is not None:
                camera.close()
