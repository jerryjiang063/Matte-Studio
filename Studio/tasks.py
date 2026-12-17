from localenv import *
from mediaio import *
from PySide6.QtCore import QThread, Signal
import threading, time


class Importer(QThread):
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, paths):
        super().__init__()
        self.paths = paths

    def run(self):
        for p in self.paths:
            if self.isInterruptionRequested():
                break
            try:
                self.loaded.emit(probe(p))
            except Exception as e:
                self.failed.emit(Path(p).name + " · " + str(e))


class Reader(QThread):
    image = Signal(int, int, object)
    stopped = Signal(int, str)

    def __init__(self):
        super().__init__()
        self.cond = threading.Condition()
        self.version = 0
        self.cmd = None
        self.quitflag = False

    def request(self, *args):
        with self.cond:
            self.version += 1
            self.cmd = args or None
            self.cond.notify_all()
            return self.version

    def run(self):
        while True:
            with self.cond:
                self.cond.wait_for(lambda: self.quitflag or self.cmd)
                if self.quitflag:
                    return
                v = self.version
                c, start, n, result = self.cmd
                self.cmd = None
            msg = ""
            try:
                with frames(c, start, n, c.proxy(), result) as read:
                    t = None
                    for i in range(n):
                        if self.version != v:
                            break
                        z = read()
                        if t is None:
                            t = time.monotonic()
                        due = t + i / c.fps
                        if n > 1:
                            with self.cond:
                                self.cond.wait_for(
                                    lambda: self.version != v, max(0, due - time.monotonic())
                                )
                        if self.version != v:
                            break
                        if n > 1 and i < n - 1 and time.monotonic() - due > 0.18:
                            continue
                        self.image.emit(v, start + i, z)
            except EndOfClip:
                if n == 1:
                    msg = "此处没有可读帧，请向前移动几帧。"
            except Exception as e:
                msg = str(e)
                logging.exception("preview")
            if v == self.version:
                self.stopped.emit(v, msg)

    def close(self):
        self.quitflag = True
        self.request()
        self.wait()


class Batch(QThread):
    begin = Signal(int, int)
    update = Signal(int, str, float, int, object, bool)
    ended = Signal(int, str, str, int)

    def __init__(self, items, folder, kind):
        super().__init__()
        self.items = items
        self.folder = folder
        self.kind = kind
        self.cancelled = threading.Event()
        self.paused = threading.Event()

    def check(self):
        while self.paused.is_set() and not self.cancelled.wait(0.1):
            pass
        if self.cancelled.is_set():
            raise Cancelled()

    def run(self):
        for pos, (index, c) in enumerate(self.items):
            if self.cancelled.is_set():
                break
            self.begin.emit(index, pos)
            then = time.monotonic()
            last = 0.0

            def notify(stage, p, i, rgb, a, final):
                nonlocal last
                now = time.monotonic()
                if (
                    rgb is not None
                    and now - last < 0.09
                    and (self.kind != "short" or not final)
                    and p < 1
                    and i
                ):
                    return
                last = now
                image = None
                if rgb is not None:
                    size = c.proxy(960 if self.kind == "short" else 1248)
                    image = cv.cvtColor(
                        cv.resize(rgb, size, interpolation=cv.INTER_AREA), cv.COLOR_RGB2RGBA
                    )
                    image[:, :, 3] = cv.resize(a, size, interpolation=cv.INTER_AREA)
                    stage += f"   ·   {i + 1} / {c.count if self.kind == 'export' else min(32, c.count) if self.kind == 'short' else 1} 帧"
                self.update.emit(index, stage, p, i, image, final)

            try:
                notify("正在初始化 GPU", 0, 0, None, None, False)
                from engine import process, gpu

                path, n = process(c, self.folder, self.kind, self.check, notify)
                dt = max(0.01, time.monotonic() - then)
                self.ended.emit(index, path, f"{n} 帧   ·   {dt:.1f} 秒   ·   {n / dt:.1f} fps", n)
            except Cancelled:
                self.ended.emit(index, "", "已取消", 0)
                break
            except Exception as e:
                logging.exception("processing %s", c.path)
                msg = str(e) or type(e).__name__
                if "out of memory" in msg.lower():
                    msg = "显存不足，请关闭其他占用显存的应用后重试。"
                self.ended.emit(index, "", msg[:650], 0)
                try:
                    gpu.clear()
                except Exception:
                    pass
        if self.kind == "export" or self.cancelled.is_set():
            try:
                gpu.clear()
            except Exception:
                pass
