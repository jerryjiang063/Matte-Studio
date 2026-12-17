"""Local background tasks for the shot browser."""

import logging, threading
from PySide6.QtCore import Signal, QThread
from mediaio import frames, Cancelled, cv


class Utility(QThread):
    progress = Signal(float, str)

    def __init__(self, kind, items, folder, target, level):
        super().__init__()
        self.kind, self.items, self.folder, self.target, self.level = kind, items, folder, target, level
        self.paused = threading.Event()
        self.cancelled = threading.Event()
        self.error = ""
        self.data = None
        self.profile = None

    def check(self):
        while self.paused.is_set() and not self.cancelled.wait(0.1):
            pass
        if self.cancelled.is_set():
            raise Cancelled()

    def run(self):
        try:
            i, c = self.items[0]
            self.check()
            if self.kind == "role":
                from identity import search

                found = search(self.items, self.target, self.check, self.progress.emit, self.profile)
                self.check()
                self.data = found
            elif self.kind == "plate":
                from plate import extract

                self.data = extract(
                    c, self.target, self.folder, self.check, self.progress.emit, self.level
                )
            elif self.kind == "split":
                self.progress.emit(0.2, "生成新镜头的缩略图")
                thumbs = []
                for lo, hi in [(c.start, self.target), (self.target, c.end)]:
                    self.check()
                    with frames(c, lo + int((hi - lo) * 0.4), 1, c.proxy(224)) as read:
                        thumbs.append(
                            cv.imencode(".jpg", cv.cvtColor(read(), cv.COLOR_RGB2BGR))[1].tobytes()
                        )
                self.data = thumbs
            else:
                from shots import scan

                results = []
                total = len(self.items)
                for j, (n, clip) in enumerate(self.items):
                    self.check()

                    def notify(p, label):
                        self.progress.emit((j + p) / total, f"{j + 1} / {total}    {label}")

                    results.append((n, scan(clip, self.level, self.check, notify)))
                self.check()
                self.data = results
        except Cancelled:
            pass
        except Exception as exc:
            logging.exception(self.kind)
            self.error = (str(exc) or type(exc).__name__)[:460]
        finally:
            if self.kind == "plate":
                try:
                    from engine import gpu

                    gpu.clear()
                except Exception:
                    logging.exception("release")
