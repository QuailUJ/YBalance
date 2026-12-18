"""Windows 內建的離線語音：播放指導語，以及聽「測驗開始」口令。"""
import base64
import subprocess
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
START_PHRASE = "測驗開始"


def _encode(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _powershell(script, *args, stdin):
    return subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / script), *args],
        stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


class _Worker(threading.Thread):
    script, args, stdin, name = "", (), subprocess.DEVNULL, ""

    def __init__(self, events):
        super().__init__(daemon=True)
        self.events = events
        self.process = None
        self.closing = False

    def run(self):
        try:
            self.process = _powershell(self.script, *self.args, stdin=self.stdin)
            for line in self.process.stdout:
                self.handle(line.strip())
            error = self.process.stderr.read().strip()
            if self.process.wait() and not self.closing:
                raise RuntimeError(error.splitlines()[-1] if error else "語音程序已中止")
        except Exception as exc:
            if not self.closing:
                self.failed()
                self.events.put((f"{self.name}_error", str(exc)))

    def failed(self):
        pass

    def close(self):
        self.closing = True
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()


class Listener(_Worker):
    """聽到口令時送出 ("heard", None)。"""
    script, args, name = "listen.ps1", (_encode(START_PHRASE),), "listener"

    def handle(self, line):
        if line == "__READY__":
            self.events.put(("listener_ready", None))
        elif line == "__HEARD__":
            self.events.put(("heard", None))


class Speaker(_Worker):
    """say() 排入一句話；排入的話全部播完才送出 ("speech_done", None)。"""
    script, stdin, name = "speak.ps1", subprocess.PIPE, "speaker"

    def __init__(self, events):
        super().__init__(events)
        self.lock = threading.Lock()
        self.pending = 0
        self.broken = False

    def say(self, text):
        with self.lock:
            self.pending += 1
            broken = self.broken
        if not broken:
            try:
                self.process.stdin.write(_encode(text) + "\n")
                self.process.stdin.flush()
                return
            except (AttributeError, OSError, ValueError):
                pass
        # 沒有語音可用時，留一段閱讀畫面文字的時間再繼續。
        threading.Timer(0.25 * len(text), self._done).start()

    def _done(self):
        with self.lock:
            self.pending = max(0, self.pending - 1)
            finished = self.pending == 0
        if finished:
            self.events.put(("speech_done", None))

    def handle(self, line):
        if line == "__DONE__":
            self._done()

    def failed(self):
        with self.lock:
            self.broken = True
            waiting, self.pending = self.pending, 0
        if waiting:
            self.events.put(("speech_done", None))
