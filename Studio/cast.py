"""Review proposals before editing the queue. No inference runs in the dialog."""

from pathlib import Path
import copy
from PySide6.QtCore import Qt, QSize, QRectF, QPointF, QSignalBlocker
from PySide6.QtGui import QPixmap, QColor, QPainter, QPen, QIcon
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QListWidget,
    QListWidgetItem,
    QAbstractItemView,
    QSlider,
    QCheckBox,
    QSizePolicy,
    QFrame,
)
from storyboard import timestamp


def text(s, style="meta"):
    w = QLabel(s)
    w.setObjectName(style)
    w.setTextFormat(Qt.PlainText)
    return w


def line(layout, *widgets):
    h = QHBoxLayout()
    for w in widgets:
        if w is None:
            h.addStretch()
        elif isinstance(w, tuple):
            h.addWidget(*w)
        else:
            h.addWidget(w)
    layout.addLayout(h)


def marked(row):
    pix = QPixmap()
    pix.loadFromData(row["jpeg"])
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    w, h = pix.width(), pix.height()
    x, y, u, v = row["outline"]
    rect = QRectF(x * w, y * h, (u - x) * w, (v - y) * h).adjusted(1, 1, -1, -1)
    p.setPen(QPen(QColor(0, 0, 0, 150), 5))
    p.drawRect(rect)
    p.setPen(QPen(QColor("#54ffce"), 3, Qt.DashLine if row["onlyhead"] else Qt.SolidLine))
    p.drawRect(rect)
    for hint in row["hints"]:
        if hint[0] == 2:
            continue
        lab, a, b = hint
        pt = QPointF(a * w, b * h)
        p.setPen(QPen(QColor("#1a2129"), 1.5))
        p.setBrush(QColor("#56ffcb") if lab else QColor("#ff716d"))
        p.drawEllipse(pt, 6, 6)
        p.drawLine(pt + QPointF(-3, 0), pt + QPointF(3, 0))
        if lab:
            p.drawLine(pt + QPointF(0, -3), pt + QPointF(0, 3))
    p.end()
    return pix


class Review(QDialog):
    def __init__(self, owner, rows, items, profile=None):
        super().__init__(owner)
        self.setWindowTitle("跨镜头找人   /   确认角色")
        self.setWindowModality(Qt.WindowModal)
        self.resize(max(930, min(1250, owner.width() - 55)), max(580, min(805, owner.height() - 55)))
        self.rows = rows
        self.items = dict(items)
        self.source = None if profile else rows[0]["index"]
        self.profile = profile
        self.valid = []
        self.edited = set()
        self.finishedRows = {i for i, c in items if c.result}
        self.existing = {
            i for i, c in items if i != self.source and c.hints and not c.match and not c.result
        }
        self.outside = sum(
            bool(c.checked and not c.result) for j, c in enumerate(owner.clips) if j not in self.items
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(19, 16, 19, 14)
        root.setSpacing(12)
        self.count = text("", "mint")
        line(
            root,
            text("确认角色", "brand"),
            text("   " + str(len(items)) + " 个镜头   /   " + str(len(rows)) + " 个镜头检出人物"),
            None,
            self.count,
        )
        self.cut = QSlider(Qt.Horizontal)
        self.cut.setRange(40, 98)
        self.cut.setValue(72)
        self.cut.setFixedWidth(155)
        self.limit = text("72", "mint")
        self.filter = QComboBox()
        self.filter.addItems(["匹配与待确认", "只看已勾选", "只看待确认", "全部检出镜头"])
        self.reset = QPushButton("按分数重选")
        line(
            root,
            text("勾选阈值"),
            self.cut,
            self.limit,
            self.reset,
            None,
            text("相似分用于筛选和排序，不是概率"),
            self.filter,
        )
        body = QHBoxLayout()
        body.setSpacing(16)
        root.addLayout(body, 1)
        self.list = QListWidget()
        self.list.setObjectName("matches")
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setMovement(QListWidget.Static)
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setUniformItemSizes(True)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setIconSize(QSize(166, 94))
        self.list.setGridSize(QSize(215, 145))
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        body.addWidget(self.list, 6)
        preview = QFrame()
        preview.setObjectName("panel")
        body.addWidget(preview, 4)
        col = QVBoxLayout(preview)
        col.setSpacing(9)
        self.ref = QLabel()
        self.ref.setAlignment(Qt.AlignCenter)
        self.refInfo = text("", "mint")
        self.refInfo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        if profile:
            self.ref.setFixedSize(111, 106)
            self.setWindowTitle(f"确认角色  /  {profile['series']}  ·  {profile['name']}")
        else:
            self.ref.setPixmap(
                marked(rows[0]).scaled(170, 106, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )
            self.refInfo.setText("参考角色\n镜头 " + str(self.source + 1).zfill(3))
        self.toLibrary = QPushButton("存入角色库")
        self.toLibrary.setObjectName("minor")
        self.toLibrary.clicked.connect(
            lambda: (
                owner.showLibrary(self.rows[self.list.currentRow()])
                if self.list.currentRow() >= 0
                else None
            )
        )
        line(col, self.ref, (self.refInfo, 1), self.toLibrary)
        self.title = text("", "title")
        col.addWidget(self.title)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.image.setMinimumHeight(130)
        col.addWidget(self.image, 1)
        self.note = text("")
        self.note.setWordWrap(True)
        self.note.setMinimumHeight(48)
        col.addWidget(self.note)
        self.include = QCheckBox("勾选这个镜头")
        self.prev = QPushButton("上一个")
        self.next = QPushButton("下一个")
        line(col, self.include, None, self.prev, self.next)
        self.keep = QCheckBox("保留同片源原有勾选")
        self.override = QCheckBox("允许替换手动标记")
        self.override.setVisible(bool(self.existing))
        self.mode = QComboBox()
        self.mode.addItems(["SAM2Anime · 选人", "VideoMaMa · 选人精修"])
        self.mode.setCurrentIndex(int((owner.c if profile else self.items[self.source]).mode == 2))
        if not owner.refineReady:
            self.mode.setCurrentIndex(0)
            self.mode.model().item(1).setEnabled(False)
        line(root, self.keep, self.override, None, text("匹配镜头使用"), self.mode)
        self.footer = text("", "note")
        self.footer.setWordWrap(True)
        self.apply = QPushButton("确认并应用")
        self.apply.setObjectName("main")
        self.apply.setMinimumWidth(150)
        self.cancel = QPushButton("取消")
        line(root, (self.footer, 1), self.cancel, self.apply)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        for j, row in enumerate(rows):
            idx = row["index"]
            clip = self.items[idx]
            item = QListWidgetItem(
                QIcon(marked(row).scaled(166, 94, Qt.KeepAspectRatio, Qt.SmoothTransformation)), ""
            )
            item.setCheckState(Qt.Unchecked)
            item.setTextAlignment(Qt.AlignCenter)
            item.setToolTip("点击画面查看细节，勾选框决定是否应用。")
            self.list.addItem(item)
        self.list.currentRowChanged.connect(self.showRow)
        self.list.itemChanged.connect(self.editedItem)
        self.include.clicked.connect(self.toggle)
        self.prev.clicked.connect(lambda: self.step(-1))
        self.next.clicked.connect(lambda: self.step(1))
        self.cut.valueChanged.connect(self.rank)
        self.reset.clicked.connect(self.resetRank)
        self.override.toggled.connect(self.rank)
        self.keep.toggled.connect(self.tally)
        self.filter.currentIndexChanged.connect(self.filterRows)
        self.apply.clicked.connect(self.accept)
        self.cancel.clicked.connect(self.reject)
        self.rank()
        self.list.setCurrentRow(
            next(
                (j for j in self.valid if (j or profile) and not self.locked(rows[j])),
                self.valid[0] if self.valid else -1,
            )
        )

    def locked(self, r):
        i = r["index"]
        return i in self.finishedRows or (i in self.existing and not self.override.isChecked())

    def resetRank(self):
        self.edited.clear()
        self.rank()

    def rank(self):
        cut = self.cut.value()
        self.limit.setText(str(cut))
        with QSignalBlocker(self.list):
            for j, row in enumerate(self.rows):
                it = self.list.item(j)
                i = row["index"]
                lock = self.locked(row)
                label = (
                    "已导出"
                    if i in self.finishedRows
                    else "手动保护"
                    if lock
                    else "参考"
                    if i == self.source
                    else f"相似 {row['score']}"
                )
                it.setText(
                    f"#{i + 1:03}    {label}   ·   {timestamp(row['anchor'], self.items[i].fps)}"
                )
                it.setFlags(
                    it.flags() & ~Qt.ItemIsUserCheckable
                    if lock
                    else it.flags() | Qt.ItemIsUserCheckable
                )
                if j not in self.edited or lock:
                    it.setCheckState(Qt.Checked if not lock and row["score"] >= cut else Qt.Unchecked)
        self.filterRows()
        self.tally()

    def selected(self):
        return [
            r
            for j, r in enumerate(self.rows)
            if self.list.item(j).checkState() == Qt.Checked and not self.locked(r)
        ]

    def filterRows(self):
        f = self.filter.currentIndex()
        self.valid = []
        for j, r in enumerate(self.rows):
            it = self.list.item(j)
            checked = it.checkState() == Qt.Checked
            candidate = r["score"] >= min(55, self.cut.value())
            show = [
                checked or candidate or j in self.edited,
                checked,
                not checked and candidate and not self.locked(r),
                True,
            ][f]
            it.setHidden(not show)
            if show:
                self.valid.append(j)
        if self.list.currentRow() not in self.valid:
            self.list.setCurrentRow(self.valid[0] if self.valid else -1)
        self.showRow(self.list.currentRow())

    def editedItem(self, it):
        self.edited.add(self.list.row(it))
        self.tally()
        self.filterRows()

    def toggle(self, checked):
        it = self.list.currentItem()
        if it:
            it.setCheckState(Qt.Checked if checked else Qt.Unchecked)

    def tally(self):
        n = len(self.selected())
        self.count.setText(f"已选 {n} 个镜头")
        self.apply.setEnabled(n > 0)
        self.apply.setText(f"确认并应用  ({n})")
        action = "保留原勾选" if self.keep.isChecked() else "替换本片源的勾选"
        extra = f"  ·  另有 {self.outside} 个其他片源的待导出项保持勾选。" if self.outside else ""
        self.footer.setText(
            f"{action}。跳过 {len(self.finishedRows)} 个已导出镜头。确认后可逐镜修正，点击「批量导出」才会处理。"
            + extra
        )

    def step(self, delta):
        if not self.valid:
            return
        j = self.list.currentRow()
        if j in self.valid:
            self.list.setCurrentRow(self.valid[(self.valid.index(j) + delta) % len(self.valid)])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "image"):
            self.showRow(self.list.currentRow())

    def showRow(self, j):
        self.image.clear()
        self.toLibrary.setEnabled(j >= 0)
        if self.profile and j >= 0:
            k = self.rows[j]["refnum"]
            photo = self.profile["refs"][k]
            p = QPixmap()
            p.loadFromData(photo["thumb"])
            self.ref.setPixmap(p.scaled(111, 106, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            name = self.refInfo.fontMetrics().elidedText(self.profile["name"], Qt.ElideRight, 135)
            self.refInfo.setText(
                f"{name}\n最接近 #{photo['num']:02}\n启用 {len(self.profile['refs'])} 张参考"
            )
            self.refInfo.setToolTip(self.profile["name"] + " · " + photo["label"])
        self.include.setEnabled(j >= 0 and not self.locked(self.rows[j]))
        self.include.setChecked(j >= 0 and self.list.item(j).checkState() == Qt.Checked)
        if j < 0:
            self.title.setText("当前筛选没有镜头")
            self.note.setText("可选择「全部检出镜头」查看低分候选。")
            return
        r = self.rows[j]
        i = r["index"]
        self.title.setText(f"镜头 {i + 1:03}    ·    F {r['anchor']}    ·    相似分 {r['score']}")
        self.image.setPixmap(
            marked(r).scaled(self.image.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )
        msg = "绿色框与加号标出目标，红色减号排除同框人物。"
        if i in self.finishedRows:
            msg = "此镜头已有导出记录，保留成片和标记。"
        elif self.locked(r):
            msg = "已有手动提示，默认保留。允许替换后可重新选择。"
        elif r["onlyhead"]:
            msg = "只检出头部。虚线框用于定位，追踪时使用绿色前景点，建议试播。"
        elif i == self.source:
            msg = "原始框选和提示点会保留。"
        self.note.setText(msg)


class FindRole:
    def findRole(self):
        if self.busy() or not self.c:
            return
        c = self.c
        ids = [j for j, v in enumerate(self.clips) if v.path == c.path]
        if len(ids) < 2:
            self.say("请先对整集执行「自动分镜」，再选择一个镜头框选人物。", True)
            return
        if not Path(c.path).is_file():
            self.say("找不到片源，请从工程菜单重新关联。", True)
            return
        if not c.guided or not c.box:
            if c.result:
                self.say("该镜头已有成片，且没有可用角色框。请选未导出的镜头，或复制片段再框选。", True)
                return
            pos = self.pos
            if not c.guided:
                self.modes[1].click()
            self.display = "source"
            self.seek(pos if not c.hints else c.prompt)
            self.say("已开启选人。停在清晰的一帧，拖框圈出一个角色，再点「跨镜头找人」。")
            return
        self.extra("role", ids)

    def reviewRole(self, task):
        self.sync()
        self.seek(self.pos)
        self.review = Review(self, task.data, task.items, task.profile)
        self.review.finished.connect(self.roleDone)
        self.review.open()

    def roleDone(self, result):
        dlg = self.review
        self.review = None
        dlg.deleteLater()
        if result != QDialog.Accepted:
            self.say("已取消识别结果，原勾选和标记保持不变。")
            return
        selected = {row["index"]: row for row in dlg.selected()}
        if not selected:
            return
        n = 0
        for i in dlg.items:
            c = self.clips[i]
            if c.result:
                continue
            if i not in selected:
                if not dlg.keep.isChecked():
                    c.checked = False
                continue
            row = selected[i]
            c.checked = True
            mode = 1 + dlg.mode.currentIndex()
            if i != dlg.source:
                self.dirty(c)
                c.hints = copy.deepcopy(row["hints"])
                c.anchor = row["anchor"]
                c.match = row["score"]
                n += 1
            elif c.mode != mode:
                self.dirty(c)
            c.mode = mode
            c.manual = True
        first = next((i for i in selected if i != dlg.source), dlg.source)
        self.rebuild(first)
        if self.flush():
            name = dlg.profile["name"] if dlg.profile else "参考角色"
            self.say(f"已更新 {n} 个镜头的「{name}」标记。用「下个已选」检查后点「批量导出」。")
