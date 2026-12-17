"""Project menu, autosave and recovery for the native editor."""

import json, logging, re, time, uuid
from pathlib import Path
from PySide6.QtCore import QTimer, QSignalBlocker
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QMenu, QFileDialog, QMessageBox
from localenv import EXPORTS
from mediaio import probe
from project_store import PROJECTS, Project, atomic_json, recover, check_output

FILTER = "Matte Studio 工程 (*.matte)"


class Projects:
    def setupProjects(self, home):
        self.homeDir = Path(home) if home else PROJECTS
        self.project = None
        self.restoring = True
        self.persist = bool(home) or not self.qa
        self.modified = False
        self.lastSaved = None
        self.projectTimer = QTimer(self)
        self.projectTimer.setSingleShot(True)
        self.projectTimer.timeout.connect(self.flush)
        menu = QMenu(self.projectButton)
        self.projectButton.setMenu(menu)

        def action(name, fn, key=None):
            a = menu.addAction(name)
            if key:
                a.setShortcut(QKeySequence(key))
                self.addAction(a)
            a.triggered.connect(lambda checked=False: fn())
            return a

        self.newAction = action("新建工程", self.newProject, "Ctrl+N")
        self.openAction = action("打开工程…", self.chooseProject, "Ctrl+Shift+O")
        self.saveAction = action("保存工程", self.saveNow, "Ctrl+S")
        self.copyAction = action("工程另存为…", self.saveCopy, "Ctrl+Shift+S")
        menu.addSeparator()
        action("打开工程目录", self.showProjects)
        self.linkAction = action("重新关联当前片源…", self.relink)
        self.recheckAction = action("重新检查成片", self.checkRenders)
        for combo in [self.level, self.margin, self.bg]:
            combo.currentIndexChanged.connect(self.schedule)
        self.longAuto.toggled.connect(self.schedule)
        self.restoring = False
        self.projectLabel("自动保存已开启")

    def showProjects(self):
        self.homeDir.mkdir(parents=True, exist_ok=True)
        self.open(self.project.file.parent if self.project else self.homeDir)

    def projectLabel(self, note, error=False):
        name = self.project.file.stem if self.project else "新工程"
        self.setWindowTitle(f"Matte Studio   /   {name}   ·   {note}")
        self.savedNote.setText(note)
        self.savedNote.setToolTip(str(self.project.file if self.project else self.homeDir))
        self.savedNote.setStyleSheet("color:#ff9a96" if error else "color:#83cbb8")

    def projectControls(self, free):
        for a in [self.newAction, self.openAction, self.copyAction]:
            a.setEnabled(free)
        self.linkAction.setEnabled(bool(free and self.c))
        self.recheckAction.setEnabled(bool(free and self.clips))

    def schedule(self, *unused):
        if not self.persist or self.restoring or (not self.clips and not self.project):
            return
        if not self.modified:
            self.projectLabel("正在保存…")
        self.modified = True
        if not self.projectTimer.isActive():
            self.projectTimer.start(400)

    def metadata(self):
        return dict(
            index=self.list.currentRow(),
            pos=self.pos,
            folder=str(self.folder),
            bg=self.bg.currentIndex(),
            level=self.level.currentIndex(),
            auto=self.longAuto.isChecked(),
            margin=self.margin.currentIndex(),
            display="result" if self.display == "result" else "source",
        )

    def suggestedFile(self):
        name = Path(self.clips[0].path).stem if self.clips else "新工程"
        base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)[:46].strip(" .")
        return self.homeDir / (base + time.strftime("_%Y%m%d_%H%M%S") + ".matte")

    def remember(self):
        if self.lastSaved != self.project.file:
            atomic_json(self.homeDir / "last.json", {"file": str(self.project.file)})
            self.lastSaved = self.project.file

    def flush(self, force=False):
        if not self.persist or self.restoring:
            return True
        self.projectTimer.stop()
        if not force and not self.modified:
            return True
        try:
            if not self.project:
                self.homeDir.mkdir(parents=True, exist_ok=True)
                path = self.suggestedFile()
                if path.exists():
                    path = path.with_stem(path.stem + "_" + uuid.uuid4().hex[:6])
                self.writeNew(path)
            else:
                self.project.save(self.clips, self.metadata())
            self.remember()
            self.modified = False
            self.projectLabel("已保存 " + time.strftime("%H:%M:%S"))
            return True
        except Exception as e:
            self.saveError(e)
            return False

    def saveError(self, e):
        self.modified = True
        logging.exception("project save")
        self.projectLabel("保存失败", True)
        self.savedNote.setToolTip(str(e))
        self.say("工程保存失败，请检查磁盘空间或另存为。" + str(e), True)

    def writeNew(self, path):
        new = Project(path)
        try:
            new.save(self.clips, self.metadata(), True)
        except Exception:
            new.close()
            raise
        if self.project:
            self.project.close()
        self.project = new

    def saveNow(self):
        if self.flush(True) and self.project:
            self.say("工程已保存到 " + str(self.project.file))

    def saveCopy(self):
        if self.busy():
            return
        self.homeDir.mkdir(parents=True, exist_ok=True)
        file, _ = QFileDialog.getSaveFileName(self, "工程另存为", str(self.suggestedFile()), FILTER)
        if file:
            self.saveAs(Path(file))

    def saveAs(self, file):
        if self.busy():
            return False
        path = Path(file).resolve()
        if not path.suffix:
            path = path.with_suffix(".matte")
        if self.project and path == self.project.file:
            return self.flush(True)
        try:
            if self.project and self.modified:
                self.flush()
            self.writeNew(path)
            self.remember()
            self.modified = False
            self.projectTimer.stop()
            self.projectLabel("已保存 " + time.strftime("%H:%M:%S"))
            self.say("已切换到新工程 " + str(path))
            return True
        except Exception as e:
            self.saveError(e)
            return False

    def chooseProject(self):
        if self.busy():
            return
        file, _ = QFileDialog.getOpenFileName(self, "打开工程", str(self.homeDir), FILTER)
        if file:
            self.openProject(file)

    def newProject(self):
        if self.busy() or not self.flush():
            return
        if self.project:
            self.project.close()
        self.project = None
        self.lastSaved = None
        self.restoring = True
        self.clearList()
        self.folder = EXPORTS
        self.bar.setValue(0)
        self.sync()
        self.restoring = False
        if self.flush(True):
            self.say("新工程已就绪，之前的工程可从工程目录重新打开。")

    def resumeProject(self):
        pointer = self.homeDir / "last.json"
        if not self.persist or not pointer.exists():
            return
        try:
            self.openProject(json.loads(pointer.read_text("utf8"))["file"], True)
        except Exception as e:
            logging.exception("startup recovery")
            self.say("无法读取上次工程位置，请手动打开工程。" + str(e), True)

    def openProject(self, file, resuming=False):
        if self.busy():
            return False
        if not self.flush():
            return False
        path = Path(file).resolve()
        if self.project and self.project.file == path:
            return True
        new = None
        try:
            if not path.is_file():
                raise FileNotFoundError("找不到工程 " + str(path))
            new = Project(path)
            clips, meta = new.read()
            fixed, redo, offline = recover(clips)
            absent = {x for x in {c.path for c in clips} if not Path(x).is_file()}
        except Exception as e:
            if new:
                new.close()
            logging.exception("open project")
            self.say("无法打开工程。" + str(e), True)
            return False
        self.stop()
        self.restoring = True
        if self.project:
            self.project.close()
        self.project = new
        self.clips = clips
        self.folder = Path(meta["folder"])
        self.failures = []
        self.bar.setValue(0)
        self.longAuto.setChecked(meta["auto"])
        self.level.setCurrentIndex(meta["level"])
        self.margin.setCurrentIndex(meta["margin"])
        self.bg.setCurrentIndex(meta["bg"])
        if clips:
            index = max(0, min(len(clips) - 1, meta["index"]))
            self.rebuild(index)
            if (
                self.c.status in ("完成", "缺少序列")
                and self.c.result
                and (meta.get("display") == "result" or self.c.path in absent)
            ):
                self.display = "result"
            else:
                self.display = "source"
            self.seek(meta["pos"])
        else:
            with QSignalBlocker(self.list):
                self.list.clear()
            self.select(-1)
        self.restoring = False
        self.projectLabel("已恢复" if resuming else "已打开")
        report = [
            f"已{'恢复' if resuming else '打开'} {len(clips)} 个镜头",
            f"{sum(bool(c.result) for c in clips)} 个已有导出记录",
        ]
        if fixed:
            report.append(f"找回 {fixed} 个导出结果")
        if redo:
            report.append(f"{redo} 个中断镜头可重新导出")
        if offline:
            report.append(f"{offline} 个输出需检查，批量将跳过")
        if absent:
            report.append(f"{len(absent)} 个片源离线，工程菜单可重新关联")
        if new.reverted:
            report.append("最新快照损坏，已使用上一版")
        self.say("  ·  ".join(report), bool(offline or absent or new.reverted))
        try:
            self.remember()
        except Exception as e:
            self.saveError(e)
        if fixed or redo or new.reverted:
            self.schedule()
        return True

    def relink(self):
        if self.busy() or not self.c:
            return
        old = self.c.path
        file, _ = QFileDialog.getOpenFileName(
            self, "重新关联此片源的所有镜头", str(Path(old).parent), "视频文件 (*)"
        )
        if not file:
            return
        self.replaceMedia(file)

    def replaceMedia(self, file):
        try:
            c = probe(Path(file).resolve())
            src = self.c
            if (c.w, c.h, c.rate, c.frames) != (src.w, src.h, src.rate, src.frames):
                raise ValueError("分辨率、帧率或帧数与原片不同。请选择同一片源。")
            old = src.path
            count = 0
            for i, item in enumerate(self.clips):
                if item.path == old:
                    item.path = c.path
                    count += 1
                    self.item(i)
            self.display = "source"
            self.seek(self.pos)
            self.sync()
            self.say(f"已重新关联 {count} 个镜头，原选人标记和已完成记录保留。")
            return True
        except Exception as e:
            self.say(str(e), True)
            return False

    def checkRenders(self):
        if self.busy():
            return
        total = bad = 0
        for i, c in enumerate(self.clips):
            if c.result:
                check_output(c)
                self.item(i)
                bad += int(c.status != "完成")
                total += 1
        self.sync()
        self.say(
            f"已检查 {total} 个导出记录，{bad} 个需检查。已有记录的镜头均跳过，需重做时请用「导出当前视频」。",
            bool(bad),
        )

    def closeProject(self):
        if not self.persist or self.restoring:
            return True
        self.lastSaved = None
        self.projectTimer.stop()
        if not self.flush(bool(self.clips or self.project)):
            answer = QMessageBox.warning(
                self,
                "工程保存失败",
                "本次改动尚未保存。仍要退出并丢弃未保存的改动吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return False
        if self.project:
            self.project.close()
        self.restoring = True
        return True
