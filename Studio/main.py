import os, sys
from localenv import *
from tasks import Batch, Reader, Importer
from mediaio import *
from PySide6.QtWidgets import *
from PySide6.QtCore import Qt, QTimer, QSize, QSignalBlocker, QUrl
from PySide6.QtGui import QColor, QIcon, QPixmap, QFont, QDesktopServices, QShortcut, QKeySequence
from viewer import Viewer, Timeline
import copy, time, uuid
from projects import Projects
from project_store import stamp, receipt, check_output


def lab(text, style=""):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(style)
    return label


def btn(text, func=None, style="", tip=""):
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.setObjectName(style)
    if func:
        b.clicked.connect(lambda checked=False: func())
    if tip:
        b.setToolTip(tip)
    return b


def combo(items):
    box = QComboBox()
    box.addItems(items)
    return box


def line(layout):
    w = QFrame()
    w.setObjectName("line")
    w.setFixedHeight(1)
    layout.addWidget(w)


def row(layout, *items, stretch=7):
    h = QHBoxLayout()
    h.setSpacing(stretch)
    for a in items:
        if a is None:
            h.addStretch()
        elif type(a) == tuple:
            h.addWidget(a[0], a[1])
        else:
            h.addWidget(a)
    layout.addLayout(h)
    return h


def panel(layout, width=0):
    f = QFrame()
    f.setObjectName("panel")
    if width:
        f.setFixedWidth(width)
    layout.addWidget(f, 0 if width else 1)
    b = QVBoxLayout(f)
    b.setContentsMargins(14, 14, 14, 14)
    b.setSpacing(10)
    return b


def tc(i, fps):
    ms = round(i * 1000 / fps)
    sec, ms = divmod(ms, 1000)
    mins, sec = divmod(sec, 60)
    hr, mins = divmod(mins, 60)
    return f"{hr:02}:{mins:02}:{sec:02}.{ms:03}"


def elide(widget, text, width):
    widget.setText(widget.fontMetrics().elidedText(text, Qt.ElideMiddle, max(100, width)))
    widget.setToolTip(text)


from storyboard import Storyboard

from cast import FindRole
from library_ui import LibraryTools


class Window(LibraryTools, FindRole, Projects, Storyboard, QMainWindow):
    def __init__(self, qa=False, projectHome=None, resume=True):
        super().__init__()
        self.qa = qa
        self.setWindowTitle("Matte Studio   /   动漫视频抠像")
        self.setWindowIcon(QIcon(str(APP / "studio.ico")))
        self.setAcceptDrops(True)
        self.folder = EXPORTS
        self.clips = []
        self.c = None
        self.work = None
        self.importer = None
        self.reader = Reader()
        self.reader.image.connect(self.decoded)
        self.reader.stopped.connect(self.readerDone)
        self.reader.start()
        self.pos = 0
        self.playing = False
        self.display = "source"
        self.loading = False
        self.cache = {}
        self.version = 0
        self.kind = ""
        self.failures = []
        self.loop = QTimer(self)
        self.loop.timeout.connect(self.tick)
        self.auto = QTimer(self)
        self.auto.setSingleShot(True)
        self.auto.timeout.connect(
            lambda: self.launch("still") if self.c and not self.busy() and not self.c.missing else None
        )
        self.idle = QTimer(self)
        self.idle.setSingleShot(True)
        self.idle.timeout.connect(self.unload)
        self.seekDelay = QTimer(self)
        self.seekDelay.setSingleShot(True)
        self.seekDelay.timeout.connect(lambda: self.seek(self.pos))
        self.create()
        self.setupProjects(projectHome)
        self.resize(1480, 878)
        self.setMinimumSize(1120, 675)
        self.resize(
            self.size().boundedTo(
                QApplication.primaryScreen().availableGeometry().size() - QSize(25, 55)
            )
        )
        self.sync()
        for key, fn in [
            ("Space", self.play),
            ("Left", lambda: self.seek(self.pos - 1)),
            ("Right", lambda: self.seek(self.pos + 1)),
            ("I", lambda: self.trim("in")),
            ("O", lambda: self.trim("out")),
            ("Ctrl+O", self.browse),
            ("Ctrl+Z", self.undo),
        ]:
            QShortcut(QKeySequence(key), self, activated=fn)
        if resume:
            self.resumeProject()

    def create(self):
        center = QWidget()
        self.setCentralWidget(center)
        root = QVBoxLayout(center)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(12)
        self.add = btn("＋  导入视频", self.browse, "secondary", "Ctrl+O · 可多选或拖入")
        self.helpBtn = btn("使用说明", self.help)
        self.longAuto = QCheckBox("长视频自动分镜")
        self.longAuto.setChecked(True)
        self.longAuto.setToolTip("导入时自动扫描 60 秒及以上的视频。短片可手动分镜。")
        self.level = combo(["保守", "标准", "灵敏"])
        self.level.setCurrentIndex(1)
        self.level.setToolTip("分镜灵敏度。误切多时选保守，漏切多时选灵敏。")
        self.projectButton = btn("工程", style="project", tip="新建、打开、保存或另存工程")
        self.savedNote = lab("", "note")
        row(
            root,
            lab("M", "logo"),
            lab("Matte Studio", "brand"),
            self.projectButton,
            self.savedNote,
            None,
            lab("●  本地 CUDA     ", "mint"),
            self.longAuto,
            self.level,
            self.helpBtn,
            self.add,
        )
        middle = QHBoxLayout()
        middle.setSpacing(12)
        root.addLayout(middle, 1)
        left = panel(middle, 311)
        left.setSpacing(8)
        self.count = lab("0", "mint")
        row(left, lab("镜头列表", "title"), None, self.count)
        self.allBtn = btn("全选", lambda: self.checkGroup(True), "minor")
        self.noneBtn = btn("全不选", lambda: self.checkGroup(False), "minor")
        self.invBtn = btn("反选", lambda: self.checkGroup(None), "minor")
        self.nextMarked = btn("下个已选", self.goNext, "minor", "跳到下一个勾选的镜头")
        row(left, self.allBtn, self.noneBtn, self.invBtn, self.nextMarked, stretch=4)
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setIconSize(QSize(105, 63))
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.itemChanged.connect(self.changedCheck)
        self.list.currentRowChanged.connect(self.select)
        left.addWidget(self.list, 1)
        self.scanBtn = btn(
            "自动分镜",
            lambda: self.extra("scan"),
            "minor",
            "分析当前入出点之间的镜头切换。新镜头需重新勾选、选人。",
        )
        self.splitBtn = btn(
            "此处切开", lambda: self.extra("split"), "minor", "以播放头位置作为后一镜首帧"
        )
        self.joinBtn = btn(
            "合并下镜", self.joinNext, "minor", "相邻镜头合为一段，沿用前一镜的选人提示和设置"
        )
        row(left, self.scanBtn, self.splitBtn, self.joinBtn, stretch=4)
        self.dup = btn("复制片段", self.duplicate, "minor", "同一片源可多次设置不同出入点")
        self.remove = btn("移除", self.delete, "minor", "仅从队列移除，不会删除文件")
        self.clearBtn = btn("清空", self.newProject, "minor", "保存原工程并切换到空白工程")
        row(left, self.dup, self.remove, self.clearBtn, stretch=4)
        line(left)
        self.modeAll = btn(
            "应用设置到勾选项",
            self.applyAll,
            "",
            "同步模型、边缘和 PNG 设置。每段各自保留入出点与选人提示。",
        )
        self.role = btn(
            "跨镜头找人",
            self.findRole,
            "secondary",
            "在一个分镜内框选角色，搜索本片源全部镜头。可在确认页预览并调整勾选。",
        )
        self.libraryBtn = btn(
            "角色库", self.showLibrary, "secondary", "多图参考 · 选择已存角色搜索当前片源，无需再框选"
        )
        row(left, (self.role, 1), (self.libraryBtn, 1), stretch=5)
        left.addWidget(self.modeAll)
        mid = panel(middle)
        self.title = lab("预览", "title")
        self.title.setMinimumWidth(50)
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.badge = lab("未载入", "mint")
        self.bg = combo(["棋盘格", "纯黑", "纯白", "原图", "Alpha 蒙版", "左右对比"])
        self.bg.setToolTip("切换预览背景，不会写入成片")
        self.bg.currentIndexChanged.connect(self.background)
        row(mid, (self.title, 1), self.badge, self.bg)
        self.view = Viewer()
        self.view.mark.connect(self.hint)
        self.view.setFocusPolicy(Qt.ClickFocus)
        mid.addWidget(self.view, 1)
        self.meta = lab("原片与结果共用时间轴", "meta")
        self.fromSource = btn("原片", lambda: self.resetView(False), "minor")
        self.fromResult = btn("查看成片", lambda: self.resetView(True), "minor")
        self.openFile = btn("定位文件", self.locate, "minor")
        self.meta.setMinimumWidth(0)
        self.meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row(mid, (self.meta, 1), self.fromSource, self.fromResult, self.openFile)
        self.timeline = Timeline()
        self.timeline.valueChanged.connect(self.slide)
        mid.addWidget(self.timeline)
        self.clock = QLineEdit("00:00:00.000")
        self.clock.setObjectName("time")
        self.clock.setFixedWidth(125)
        self.clock.setToolTip("输入 时:分:秒.毫秒 或秒数，按回车在同一片源的镜头间跳转")
        self.clock.returnPressed.connect(self.jump)
        self.frm = lab("F 0", "meta")
        self.playBtn = btn("▶ 播放", self.play, "secondary", "空格 · 播放 / 暂停")
        self.prev = btn("◀", lambda: self.seek(self.pos - 1), "", "上一帧")
        self.next = btn("▶", lambda: self.seek(self.pos + 1), "", "下一帧")
        row(mid, self.playBtn, self.prev, self.next, self.clock, None, self.frm)
        self.inBtn = btn("设入点  I", lambda: self.trim("in"), "minor")
        self.outBtn = btn("设出点  O", lambda: self.trim("out"), "minor")
        self.resetBtn = btn("整段", lambda: self.trim("all"), "minor")
        self.range = lab("尚未选取范围", "note")
        row(mid, self.inBtn, self.outBtn, self.resetBtn, None, self.range, stretch=5)
        rightFrame = QFrame()
        rightFrame.setObjectName("panel")
        rightFrame.setFixedWidth(282)
        middle.addWidget(rightFrame)
        l = QVBoxLayout(rightFrame)
        l.setContentsMargins(1, 7, 1, 7)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        l.addWidget(scroll)
        form = QWidget()
        form.setStyleSheet("QWidget#settings{background:#151b24}")
        form.setObjectName("settings")
        scroll.setWidget(form)
        right = QVBoxLayout(form)
        right.setSpacing(8)
        right.setContentsMargins(13, 7, 13, 7)
        right.addWidget(lab("抠像模式", "title"))
        self.group = QButtonGroup(self)
        self.modes = []
        for j, title in enumerate(
            [
                "01    BiRefNet    ·    自动",
                "02    SAM2Anime    ·    选人",
                "03    VideoMaMa    ·    精修",
            ]
        ):
            b = btn(title, style="mode")
            b.setCheckable(True)
            self.group.addButton(b, j)
            self.modes.append(b)
            right.addWidget(b)
        self.group.idClicked.connect(self.configure)
        self.refineReady = (
            ROOT / "src/sammie/checkpoints/videomama/unet/diffusion_pytorch_model.safetensors"
        ).is_file() and (
            ROOT / "src/sammie/checkpoints/videomama/vae/diffusion_pytorch_model.fp16.safetensors"
        ).is_file()
        if not self.refineReady:
            self.modes[2].setToolTip("可选功能。运行 setup.cmd --refine 后重启。")
        self.guide = combo(["SAM2Anime  ·  指定人物", "BiRefNet  ·  自动全员"])
        self.guide.currentIndexChanged.connect(self.configure)
        right.addWidget(self.guide)
        self.desc = lab("", "meta")
        self.desc.setWordWrap(True)
        self.desc.setMinimumHeight(45)
        right.addWidget(self.desc)
        self.markPanel = QWidget()
        a = QVBoxLayout(self.markPanel)
        a.setContentsMargins(0, 0, 0, 0)
        self.first = btn("回到标记帧", lambda: self.resetView(False), "minor")
        self.undoBtn = btn("撤销", self.undo, "minor")
        self.erase = btn("清除", lambda: self.undo(True), "minor")
        row(a, self.first, self.undoBtn, self.erase)
        self.markCount = lab("", "mint")
        a.addWidget(self.markCount)
        right.addWidget(self.markPanel)
        line(right)
        self.adjust = QSpinBox()
        self.adjust.setRange(-12, 12)
        self.adjust.setSuffix(" px")
        self.feather = QSpinBox()
        self.feather.setRange(0, 16)
        self.feather.setSuffix(" px")
        for s, name in [(self.adjust, "边缘收缩 / 扩张"), (self.feather, "羽化")]:
            s.setFixedWidth(90)
            s.valueChanged.connect(self.configure)
            row(right, lab(name, "meta"), None, s)
        self.test = btn("标记帧预览", lambda: self.launch("still"), "secondary")
        self.trial = btn("试播 32 帧", lambda: self.launch("short"), "secondary")
        row(right, (self.test, 1), (self.trial, 1))
        right.addStretch()
        line(right)
        right.addWidget(lab("AE 导出", "title"))
        right.addWidget(lab("ProRes 4444  ·  MOV  ·  直通 Alpha", "meta"))
        self.png = QCheckBox("同时保存透明 PNG 序列")
        self.png.toggled.connect(self.configure)
        right.addWidget(self.png)
        self.loc = lab("", "note")
        self.loc.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.change = btn("更改", self.changeFolder, "minor")
        row(right, (self.loc, 1), self.change)
        self.bgSave = btn(
            "导出背景 PNG  ·  当前帧",
            lambda: self.extra("plate"),
            "secondary",
            "移除当前选定人物，保存模型补全图和透明留空图。VideoMaMa 未导出时使用引导蒙版。",
        )
        self.margin = combo(["紧贴边缘", "自动", "加宽"])
        self.margin.setToolTip(
            "仅控制背景补全区域。发丝残留时选加宽，想保留紧邻细节时选紧贴边缘。不改变 MOV 和透明留空图。"
        )
        self.margin.setCurrentIndex(1)
        row(right, lab("背景修补范围", "meta"), None, self.margin)
        self.directory = btn("打开输出目录", lambda: self.open(self.folder))
        right.addWidget(self.directory)
        bottom = panel(root)
        bottom.parentWidget().setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.status = lab("导入视频或拖入文件，即可开始。", "meta")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.pause = btn("暂停", self.pauseTask)
        self.cancel = btn("取消任务", self.cancelTask, "danger")
        self.single = btn("导出当前视频", lambda: self.launch("one"))
        self.batch = btn("   批量导出   ", lambda: self.launch("batch"), "main")
        row(bottom, (self.status, 1), self.pause, self.cancel, self.bgSave, self.single, self.batch)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        bottom.addWidget(self.bar)
        self.queueControls = [
            self.role,
            self.allBtn,
            self.noneBtn,
            self.invBtn,
            self.scanBtn,
            self.splitBtn,
            self.bgSave,
            self.margin,
        ]
        self.seekControls = [
            self.playBtn,
            self.prev,
            self.next,
            self.clock,
            self.timeline,
            self.inBtn,
            self.outBtn,
            self.resetBtn,
        ]
        self.configControls = self.modes + [
            self.guide,
            self.feather,
            self.adjust,
            self.png,
            self.markPanel,
        ]

    def help(self):
        QMessageBox.information(
            self,
            "Matte Studio · 快捷操作",
            "1. 拖入整集，默认自动检测 ≥60 秒的视频。短片可点「自动分镜」。点击缩略图预览，勾选左侧方框加入批量队列。手动分镜只扫描当前入出点，新镜头需重新勾选和选人。\n\n用 I / O 设入出点（包含出点），「整段」恢复本镜范围。漏切时用「此处切开」，误切时用「合并下镜」沿用前一镜提示。\n\n"
            "2. BiRefNet 自动提取所有人物。SAM2Anime 可在任意清晰帧拖框，左键加前景、右键排除背景，Ctrl+Z 撤销。切镜请分段重新选人。\n\n"
            "跨镜头找人：自动分镜后，在一个镜头内选择 SAM2Anime 或指定人物精修，拖框圈住单个角色，点击「跨镜头找人」。首次建立同片源索引，复查相似分和位置后确认。会从标记帧双向追踪。短暂出现、换装、遮挡可能漏检或误认。可取消勾选或清除后手动重框。\n\n"
            "角色库：按作品和角色建档，从当前帧、候选或外部图片添加参考图。可勾选启用不同视角和服装。换一集后完成分镜，打开「角色库」选择角色，再点「在本集查找」。角色资料独立于工程，保存在数据目录。\n\n"
            "3. VideoMaMa 可用选人或自动蒙版。标记帧预览显示引导蒙版，试播和导出才做时序精修。试播缓存标记帧附近最多 32 帧，导出时显示实时进度画面。空格播放，方向键逐帧。\n\n"
            "4. 批量导出仅处理勾选且未完成的镜头。可先统一设置，再逐段标记。已完成项用「导出当前视频」可另存新版本。MOV 保留分辨率，使用片源平均帧率，按 SDR / BT.709 输出，无声。AE 中选择直接 / 无遮罩 Alpha。PNG 序列需设为片源帧率。\n\n"
            "5. 停在目标帧，点击「导出背景 PNG」。自动模式移除全部检出人物，指定模式只移除选中人物。优先复用成片 Alpha，未导出时用引导模型。补全图先取邻帧可见区域，再用 Anime LaMa 估算遮挡部分，可能有伪影。另存一份人物位置透明的原图。发丝残留时可将「背景修补范围」设为加宽。\n\n"
            "6. 工程会自动保存，启动时恢复上次镜头、标记、设置和播放位置。Ctrl+S 立即保存，Ctrl+Shift+S 另存，Ctrl+Shift+O 打开，Ctrl+N 新建。可直接拖入 .matte 文件。工程内嵌缩略图，原片和成片按路径引用。\n\n"
            "批量导出跳过已有导出记录的镜头。中断的镜头从入点重做。原片移动后可用「工程 → 重新关联当前片源」。成片移回原处后点「重新检查成片」。修改入出点、模型或标记会使当前镜头需要重新导出。",
        )

    def busy(self):
        return self.work is not None or self.importer is not None

    def say(self, text, error=False):
        self.status.setStyleSheet("color:#ff9a96" if error else "color:#aec4d6")
        elide(self.status, text, self.status.width() if self.isVisible() else 700)

    def browse(self):
        if self.busy():
            return
        mask = "视频 (" + " ".join("*" + e for e in sorted(EXT)) + ")"
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入视频", str(Path(self.c.path).parent if self.c else ROOT), mask
        )
        if paths:
            self.importPaths(paths)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and not self.busy():
            e.acceptProposedAction()

    def dropEvent(self, e):
        if not self.busy():
            self.importPaths([a.toLocalFile() for a in e.mimeData().urls() if a.isLocalFile()])
            e.acceptProposedAction()

    def importPaths(self, paths):
        if self.busy():
            return
        if len(paths) == 1 and Path(paths[0]).suffix.lower() == ".matte":
            self.openProject(paths[0])
            return
        self.stop()
        inputs = []
        for item in paths:
            p = Path(item)
            if p.is_dir():
                inputs.extend(sorted(v for v in p.iterdir() if v.suffix.lower() in EXT and v.is_file()))
            elif p.suffix.lower() in EXT:
                inputs.append(p)
        if not inputs:
            self.say("未找到支持的视频文件。", True)
            return
        self.failures = []
        self.oldSize = len(self.clips)
        self.importer = Importer(inputs)
        self.importer.loaded.connect(self.addClip)
        self.importer.failed.connect(self.failures.append)
        self.importer.finished.connect(self.importDone)
        self.say("正在读取片源…")
        self.sync()
        self.importer.start()

    def addClip(self, c):
        self.clips.append(c)
        self.list.addItem("")
        self.item(len(self.clips) - 1)

    def importDone(self):
        closing = self.importer.isInterruptionRequested()
        self.importer.deleteLater()
        self.importer = None
        if closing:
            return
        if len(self.clips) > self.oldSize:
            self.list.setCurrentRow(self.oldSize)
        self.sync()
        todo = [
            j
            for j in range(self.oldSize, len(self.clips))
            if self.clips[j].count / self.clips[j].fps >= 60
        ]
        if todo and self.longAuto.isChecked():
            for i in todo:
                self.clips[i].checked = False
                self.item(i)
            self.extra("scan", todo)
            return
        self.say(
            f"已导入 {len(self.clips) - self.oldSize} 段视频。"
            + (
                "   跳过 " + str(len(self.failures)) + " 项 · " + self.failures[0]
                if self.failures
                else ""
            ),
            bool(self.failures),
        )

    def select(self, i):
        self.stop()
        self.cache = {}
        self.view.receive(None)
        self.c = c = self.clips[i] if 0 <= i < len(self.clips) else None
        self.timeline.clip = self.view.clip = c
        self.pos = c.prompt if c else 0
        self.display = "result" if c and c.available and Path(c.result).is_file() else "source"
        self.sync()
        if c and not self.busy():
            self.seek(c.prompt)
            if self.view.offline:
                return
            if c.result and c.status != "完成":
                self.say(f"{c.status}，保留导出记录，批量时跳过。可在工程菜单重新检查。", True)
                return
            self.say(
                c.message
                or (
                    "可在镜头内停到清晰的一帧，拖框选择角色。"
                    if c.missing
                    else "可以预览或导出当前片段。"
                ),
                c.status == "失败",
            )

    def duplicate(self):
        if self.c and not self.busy():
            c = copy.deepcopy(self.c)
            self.dirty(c)
            self.addClip(c)
            self.list.setCurrentRow(len(self.clips) - 1)

    def delete(self):
        if not self.c or self.busy():
            return
        i = self.list.currentRow()
        with QSignalBlocker(self.list):
            self.clips.pop(i)
            self.list.takeItem(i)
            for j in range(i, len(self.clips)):
                self.item(j)
            self.list.setCurrentRow(min(len(self.clips) - 1, i))
        self.select(self.list.currentRow())

    def clearList(self):
        if self.busy():
            return
        with QSignalBlocker(self.list):
            self.list.clear()
        self.clips = []
        self.select(-1)
        self.say("已清空队列，磁盘文件不变。")

    def sync(self):
        self.loading = True
        c = self.c
        free = not self.busy()
        selected = free and c is not None
        for b in [self.add, self.change, self.list, self.longAuto, self.level, self.libraryBtn]:
            b.setEnabled(free)
        for b in (
            [
                self.dup,
                self.remove,
                self.clearBtn,
                self.modeAll,
                self.test,
                self.trial,
                self.single,
                self.batch,
                self.fromSource,
            ]
            + self.seekControls
            + self.configControls
            + self.queueControls
        ):
            b.setEnabled(selected)
        self.modes[2].setEnabled(selected and self.refineReady)
        self.joinBtn.setEnabled(selected and self.canJoin())
        self.projectControls(free)
        self.fromResult.setEnabled(bool(selected and c.available))
        self.openFile.setEnabled(bool(selected and (c.result or c.plate)))
        for b in [self.pause, self.cancel]:
            b.setVisible(bool(self.work))
        self.pause.setEnabled(bool(self.work))
        self.cancel.setEnabled(bool(self.work))
        self.bgSave.setVisible(not self.work)
        self.batch.setVisible(not self.work)
        self.single.setVisible(not self.work)
        self.updateChecked()
        mode = c.mode if c else 0
        self.modes[mode].setChecked(True)
        self.guide.setVisible(mode == 2)
        self.guide.setCurrentIndex(0 if not c or c.manual else 1)
        self.adjust.setValue(c.adjust if c else 0)
        self.feather.setValue(c.feather if c else 0)
        self.png.setChecked(c.png if c else False)
        self.desc.setText(
            [
                "逐帧提取全部人物，无需点选。适合单人镜头和批量去背景。",
                "停在清晰的一帧拖框。左键加前景，右键排除背景。导出时双向追踪。",
                "预览只看引导蒙版。试播和导出会精修发丝，速度较慢。"
                + (" 拖框选人，左加右减。" if c and c.guided else ""),
            ][mode]
        )
        self.markPanel.setVisible(bool(c and c.guided))
        self.test.setText("标记帧预览" if c and c.guided else "首帧预览")
        self.trial.setText("试播 32 帧" if c is None else f"试播 {min(c.count, 32)} 帧")
        self.markCount.setText(
            f"F {c.prompt}   ·   {int(bool(c.box))} 框   +{sum(p[0] for p in c.points)} 前景   −{sum(not p[0] for p in c.points)} 背景"
            if c
            else ""
        )
        self.meta.setText(f"{c.w} × {c.h}    /    {c.fps:.3f} fps" if c else "支持多选文件及拖入文件夹")
        elide(self.title, Path(c.path).name if c else "画面预览", max(205, self.width() - 940))
        self.range.setText(f"{c.start} – {c.end - 1}    ·    {c.count} 帧" if c else "尚未选取范围")
        elide(self.loc, str(self.folder), 170)
        with QSignalBlocker(self.timeline):
            self.timeline.setRange(c.lo if c else 0, (c.hi or c.frames) - 1 if c else 1)
        self.timeline.update()
        self.loading = False
        self.setpos(self.pos)
        self.schedule()

    def dirty(self, c):
        c.status = "待处理"
        c.result = ""
        c.message = ""
        c.plate = ""
        c.ticket = ""
        c.mark = []

    def invalidate(self):
        self.stop()
        self.cache = {}
        self.display = "source"
        self.dirty(self.c)
        self.item(self.list.currentRow())
        self.sync()

    def configure(self, *args):
        if self.loading or self.busy() or not self.c:
            return
        c = self.c
        edgeChanged = (c.adjust, c.feather) != (self.adjust.value(), self.feather.value())
        if not edgeChanged and (c.mode, c.manual, c.png) == (
            self.group.checkedId(),
            self.guide.currentIndex() == 0,
            self.png.isChecked(),
        ):
            return
        c.mode = self.group.checkedId()
        c.manual = self.guide.currentIndex() == 0
        c.adjust = self.adjust.value()
        c.feather = self.feather.value()
        c.png = self.png.isChecked()
        self.invalidate()
        self.seek(c.prompt)
        if edgeChanged and not c.missing:
            self.auto.start(550)
        self.say(
            "请在清晰的一帧拖框或点选角色。"
            if c.missing
            else "设置已更新。标记帧预览检查边缘，试播可观察连续画面。"
        )

    def applyAll(self):
        c = self.c
        for i, j in enumerate(self.clips):
            if j.checked and not j.result and j is not c:
                for key in ("mode", "manual", "adjust", "feather", "png"):
                    setattr(j, key, getattr(c, key))
                self.dirty(j)
                self.item(i)
        self.sync()
        self.say("设置已应用到勾选的待处理项。各自的入出点与选人提示保持不变。")

    def hint(self, h):
        if not self.view.edit:
            return
        if self.c.missing:
            self.c.anchor = self.pos
        self.c.match = 0
        self.c.hints.append(h)
        self.refreshMarks()

    def undo(self, all=False):
        if not self.c or not self.c.guided or self.busy() or not self.c.hints:
            return
        if all:
            self.c.hints.clear()
        else:
            self.c.hints.pop()
        self.c.match = 0
        self.refreshMarks()

    def refreshMarks(self):
        was_plate = self.display == "plate"
        old = self.view.image
        self.invalidate()
        if self.pos != self.c.prompt or old is None or was_plate:
            self.seek(self.c.prompt)
        else:
            self.view.receive(old[:, :, :3].copy() if old.shape[2] == 4 else old)
        if not self.c.missing:
            self.auto.start(480)
        else:
            self.say("请在镜头内拖框，或单击人物。")

    def trim(self, op):
        if not self.c or self.busy():
            return
        c = self.c
        old = c.start
        oldend = c.end
        if op == "in":
            c.start = self.pos
            c.end = max(c.end, c.start + 1)
        elif op == "out":
            c.end = self.pos + 1
            c.start = min(self.pos, c.start)
        else:
            c.start = c.lo
            c.end = c.hi or c.frames
        if (old, oldend) == (c.start, c.end):
            return
        if (c.anchor < 0 and old != c.start) or (c.anchor >= 0 and not c.start <= c.anchor < c.end):
            c.hints = []
            c.anchor = -1
            c.match = 0
        self.invalidate()
        self.seek(c.start if op != "out" else self.pos)
        self.say(
            "请在剪辑范围内选择人物。"
            if c.missing
            else f"已选取 {c.count} 帧，时长 {c.count / c.fps:.2f} 秒。"
        )

    def changeFolder(self):
        folder = QFileDialog.getExistingDirectory(self, "输出目录", str(self.folder))
        if folder:
            self.folder = Path(folder)
            self.sync()

    def open(self, path):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.say("无法打开目录。", True)

    def locate(self):
        if not self.c:
            return
        path = self.c.plate if self.display == "plate" or not self.c.result else self.c.result
        if path:
            self.open(Path(path).parent)

    def background(self, i):
        self.view.bg = i
        self.view.update()

    def setpos(self, i):
        self.pos = i
        c = self.c
        if not self.playing and not self.busy() and not self.loading:
            self.schedule()
        with QSignalBlocker(self.timeline):
            self.timeline.setValue(i)
        self.clock.setText(tc(i, c.fps) if c else "00:00:00.000")
        self.frm.setText(f"F {i} / {c.frames - 1}" if c else "F 0")
        self.view.edit = bool(
            c
            and c.guided
            and (i == c.prompt or (not c.hints and c.start <= i < c.end))
            and not self.busy()
            and not self.playing
            and self.display not in ("result", "short", "plate", "live")
        )
        self.view.setCursor(Qt.CrossCursor if self.view.edit else Qt.ArrowCursor)
        self.view.update()
        self.badge.setText(
            {
                "short": "试播缓存",
                "still": "引导蒙版" if c and c.mode == 2 else "标记帧预览",
                "source": "原片",
                "result": "导出成片",
                "live": "实时预览",
                "plate": "背景补全图",
            }.get(self.display, "预览")
            if c
            else "未载入"
        )

    def stop(self):
        self.loop.stop()
        self.auto.stop()
        self.seekDelay.stop()
        self.version = self.reader.request()
        self.playing = False
        self.playBtn.setText("▶ 播放")

    def resetView(self, result):
        if self.busy() or not self.c:
            return
        self.display = "result" if result else "source"
        self.seek(self.c.start if result else self.c.prompt)

    def seek(self, i):
        if not self.c or self.busy():
            return
        self.view.offline = False
        self.stop()
        c = self.c
        i = max(c.lo, min((c.hi or c.frames) - 1, i))
        if self.display in ("short", "still") and i in self.cache:
            self.setpos(i)
            self.view.receive(self.cache[i])
            return
        if self.display != "result" or not c.start <= i < c.end:
            self.display = "source"
        self.setpos(i)
        self.view.receive(None)
        if self.display != "result" and not Path(c.path).is_file():
            self.view.offline = True
            self.view.edit = False
            self.say("片源离线。可通过工程菜单重新关联片源。", True)
            return
        self.version = self.reader.request(copy.deepcopy(c), i, 1, self.display == "result")

    def slide(self, i):
        if self.busy() or not self.c:
            return
        self.stop()
        self.setpos(i)
        self.view.edit = False
        self.seekDelay.start(80)

    def jump(self):
        try:
            n = 0
            for part in self.clock.text().split(":"):
                n = n * 60 + float(part)
            frame = round(n * self.c.fps)
            if self.c.hi and not self.c.lo <= frame < self.c.hi:
                for i, other in enumerate(self.clips):
                    if other.path == self.c.path and other.lo <= frame < other.hi:
                        self.list.setCurrentRow(i)
                        break
            self.seek(frame)
            self.view.setFocus()
        except Exception:
            self.say("时间格式示例 00:01:25.200 或 85.2", True)

    def play(self):
        if self.busy() or not self.c:
            return
        if self.playing:
            self.stop()
            self.setpos(self.pos)
            return
        self.stop()
        c = self.c
        if self.display == "short" and self.cache:
            self.playing = True
            self.playBtn.setText("Ⅱ 暂停")
            self.loop.start(max(1, round(1000 / c.fps)))
            return
        if self.display in ("still", "plate"):
            self.display = "source"
        i = self.pos if c.start <= self.pos < c.end - 1 else c.start
        self.playing = True
        self.setpos(i)
        self.playBtn.setText("Ⅱ 暂停")
        self.version = self.reader.request(copy.deepcopy(c), i, c.end - i, self.display == "result")

    def tick(self):
        if not self.cache:
            return
        i = self.pos + 1 if self.pos + 1 in self.cache else min(self.cache)
        self.setpos(i)
        self.view.receive(self.cache[i])

    def decoded(self, v, i, z):
        if v == self.version:
            self.setpos(i)
            self.view.receive(z)

    def readerDone(self, v, msg):
        if v == self.version:
            self.playing = False
            self.setpos(self.pos)
            self.playBtn.setText("▶ 播放")
            if msg:
                self.say(msg, True)

    def unload(self):
        if not self.work and "engine" in sys.modules:
            sys.modules["engine"].gpu.clear()

    def launch(self, op):
        if self.busy() or self.c is None:
            return
        self.stop()
        items = [
            (i, copy.deepcopy(c))
            for i, c in enumerate(self.clips)
            if (op == "batch" and c.checked and not c.result) or (op != "batch" and c is self.c)
        ]
        if not items:
            return
        sources = set()
        for i, c in items:
            if c.mode == 2 and op != "still" and not self.refineReady:
                self.say("请先运行 setup.cmd --refine 安装精修模型并重启，或切换到普通选人模式。", True)
                return
            if c.path not in sources and not Path(c.path).is_file():
                self.list.setCurrentRow(i)
                self.say(f"第 {i + 1} 项片源离线，请从工程菜单重新关联，或先取消勾选。", True)
                return
            sources.add(c.path)
            if c.missing:
                self.list.setCurrentRow(i)
                self.resetView(False)
                self.say(f"第 {i + 1} 项需要人物提示。请在镜头内拖框或左键标记前景。", True)
                return
        if op in ("one", "batch") and self.persist:
            for i, clip in items:
                self.clips[i].ticket = clip.ticket = uuid.uuid4().hex
            if not self.flush(True):
                for i, clip in items:
                    self.clips[i].ticket = ""
                return
        self.idle.stop()
        self.kind = "export" if op in ("one", "batch") else op
        self.cache = {}
        self.failures = []
        self.doneCount = 0
        self.total = len(items)
        self.work = Batch(items, self.folder, self.kind)
        for sig, slot in [
            (self.work.begin, self.begin),
            (self.work.update, self.updateFrame),
            (self.work.ended, self.ended),
            (self.work.finished, self.finished),
        ]:
            sig.connect(slot)
        self.step = 0
        self.bar.setValue(0)
        self.pause.setText("暂停")
        self.sync()
        self.say("正在准备任务…")
        self.work.start()

    def begin(self, i, pos):
        self.list.setCurrentRow(i)
        if self.kind == "export":
            self.c.status = "处理中"
            self.item(i)
        self.originFrame = {
            "export": self.c.start,
            "still": self.c.prompt,
            "short": self.c.previewStart,
        }[self.kind]
        self.step = pos
        self.display = "live"
        self.setpos(self.originFrame)
        self.timer = time.monotonic()

    def updateFrame(self, i, stage, p, idx, z, final):
        if not self.work:
            return
        if z is not None:
            self.setpos(self.originFrame + idx)
            self.view.receive(z)
            if final and self.kind != "export":
                self.cache[self.pos] = z
        if self.work.cancelled.is_set() or self.work.paused.is_set():
            return
        suffix = "  ·  引导蒙版" if self.c.mode == 2 and not final and z is not None else ""
        self.say(
            f"{self.step + 1} / {self.total}     {stage}{suffix}    ·    {p * 100:.0f}%     ·    {time.monotonic() - self.timer:.1f} s"
        )
        self.bar.setValue(round((self.step + p) / self.total * 1000))

    def ended(self, i, path, msg, n):
        c = self.clips[i]
        if n:
            self.doneCount += 1
            if path:
                c.result = path
                c.status = "完成"
                c.message = msg
                c.mark = stamp(path)
                if n < c.count:
                    c.end = c.start + n
        elif msg != "已取消":
            self.failures.append((i, msg))
            if self.kind == "export":
                c.status = "失败"
                c.message = msg
        elif self.kind == "export":
            c.status = "已取消"
        if self.kind == "export":
            if c.result and not n:
                check_output(c)
            ticket = c.ticket
            c.ticket = ""
            if self.flush(True) and ticket:
                try:
                    receipt(ticket).unlink(missing_ok=True)
                except OSError:
                    logging.warning("保存记录稍后清理")
        self.item(i)
        self.lastMsg = msg

    def finished(self):
        cancelled = self.work.cancelled.is_set()
        if self.kind == "export":
            for c in self.clips:
                c.ticket = ""
        self.work.deleteLater()
        self.work = None
        self.sync()
        if self.kind != "export":
            self.idle.start(90000)
        if (
            self.kind == "export"
            and self.c.result
            and self.c.status == "完成"
            and not cancelled
            and not self.failures
        ):
            self.display = "result"
            self.setpos(self.pos)
        elif self.kind != "export" and self.cache and not cancelled and not self.failures:
            self.display = self.kind
            self.setpos(self.originFrame)
            self.view.receive(self.cache[self.pos])
            if self.kind == "short":
                self.play()
        else:
            self.resetView(False)
        if cancelled:
            self.say(f"已停止，本轮完成 {self.doneCount} 项。未完成项可重新导出。")
        elif self.failures:
            self.say(
                f"{len(self.failures)} 项失败 · 第 {self.failures[0][0] + 1} 项  "
                + self.failures[0][1],
                True,
            )
        else:
            self.bar.setValue(1000)
            if self.kind == "export":
                self.say(f"已完成 {self.doneCount} 项导出。最后一项  " + self.lastMsg)
            elif self.kind == "still":
                self.say(
                    "引导蒙版已生成，试播或导出时才执行精修。"
                    if self.c.mode == 2
                    else "标记帧预览已更新。可以切换背景，或继续修改提示。"
                )
            else:
                self.say("正在循环试播标记帧附近的处理结果。点击「原片」返回选人和剪辑。")

    def pauseTask(self):
        if self.work.paused.is_set():
            self.work.paused.clear()
            self.pause.setText("暂停")
            self.say("继续处理…")
        else:
            self.work.paused.set()
            self.pause.setText("继续")
            self.say("暂停中，当前模型步骤结束后停止推进。")

    def cancelTask(self):
        self.work.cancelled.set()
        self.work.paused.clear()
        self.cancel.setEnabled(False)
        self.pause.setEnabled(False)
        self.say("正在取消，当前推理步骤可能需要数秒。")

    def closeEvent(self, e):
        if self.work:
            self.cancelTask()
            e.ignore()
            self.work.finished.connect(self.close)
            return
        if self.importer:
            self.importer.requestInterruption()
            e.ignore()
            self.importer.finished.connect(self.close)
            return
        self.stop()
        if not self.closeProject():
            e.ignore()
            return
        self.reader.close()
        e.accept()


def start():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet((APP / "theme.qss").read_text("utf8").replace("@APP@", APP.as_posix()))
    explicit = len(sys.argv) == 2 and Path(sys.argv[1]).suffix.lower() == ".matte"
    win = Window(resume=not explicit)
    win.show()
    if len(sys.argv) > 1:
        win.importPaths(sys.argv[1:])
    return app.exec()


if __name__ == "__main__":
    try:
        sys.exit(start())
    except Exception:
        logging.exception("startup")
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            0,
            "启动失败。请查看数据目录内的 logs/studio.log\n" + traceback.format_exc()[-450:],
            "Matte Studio",
            16,
        )
        raise
