"""Character library manager, independent of the edit and shot selection."""

from pathlib import Path
from types import SimpleNamespace
import logging
from PySide6.QtCore import Qt, QSize, QSignalBlocker
from PySide6.QtGui import QPixmap, QIcon, QPainter
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QLabel,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QFileDialog,
    QMessageBox,
    QAbstractItemView,
    QSizePolicy,
)
from viewer import Viewer
from cast import line, text
from mediaio import frames
from role_store import Library, decode, cut
from localenv import ROOT


def button(label, callback, style=""):
    b = QPushButton(label)
    b.setAutoDefault(False)
    b.setCursor(Qt.PointingHandCursor)
    b.setObjectName(style)
    b.clicked.connect(lambda checked=False: callback())
    return b


def pix(data, w, h):
    p = QPixmap()
    if data:
        p.loadFromData(data)
    return p.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation) if not p.isNull() else p


def tile(data):
    # Uniform canvas keeps photo numbers readable with mixed portrait and landscape shots.
    im = pix(data, 140, 126)
    square = QPixmap(140, 126)
    square.fill(Qt.transparent)
    p = QPainter(square)
    p.drawPixmap((140 - im.width()) // 2, (126 - im.height()) // 2, im)
    p.end()
    return QIcon(square)


def panel(layout, n):
    box = QFrame()
    box.setObjectName("panel")
    layout.addWidget(box, n)
    col = QVBoxLayout(box)
    col.setContentsMargins(13, 13, 13, 13)
    col.setSpacing(9)
    return col


class ProfileName(QDialog):
    def __init__(self, parent, role=None):
        super().__init__(parent)
        self.setWindowTitle("编辑角色" if role else "新建角色")
        self.setMinimumWidth(388)
        col = QVBoxLayout(self)
        col.setSpacing(10)
        col.setContentsMargins(20, 20, 20, 20)
        self.series = QLineEdit(role["series"] if role else "")
        self.series.setMaxLength(64)
        self.series.setPlaceholderText("作品名称，可留空")
        self.name = QLineEdit(role["name"] if role else "")
        self.name.setMaxLength(48)
        self.name.setPlaceholderText("角色名称")
        for title, field in [("作品", self.series), ("角色名", self.name)]:
            col.addWidget(text(title))
            col.addWidget(field)
        ok = button("保存角色", self.accept, "main")
        ok.setMinimumWidth(118)
        ok.setDefault(True)
        ok.setEnabled(bool(self.name.text().strip()))
        self.name.textChanged.connect(lambda s: ok.setEnabled(bool(s.strip())))
        line(col, None, button("取消", self.reject), ok)


class CropPhoto(QDialog):
    def __init__(self, parent, rgb, title, initial=None):
        super().__init__(parent)
        self.setWindowTitle("添加参考图")
        self.resize(min(parent.width(), 870), min(parent.height(), 620))
        col = QVBoxLayout(self)
        col.addWidget(text(title, "title"))
        col.addWidget(text("拖框只保留目标角色。建议包含完整发型、脸和一部分服装，避开其他角色。"))
        self.canvas = Viewer()
        self.canvas.clip = SimpleNamespace(box=initial, points=[])
        self.canvas.edit = True
        self.canvas.setCursor(Qt.CrossCursor)
        self.canvas.receive(rgb)
        self.canvas.mark.connect(lambda h: self.setBox(h[1:]) if h[0] == 2 else None)
        col.addWidget(self.canvas, 1)
        self.ok = button("保存选区", self.accept, "main")
        self.ok.setMinimumWidth(138)
        line(
            col,
            button("使用整张图", lambda: self.setBox(None)),
            None,
            button("取消", self.reject),
            self.ok,
        )
        self.setBox(initial)

    def setBox(self, rect):
        self.canvas.clip.box = rect
        self.canvas.update()
        self.ok.setText("保存选区" if rect else "保存整张图")

    def image(self):
        return cut(self.canvas.image, self.canvas.clip.box)


class LibraryDialog(QDialog):
    def __init__(self, owner, store, suggestion=None):
        super().__init__(owner)
        self.setWindowTitle("Matte Studio   /   角色库")
        self.resize(min(1170, max(960, owner.width() - 60)), min(740, max(570, owner.height() - 65)))
        self.setAcceptDrops(True)
        self.owner = owner
        self.db = store
        self.suggestion = suggestion
        self.profile = None
        self.current = None
        self.rows = []
        self.key = getattr(owner, "lastRole", None)
        self.setWindowModality(Qt.WindowModal)
        outer = QVBoxLayout(self)
        outer.setSpacing(13)
        outer.setContentsMargins(18, 16, 18, 16)
        self.title = text("角色库", "brand")
        line(
            outer,
            self.title,
            text("  跨工程共享   /   本地保存"),
            None,
            button("打开库目录", lambda: owner.open(self.db.folder)),
        )
        body = QHBoxLayout()
        body.setSpacing(12)
        outer.addLayout(body, 1)
        left = panel(body, 3)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("搜索作品或角色")
        self.filter.setClearButtonEnabled(True)
        left.addWidget(self.filter)
        self.people = QListWidget()
        self.people.setIconSize(QSize(54, 56))
        self.people.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.people.setTextElideMode(Qt.ElideRight)
        left.addWidget(self.people, 1)
        self.new = button("＋  新建角色", lambda: self.editRole(False), "secondary")
        self.rename = button("编辑", lambda: self.editRole(True), "minor")
        self.remove = button("删除", self.removeRole, "minor")
        line(left, (self.new, 1), self.rename, self.remove)
        right = panel(body, 8)
        self.head = text("参考图", "title")
        self.head.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.total = text("", "mint")
        line(right, (self.head, 1), self.total)
        self.addCurrent = button("从当前帧添加", self.takeFrame, "secondary")
        self.addFiles = button("导入图片…", self.browse)
        self.fromHit = button("保存此候选", self.takeHit, "secondary")
        self.fromHit.setVisible(suggestion is not None)
        line(right, self.addCurrent, self.addFiles, self.fromHit, None)
        right.addWidget(text("勾选参与匹配的参考图。可拖入多张单人图，双击图片可裁剪并另存。", "note"))
        self.photos = QListWidget()
        self.photos.setObjectName("matches")
        self.photos.setViewMode(QListWidget.IconMode)
        self.photos.setMovement(QListWidget.Static)
        self.photos.setResizeMode(QListWidget.Adjust)
        self.photos.setUniformItemSizes(True)
        self.photos.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.photos.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.photos.setIconSize(QSize(140, 126))
        self.photos.setGridSize(QSize(187, 182))
        right.addWidget(self.photos, 1)
        self.empty = text("", "meta")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        right.addWidget(self.empty, 1)
        self.all = button("全部启用", lambda: self.setAll(True), "minor")
        self.none = button("全部停用", lambda: self.setAll(False), "minor")
        self.recrop = button("裁剪另存", self.cropAgain, "minor")
        self.dropBtn = button("移除参考图", self.removePhoto, "minor")
        line(right, self.all, self.none, None, self.recrop, self.dropBtn)
        self.status = text("", "note")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(42)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.go = button("在本集查找", self.runSearch, "main")
        self.go.setMinimumWidth(175)
        self.go.setVisible(suggestion is None)
        if owner.c:
            self.go.setToolTip("查找 " + owner.c.path)
        self.doneBtn = button("完成" if suggestion else "关闭", self.reject)
        line(outer, (self.status, 1), self.doneBtn, self.go)
        self.people.currentRowChanged.connect(self.choose)
        self.people.itemDoubleClicked.connect(
            lambda *a: self.runSearch() if self.go.isEnabled() and not suggestion else None
        )
        self.photos.itemChanged.connect(self.switch)
        self.photos.currentRowChanged.connect(self.refreshCount)
        self.photos.itemDoubleClicked.connect(lambda *a: self.cropAgain())
        self.filter.textChanged.connect(self.listRoles)
        self.listRoles()

    def say(self, msg, error=False):
        self.status.setText(msg)
        self.status.setToolTip(msg)
        self.status.setStyleSheet("color:#ff9999" if error else "color:#a5baca")

    def listRoles(self, *args):
        query = self.filter.text().strip().casefold()
        self.roles = [r for r in self.db.roles() if query in (r["series"] + " " + r["name"]).casefold()]
        active = next(
            (n for n, r in enumerate(self.roles) if r["id"] == self.key), 0 if self.roles else -1
        )
        with QSignalBlocker(self.people):
            self.people.clear()
            for role in self.roles:
                title = role["name"] + "\n" + (role["series"] or "未分类") + f"  ·  {role['n']} 张"
                it = QListWidgetItem(QIcon(pix(role["thumb"], 54, 56)), title)
                it.setToolTip(title)
                it.setSizeHint(QSize(195, 76))
                self.people.addItem(it)
            self.people.setCurrentRow(active)
        self.choose(active)

    def choose(self, i):
        self.current = self.roles[i] if i >= 0 else None
        if self.current:
            self.key = self.current["id"]
            self.owner.lastRole = self.key
        self.rows = self.db.photos(self.key) if self.current else []
        self.head.setText(
            ((self.current["series"] + "  /  ") if self.current["series"] else "")
            + self.current["name"]
            if self.current
            else "参考图"
        )
        self.head.setToolTip(self.head.text())
        with QSignalBlocker(self.photos):
            self.photos.clear()
            for j, row in enumerate(self.rows):
                label = self.photos.fontMetrics().elidedText(row["label"], Qt.ElideMiddle, 116)
                it = QListWidgetItem(tile(row["thumb"]), f"#{j + 1:02}   " + label)
                it.setTextAlignment(Qt.AlignCenter)
                it.setToolTip(row["label"])
                it.setCheckState(Qt.Checked if row["active"] else Qt.Unchecked)
                self.photos.addItem(it)
            self.photos.setCurrentRow(0 if self.rows else -1)
        self.empty.setVisible(not self.rows)
        self.photos.setVisible(bool(self.rows))
        self.empty.setText(
            "从当前帧添加或拖入参考图\n\n建议选用不同角度、表情和服装的清晰画面。"
            if self.current
            else "先新建角色，再添加参考图。"
            if not self.filter.text()
            else "没有匹配的角色。"
        )
        for b in [self.addFiles, self.fromHit, self.rename, self.remove]:
            b.setEnabled(bool(self.current))
        self.addCurrent.setEnabled(
            bool(self.current and self.owner.c and Path(self.owner.c.path).is_file())
        )
        self.refreshCount()
        if self.suggestion:
            self.say("选中角色后点「保存此候选」。只保存你确认过的角色，参考库不会自动收录识别结果。")
        elif self.owner.c:
            short = self.status.fontMetrics().elidedText(
                Path(self.owner.c.path).name, Qt.ElideMiddle, 490
            )
            self.say("搜索范围  ·  " + short + "\n确认匹配结果后才会更新队列。")
        else:
            self.say("角色库可独立使用。导入视频并完成分镜后即可搜索。")

    def refreshCount(self, *args):
        enabled = sum(bool(r["active"]) for r in self.rows)
        self.total.setText(f"启用 {enabled} / {len(self.rows)} 张")
        self.go.setEnabled(bool(enabled and self.owner.c and not self.suggestion))
        for b in [self.all, self.none]:
            b.setEnabled(bool(self.rows))
        for b in [self.recrop, self.dropBtn]:
            b.setEnabled(self.photos.currentRow() >= 0)

    def switch(self, item):
        j = self.photos.row(item)
        if j < 0:
            return
        row = self.rows[j]
        value = item.checkState() == Qt.Checked
        try:
            self.db.active(row["id"], value)
            row["active"] = value
            self.refreshCount()
        except Exception as e:
            with QSignalBlocker(self.photos):
                item.setCheckState(Qt.Checked if row["active"] else Qt.Unchecked)
            self.say(str(e), True)

    def setAll(self, active):
        for j in range(len(self.rows)):
            self.photos.item(j).setCheckState(Qt.Checked if active else Qt.Unchecked)

    def editRole(self, existing):
        form = ProfileName(self, self.current if existing else None)
        if not existing and self.current:
            form.series.setText(self.current["series"])
        if form.exec() != QDialog.Accepted:
            return
        self.saveName(form.series.text(), form.name.text(), existing)

    def saveName(self, series, name, existing=False):
        try:
            self.key = self.db.name(series, name, self.key if existing else None)
            self.filter.clear()
            self.listRoles()
        except Exception as e:
            self.say(str(e), True)

    def removeRole(self):
        if not self.current:
            return
        if (
            QMessageBox.question(
                self,
                "删除角色",
                f"从角色库移除「{self.current['name']}」及其 {len(self.rows)} 张参考图？原始文件和工程不受影响。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            try:
                self.db.remove(self.key)
                self.listRoles()
            except Exception as e:
                self.say(str(e), True)

    def removePhoto(self):
        i = self.photos.currentRow()
        if i < 0:
            return
        if (
            QMessageBox.question(
                self,
                "移除参考图",
                "只从角色库移除此图？原图文件不受影响。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            try:
                self.db.drop(self.rows[i]["id"])
                self.listRoles()
            except Exception as e:
                self.say(str(e), True)

    def addOne(self, rgb, label, rect=None):
        if not self.current:
            return
        form = CropPhoto(self, rgb, label, rect)
        if form.exec() != QDialog.Accepted:
            return
        added = self.db.add(self.key, form.image(), label)
        self.listRoles()
        if added:
            self.photos.setCurrentRow(len(self.rows) - 1)
        self.say("已保存到角色库。" if added else "相同参考图已存在。")

    def takeFrame(self):
        c = self.owner.c
        if not c:
            return
        try:
            f = self.owner.pos
            with frames(c, f, 1, c.proxy(1280)) as read:
                rgb = read()
            self.addOne(
                rgb,
                f"镜头 {self.owner.list.currentRow() + 1:03} · F {f}",
                c.box if c.guided and c.prompt == f else None,
            )
        except Exception as e:
            self.say("读取当前帧失败。" + str(e), True)

    def takeHit(self):
        try:
            r = self.suggestion
            self.addOne(decode(r["jpeg"]), f"镜头 {r['index'] + 1:03} · F {r['anchor']}", r["outline"])
        except Exception as e:
            self.say(str(e), True)

    def cropAgain(self):
        i = self.photos.currentRow()
        if i < 0:
            return
        try:
            self.addOne(self.db.image(self.rows[i]["id"]), self.rows[i]["label"])
        except Exception as e:
            self.say(str(e), True)

    def browse(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择单人参考图（可多选）",
            str(ROOT),
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff)",
        )
        if files:
            self.importImages(files)

    def dragEnterEvent(self, e):
        if self.current and e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files and self.current:
            self.importImages(files)
            e.acceptProposedAction()

    def importImages(self, files):
        if not self.current:
            return
        ok = duplicates = 0
        errors = []
        for file in files:
            try:
                p = Path(file)
                if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif"):
                    raise ValueError("格式不支持")
                rgb = decode(p.read_bytes())
                if len(files) == 1:
                    self.addOne(rgb, p.name)
                    return
                if self.db.add(self.key, rgb, p.name):
                    ok += 1
                else:
                    duplicates += 1
            except Exception as e:
                errors.append(Path(file).name + " " + str(e))
        self.listRoles()
        self.say(
            f"已添加 {ok} 张，跳过重复 {duplicates} 张。"
            + (
                f"失败 {len(errors)} 张。" + errors[0]
                if errors
                else "多图按整张导入，可双击裁剪并停用原图。"
            ),
            bool(errors),
        )

    def runSearch(self):
        c = self.owner.c
        if not c or not self.current:
            return
        if not Path(c.path).is_file():
            self.say("当前片源离线，请先重新关联。", True)
            return
        if not c.hi and c.count / c.fps >= 60:
            self.say("请先点击「自动分镜」拆分当前长视频，再选择角色搜索。", True)
            return
        try:
            self.profile = self.db.selection(self.key)
        except Exception as e:
            self.say(str(e), True)
            return
        self.accept()


class LibraryTools:
    def showLibrary(self, suggestion=None):
        if self.busy():
            return
        self.stop()
        self.setpos(self.pos)
        try:
            folder = self.homeDir / "test_vault" if self.qa else ROOT / "CharacterLibrary"
            dlg = LibraryDialog(self, Library(folder), suggestion)
            if suggestion:
                dlg.setParent(self.review, dlg.windowFlags())
            self.vault = dlg
            dlg.finished.connect(self.libraryDone)
            dlg.open()
        except Exception as e:
            logging.exception("role library")
            self.say("角色库打开失败。" + str(e), True)

    def libraryDone(self, result):
        dlg = self.vault
        self.vault = None
        dlg.deleteLater()
        if result != QDialog.Accepted or not dlg.profile or self.c is None:
            return
        ids = [i for i, c in enumerate(self.clips) if c.path == self.c.path]
        self.extra("role", ids, dlg.profile)
