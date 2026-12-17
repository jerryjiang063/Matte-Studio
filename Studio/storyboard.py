from pathlib import Path
from dataclasses import replace
import copy
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QPixmap, QIcon, QColor
from PySide6.QtWidgets import QAbstractItemView
from mediaio import MODES
from extras import Utility


def timestamp(frame, fps):
    m, s = divmod(int(frame / fps), 60)
    h, m = divmod(m, 60)
    return f"{h:02}:{m:02}:{s:02}"


def piece(c, start, end, thumb, keep=False):
    carry = keep and (start == c.start if c.anchor < 0 else start <= c.anchor < end)
    return replace(
        c,
        anchor=c.anchor if carry else -1,
        match=c.match if carry else 0,
        lo=start,
        hi=end,
        start=start,
        end=end,
        thumb=thumb,
        checked=c.checked if keep else False,
        hints=copy.deepcopy(c.hints) if carry else [],
        status="待处理",
        result="",
        message="",
        plate="",
        mark=[],
        ticket="",
    )


class Storyboard:
    def item(self, i):
        c = self.clips[i]
        it = self.list.item(i)
        with QSignalBlocker(self.list):
            it.setCheckState(Qt.Checked if c.checked else Qt.Unchecked)
            state = "待选人" if c.missing and c.status == "待处理" else c.status
            if c.match and c.status == "待处理":
                state = f"相似 {c.match}"
            name = self.list.fontMetrics().elidedText(Path(c.path).stem, Qt.ElideMiddle, 155)
            if c.thumb:
                if it.icon().isNull():
                    pix = QPixmap()
                    if pix.loadFromData(c.thumb):
                        it.setIcon(QIcon(pix))
                text = f"#{i + 1:03}    {c.count / c.fps:.2f} s\n{timestamp(c.start, c.fps)}\n{MODES[c.mode]} · {state}"
            else:
                text = f"{i + 1:02}   {name}\n{MODES[c.mode]}  ·  {state}"
            it.setText(text)
            warning = (
                "已跳过此导出记录。可恢复原路径后重新检查，或用「导出当前视频」重做。"
                if c.result and not c.available
                else ""
            )
            it.setToolTip(
                "\n".join(
                    filter(
                        None,
                        [
                            warning,
                            c.path,
                            f"F {c.start} – {c.end - 1}   ·   {c.count} 帧",
                            c.message,
                            c.result,
                            c.plate,
                        ],
                    )
                )
            )
            it.setForeground(
                QColor(
                    {"完成": "#72dfbe", "失败": "#ff9693", "处理中": "#f6cd7a"}.get(c.status, "#c1cfdf")
                )
            )

    def updateChecked(self):
        selected = [j for j in self.clips if j.checked]
        pending = sum(not j.result for j in selected)
        self.count.setText(f"已选 {len(selected)} / {len(self.clips)}")
        self.batch.setText(f"  批量导出  ({pending})  ")
        self.batch.setEnabled(bool(not self.busy() and self.c and pending))
        self.modeAll.setEnabled(
            bool(not self.busy() and self.c and any(j is not self.c and not j.result for j in selected))
        )
        self.nextMarked.setEnabled(bool(not self.busy() and selected))

    def changedCheck(self, it):
        i = self.list.row(it)
        if 0 <= i < len(self.clips):
            self.clips[i].checked = it.checkState() == Qt.Checked
            self.updateChecked()
            self.schedule()

    def checkGroup(self, choice):
        if self.busy():
            return
        with QSignalBlocker(self.list):
            for i, c in enumerate(self.clips):
                c.checked = not c.checked if choice is None else choice
                self.list.item(i).setCheckState(Qt.Checked if c.checked else Qt.Unchecked)
        self.updateChecked()
        self.schedule()

    def goNext(self):
        i = self.list.currentRow()
        for k in range(1, len(self.clips) + 1):
            j = (i + k) % len(self.clips)
            if self.clips[j].checked:
                self.list.setCurrentRow(j)
                self.list.scrollToItem(self.list.item(j))
                return

    def rebuild(self, index):
        with QSignalBlocker(self.list):
            self.list.clear()
            self.list.addItems([""] * len(self.clips))
            for j in range(len(self.clips)):
                self.item(j)
            self.list.setCurrentRow(index)
        self.select(index)
        self.list.scrollToItem(self.list.item(index), QAbstractItemView.PositionAtCenter)

    def canJoin(self):
        i = self.list.currentRow()
        c = self.c
        if not c or not 0 <= i < len(self.clips) - 1:
            return False
        after = self.clips[i + 1]
        return bool(c.hi and c.hi == after.lo and c.path == after.path)

    def joinNext(self):
        if self.busy() or not self.canJoin():
            return
        i = self.list.currentRow()
        c = self.c
        after = self.clips[i + 1]
        joined = piece(c, c.start, after.end, c.thumb, True)
        joined.lo = c.lo
        joined.hi = after.hi
        joined.checked = c.checked or after.checked
        self.clips[i : i + 2] = [joined]
        self.rebuild(i)
        self.say("已合并相邻镜头，沿用前一镜的选人和设置。已导出的文件不变。")

    def extra(self, kind, indices=None, profile=None):
        if self.busy() or self.c is None:
            return
        c = self.c
        if kind == "plate":
            if c.missing:
                self.resetView(False)
                self.say("请先在标记帧框选要移除的人物。", True)
                return
            if self.view.image is None and not self.seekDelay.isActive():
                self.say("请等当前帧载入后再导出。", True)
                return
            if not c.start <= self.pos < c.end:
                self.say("请先将播放头移到入点和出点之间。", True)
                return
        if kind == "split" and not c.start < self.pos < c.end:
            self.say("请移动到新镜头的第一帧，切点须晚于当前入点。", True)
            return
        self.stop()
        self.idle.stop()
        self.kind = kind
        items = [(j, copy.deepcopy(self.clips[j])) for j in (indices or [self.list.currentRow()])]
        self.work = Utility(
            kind,
            items,
            self.folder,
            self.list.currentRow() if kind == "role" else self.pos,
            self.margin.currentIndex() if kind == "plate" else self.level.currentIndex(),
        )
        self.work.profile = profile
        self.work.progress.connect(self.extraProgress)
        self.work.finished.connect(self.extraDone)
        self.bar.setValue(0)
        self.pause.setText("暂停")
        self.sync()
        self.say(
            {
                "role": "正在分析同片源镜头，首次索引需一些时间…",
                "plate": "正在提取背景，请稍候…",
                "scan": "正在检测镜头切换…",
                "split": "正在切开镜头…",
            }[kind]
        )
        self.work.start()

    def extraProgress(self, p, stage):
        if not self.work or self.work.cancelled.is_set() or self.work.paused.is_set():
            return
        self.bar.setValue(round(p * 1000))
        self.say(f"{stage}    ·    {p:.0%}")

    def extraDone(self):
        task = self.work
        task.deleteLater()
        self.work = None
        self.idle.start(90000)
        if task.error or task.data is None:
            self.bar.setValue(0)
            self.sync()
            self.seek(self.pos if task.kind == "role" else task.target)
            self.say(task.error or "已取消，原片段保留。", bool(task.error))
            return
        self.bar.setValue(1000)
        index = task.items[0][0]
        if task.kind == "role":
            self.reviewRole(task)
            return
        if task.kind == "plate":
            path, image, note = task.data
            self.c.plate = path
            self.display = "plate"
            self.item(index)
            self.sync()
            self.view.receive(image)
            if image.shape[2] == 4:
                self.badge.setText("背景留空图")
                self.say(note + "。点击「定位文件」查看。")
            else:
                self.say(f"已保存补全图和透明留空图。{note}。点击「定位文件」查看。")
        elif task.kind == "split":
            c = self.c
            self.clips[index : index + 1] = [
                piece(c, c.start, task.target, task.data[0], True),
                piece(c, task.target, c.end, task.data[1], True),
            ]
            self.rebuild(index + 1)
            self.say("已切开。后一镜可独立选人，前一镜保留原有提示。")
        else:
            total = 0
            for i, rows in reversed(task.data):
                c = self.clips[i]
                if len(rows) == 1 and c.hi:
                    continue
                self.clips[i : i + 1] = [piece(c, a, b, thumb) for a, b, thumb in rows]
                total += len(rows)
            self.rebuild(index)
            self.flush()
            self.say(
                (
                    f"已生成 {total} 个镜头。勾选需要导出的镜头，点击缩略图逐镜选人。"
                    if total
                    else "当前镜头没有检测到更多切换。"
                )
                + (f" 跳过 {len(self.failures)} 个无法导入的文件。" if self.failures else "")
            )
