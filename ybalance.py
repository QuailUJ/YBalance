"""Y balance test 主程式：相機預覽、測驗流程與結果輸出。"""
import csv
import queue
import re
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk

import cv2
from PIL import Image, ImageTk

from camera import Camera
from diagnostics import FAIL, OK, report_text, run_checks
from speech import Listener, Speaker, START_PHRASE
from ybt_core import ATTEMPTS, DIRECTIONS, FEET, ORDER, REST_TEXT, Session, instruction

APP_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
RESULTS_DIR = APP_DIR / "results"
STAND_TEXT = "請面對攝影機立正站好，全身入鏡。"
CANNOT_SEE_TEXT = "攝影機看不到雙腳。請退後一點，讓全身入鏡，腳前面不要有東西擋住。"
REMIND_SECONDS = 8
PREVIEW_SIZE = (800, 450)
FONT = "Microsoft JhengHei UI"


def cm(value):
    return "—" if value is None else f"{value * 100:.1f}"


def ratio(value):
    return "—" if value is None else f"{value:.3f}"


def save_results(session, subject, started):
    RESULTS_DIR.mkdir(exist_ok=True)
    name = re.sub(r'[\\/:*?"<>|\s]+', "_", subject).strip("_") or "subject"
    path = RESULTS_DIR / f"{name}_{started:%Y%m%d_%H%M%S}.csv"
    summary = session.summary()
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["受測者", subject, "測驗時間", f"{started:%Y-%m-%d %H:%M:%S}"])
        writer.writerow(["腿長_cm", cm(summary["leg_length"])])
        writer.writerow(["右腳總和除以腿長", ratio(summary["right"])])
        writer.writerow(["左腳總和除以腿長", ratio(summary["left"])])
        writer.writerow(["左右平均", ratio(summary["average"])])
        writer.writerow([])
        writer.writerow(["腳", "方向", "第幾次", "最遠距離_cm", "開始時間_s", "結束時間_s", "腳尖缺失幀數"])
        for row in session.results:
            writer.writerow([
                FEET[row["foot"]], DIRECTIONS[row["direction"]], row["attempt"], cm(row["distance"]),
                f"{row['start_time'] - session.t0:.3f}", f"{row['end_time'] - session.t0:.3f}", row["missing"],
            ])
    return path


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Y balance test")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.events = queue.Queue()
        self.session = None
        self.started = None
        self.camera_ready = False
        self.photo = None
        self.device_text = self.voice_text = ""

        self.preview = ttk.Label(self, anchor="center")
        self.preview.grid(row=0, column=0, padx=12, pady=12)
        side = ttk.Frame(self, padding=(0, 12, 12, 12))
        side.grid(row=0, column=1, sticky="ns")

        self.device = tk.StringVar(value="正在開啟相機…")
        ttk.Label(side, textvariable=self.device, wraplength=360).pack(anchor="w")

        subject_slot = ttk.Frame(side)   # 固定位置；測驗中把裡面的輸入列收起來
        subject_slot.pack(anchor="w")
        self.subject_row = ttk.Frame(subject_slot)
        ttk.Label(self.subject_row, text="受測者代碼").pack(side="left")
        self.subject = tk.StringVar()
        ttk.Entry(self.subject_row, textvariable=self.subject, width=16).pack(side="left", padx=8)

        self.step = tk.StringVar()
        ttk.Label(side, textvariable=self.step, font=(FONT, 20, "bold")).pack(anchor="w", pady=(16, 0))
        self.message = tk.StringVar()
        ttk.Label(side, textvariable=self.message, font=(FONT, 13), wraplength=360, justify="left").pack(anchor="w", pady=(4, 0))
        self.live = tk.StringVar()
        ttk.Label(side, textvariable=self.live, font=(FONT, 13)).pack(anchor="w", pady=(4, 12))

        columns = ("direction", "1", "2", "3", "best")
        self.table = ttk.Treeview(side, columns=columns, show="headings", height=len(ORDER), selectmode="none")
        for column, text, width in zip(columns, ("方向", "第 1 次", "第 2 次", "第 3 次", "最大"), (110, 62, 62, 62, 62)):
            self.table.heading(column, text=text)
            self.table.column(column, width=width, anchor="w" if column == "direction" else "e")
        for foot, direction in ORDER:
            self.table.insert("", "end", iid=f"{foot}/{direction}")
        self.table.pack(anchor="w")
        ttk.Label(side, text="距離單位：公分").pack(anchor="w")
        self.summary = tk.StringVar()
        ttk.Label(side, textvariable=self.summary, font=(FONT, 12), justify="left").pack(anchor="w", pady=(8, 12))

        self.buttons = ttk.Frame(side)
        self.buttons.pack(anchor="w")
        self.start_button = ttk.Button(self.buttons, text=START_PHRASE, command=self.start_test)
        self.redo_button = ttk.Button(self.buttons, text="這次重做", command=self.redo)
        self.abort_button = ttk.Button(self.buttons, text="中止測驗", command=self.abort)
        self.connect_button = ttk.Button(self.buttons, text="重新連接相機", command=self.connect)
        self.check_button = ttk.Button(self.buttons, text="檢查環境", command=self.check_environment)
        self.check_window = None

        self.speaker = Speaker(self.events)
        self.speaker.start()
        self.listener = Listener(self.events)
        self.listener.start()
        self.camera_failed = False
        self.connect()
        self.after_id = self.after(30, self.poll)

    # ---------- 測驗控制 ----------
    def connect(self):
        self.camera_failed = False
        self.camera_error = ""
        self.device.set("正在開啟相機…")
        self.camera = Camera(self.events)
        self.camera.start()
        self.refresh()

    def check_environment(self):
        """開啟環境檢查視窗並在背景重新檢查。"""
        if self.check_window is None or not self.check_window.winfo_exists():
            window = self.check_window = tk.Toplevel(self)
            window.title("檢查環境")
            window.transient(self)
            window.body = ttk.Frame(window, padding=16)
            window.body.pack(fill="both", expand=True)
            actions = ttk.Frame(window, padding=(16, 0, 16, 16))
            actions.pack(anchor="w")
            ttk.Button(actions, text="重新檢查", command=self.check_environment).pack(side="left")
            window.copy_button = ttk.Button(actions, text="複製結果", command=self.copy_checks)
            window.copied = ttk.Label(actions)
        window = self.check_window
        window.copy_button.pack_forget()
        window.copied.pack_forget()
        for child in window.body.winfo_children():
            child.destroy()
        ttk.Label(window.body, text="檢查中…", font=(FONT, 12)).pack(anchor="w")
        # 開啟中（含載入模型的幾分鐘）相機也在本程式手上，不能報成被別人佔用。
        camera, in_use, error = self.camera, not self.camera_failed, self.camera_error

        def work():
            if not in_use:
                camera.join(5)  # 等失敗的那次把相機放掉再查，免得查到自己
            self.events.put(("checks", run_checks(RESULTS_DIR, in_use, error)))

        threading.Thread(target=work, daemon=True).start()

    def show_checks(self, checks):
        window = self.check_window
        if window is None or not window.winfo_exists():
            return
        window.checks = checks
        for child in window.body.winfo_children():
            child.destroy()
        colors = {OK: "#1a7f37", FAIL: "#c62828"}
        for check in checks:
            row = ttk.Frame(window.body)
            row.pack(anchor="w", fill="x", pady=(0, 10))
            ttk.Label(row, text=f"{check['state']}　{check['name']}", font=(FONT, 12, "bold"),
                      foreground=colors.get(check["state"], "#9a6700")).pack(anchor="w")
            ttk.Label(row, text=check["detail"], wraplength=520, justify="left").pack(anchor="w")
            if check["fix"]:
                ttk.Label(row, text=f"處理方法：{check['fix']}", wraplength=520, justify="left").pack(anchor="w")
        window.copy_button.pack(side="left", padx=8)

    def copy_checks(self):
        window = self.check_window
        self.clipboard_clear()
        self.clipboard_append(report_text(window.checks))
        window.copied.configure(text="已複製，可以貼到訊息裡回報。")
        window.copied.pack(side="left")

    def running(self):
        return self.session is not None and self.session.phase != "done"

    def start_test(self):
        if self.running() or not self.camera_ready:
            return
        self.started = datetime.now()
        self.session = Session(self.speaker.say)
        self.prompt(STAND_TEXT)
        self.refresh()

    def prompt(self, text):
        """取原點前的提示：畫面和語音都給，之後每隔一段時間還沒站好就再提醒。"""
        self.message.set(text)
        self.speaker.say(text)
        self.remind_at = time.monotonic() + REMIND_SECONDS

    def redo(self):
        if self.running():
            self.session.redo()
            self.refresh()

    def abort(self):
        self.session = None
        self.message.set("測驗已中止。")
        self.refresh()

    def finish(self):
        try:
            path = save_results(self.session, self.subject.get().strip(), self.started)
            self.message.set(f"測驗完成，結果已存到 {path}")
        except OSError as exc:
            self.message.set(f"測驗完成，但結果存檔失敗：{exc}")

    # ---------- 畫面 ----------
    def refresh(self):
        session = self.session
        for foot, direction in ORDER:
            values = ["—"] * ATTEMPTS
            best = None
            if session is not None:
                for row in session.results:
                    if (row["foot"], row["direction"]) == (foot, direction):
                        values[row["attempt"] - 1] = cm(row["distance"])
                best = session.best(foot, direction)
            self.table.item(f"{foot}/{direction}", values=(f"{FEET[foot]} {DIRECTIONS[direction]}", *values, cm(best)))
        if session is None or session.leg_length is None:
            self.summary.set("")
        else:
            result = session.summary()
            self.summary.set(
                f"腿長 {cm(result['leg_length'])} 公分\n"
                f"右腳總和 ÷ 腿長　{ratio(result['right'])}\n"
                f"左腳總和 ÷ 腿長　{ratio(result['left'])}\n"
                f"左右平均　{ratio(result['average'])}"
            )
        if session is None or session.phase in ("calibrating", "done"):
            self.step.set("")
        else:
            foot, direction, attempt = session.current
            done = len(session.results)
            self.step.set(f"{FEET[foot]} {DIRECTIONS[direction]}　{attempt}／{ATTEMPTS}　（{done}／{len(session.plan)}）")
            if session.phase == "instructing":
                self.message.set(instruction(*session.current))
            elif session.phase == "waiting":
                self.message.set("請開始動作。")
            elif session.phase == "moving":
                self.message.set("測量中，腳回到原位站好就會結束這一次。")
            else:
                self.message.set(REST_TEXT)
        running = self.running()
        for widget in (self.start_button, self.redo_button, self.abort_button, self.connect_button, self.check_button):
            widget.pack_forget()
        if running:
            self.subject_row.pack_forget()
            self.redo_button.pack(side="left")
            self.abort_button.pack(side="left", padx=8)
        else:
            self.subject_row.pack(pady=(8, 0))
            if self.camera_ready:
                self.start_button.pack(side="left")
            elif self.camera_failed:
                self.connect_button.pack(side="left")
            self.check_button.pack(side="left", padx=8)

    def draw_preview(self):
        snapshot = self.camera.snapshot()
        if snapshot is None:
            return
        bgr, points, bones, people = snapshot
        frame = bgr.copy()
        if points is not None:
            for a, b in bones:
                pa, pb = points[a], points[b]
                if (pa == pa).all() and (pb == pb).all():
                    cv2.line(frame, (int(pa[0]), int(pa[1])), (int(pb[0]), int(pb[1])), (60, 200, 60), 3)
        frame = cv2.cvtColor(cv2.resize(frame, PREVIEW_SIZE), cv2.COLOR_BGR2RGB)
        self.photo = ImageTk.PhotoImage(Image.fromarray(frame))
        self.preview.configure(image=self.photo)
        if self.camera_ready:
            self.device.set("畫面裡只能有受測者一人。" if people > 1 else self.device_text)

    # ---------- 事件 ----------
    def poll(self):
        self.poll_once()
        self.after_id = self.after(30, self.poll)

    def poll_once(self):
        phase = None if self.session is None else (self.session.phase, len(self.session.results))
        while True:
            try:
                event, value = self.events.get_nowait()
            except queue.Empty:
                break
            if event == "frame":
                if self.running():
                    self.session.on_frame(*value)
            elif event == "speech_done":
                if self.running():
                    self.session.on_speech_done()
            elif event == "heard":
                self.start_test()
            elif event == "camera_status":
                self.device.set(value)
            elif event == "camera_ready":
                self.camera_ready = True
                self.device_text = "相機已連線。" + (value or "")
                self.device.set(self.device_text)
                self.message.set("請個案面對攝影機立正站好。")
                self.refresh()
            elif event == "camera_error":
                self.camera_ready = False
                self.camera_failed = True
                self.camera_error = value
                self.device.set(f"相機無法使用：{value}")
                self.session = None
                self.message.set("相機還不能用，處理方法在「檢查環境」。")
                self.refresh()
                self.check_environment()
            elif event == "checks":
                self.show_checks(value)
            elif event == "listener_ready":
                self.voice_text = f"可以說「{START_PHRASE}」。"
            elif event == "listener_error":
                self.voice_text = "語音口令無法使用，請用按鈕。"
            elif event == "speaker_error":
                self.voice_text = "指導語無法播放，請看畫面文字。"
        session = self.session
        # 取原點要看得到髖、膝、踝、腳尖；一直沒過多半是太近或腳被擋住，要講出來，不然個案只會覺得程式沒反應。
        if session is not None and session.phase == "calibrating" and time.monotonic() >= self.remind_at:
            self.prompt(CANNOT_SEE_TEXT)
        if session is not None and phase != (session.phase, len(session.results)):
            if session.phase == "done":
                self.finish()
            self.refresh()
        if not self.running():
            self.live.set(self.voice_text if self.camera_ready else "")
        elif session.phase in ("waiting", "moving"):
            self.live.set(f"目前 {cm(session.tracker.distance)} 公分　最遠 {cm(session.tracker.max_distance)} 公分")
        else:
            self.live.set("")
        self.draw_preview()

    def close(self):
        self.after_cancel(self.after_id)
        self.speaker.close()
        self.listener.close()
        self.camera.close()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
