"""Single-file Matte Studio project. Thumbnails are immutable, edits are transactions."""

import json, hashlib, logging, os, re, sqlite3, uuid, zlib
from pathlib import Path
from localenv import ROOT, CACHE
from mediaio import Clip, EXT
from PySide6.QtCore import QLockFile

PROJECTS = ROOT / "Projects"
FORMAT = 0x4D415454
VERSION = 1


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stamp(path):
    try:
        st = Path(path).stat()
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return []


def atomic_json(file, record):
    file.parent.mkdir(exist_ok=True, parents=True)
    tmp = file.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("x", encoding="utf8") as f:
            json.dump(record, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(file)
    finally:
        tmp.unlink(missing_ok=True)


def receipt(ticket):
    if not re.fullmatch("[0-9a-f]{32}", ticket):
        raise ValueError("导出编号无效")
    return CACHE / "studio" / "receipts" / (ticket + ".json")


def commit_intent(c, file, target, n):
    # An atomic directory rename publishes the verified MOV. If the process dies
    # before the Qt callback runs, the exact destination and file identity survive.
    atomic_json(receipt(c.ticket), dict(path=str(target), mark=stamp(file), frames=n))


def check_output(c):
    if not c.result:
        return
    actual = stamp(c.result)
    if not actual:
        c.status = "成片离线"
    elif c.mark and c.mark != actual:
        c.status = "成片变更"
    elif c.png and not all(
        (Path(c.result).parent / "PNG" / f"{n:07d}.png").is_file() for n in {0, c.count - 1}
    ):
        c.status = "缺少序列"
    else:
        c.status = "完成"
        c.mark = actual


def recover(clips):
    recovered = interrupted = offline = 0
    for c in clips:
        if c.ticket:
            note = receipt(c.ticket)
            if note.exists():
                try:
                    data = json.loads(note.read_text("utf8"))
                    if (
                        data["mark"]
                        and stamp(data["path"]) == data["mark"]
                        and data["path"].lower().endswith(".mov")
                        and 0 < data["frames"] <= c.count
                    ):
                        c.result = data["path"]
                        c.mark = data["mark"]
                        c.end = c.start + data["frames"]
                        c.message = "已从完成记录恢复导出结果。"
                        recovered += 1
                except Exception:
                    logging.exception("recover render")
            c.ticket = ""
        if c.result:
            check_output(c)
            offline += int(c.status != "完成")
        elif c.status in ("处理中", "完成", "成片离线", "成片变更", "缺少序列"):
            c.status = "待处理"
            c.message = "上次处理未完成，可重新加入批量导出。"
            interrupted += 1
    return recovered, interrupted, offline


def validate(c):
    if (
        type(c.anchor) is not int
        or type(c.match) is not int
        or not 0 <= c.match <= 100
        or (c.anchor != -1 and not c.start <= c.anchor < c.end)
    ):
        raise ValueError("选人帧无效。")
    if not (
        c.mode in (0, 1, 2)
        and isinstance(c.mode, int)
        and -12 <= c.adjust <= 12
        and 0 <= c.feather <= 16
        and 0 < c.w <= 65536
        and 0 < c.h <= 65536
        and 0 < c.fps <= 500
        and 0 <= c.lo <= c.start < c.end <= (c.hi or c.frames) <= c.frames <= 2147483647
    ):
        raise ValueError("镜头参数或时间范围无效。")
    if not all(
        type(n) is int for n in (c.w, c.h, c.start, c.end, c.lo, c.hi, c.frames, c.adjust, c.feather)
    ):
        raise ValueError("镜头帧号无效。")
    if not all(type(n) is bool for n in (c.checked, c.png, c.manual)):
        raise ValueError("镜头开关无效。")
    if not all(
        type(n) is str for n in (c.path, c.result, c.plate, c.ticket, c.message, c.status, c.rate)
    ):
        raise ValueError("镜头路径或状态无效。")
    if not Path(c.path).is_absolute() or Path(c.path).suffix.lower() not in EXT:
        raise ValueError("片源路径无效。")
    if c.result and (not Path(c.result).is_absolute() or not c.result.lower().endswith(".mov")):
        raise ValueError("成片路径无效。")
    if c.ticket:
        receipt(c.ticket)
    if c.plate and (not Path(c.plate).is_absolute() or not c.plate.lower().endswith(".png")):
        raise ValueError("背景图片路径无效。")
    if not isinstance(c.hints, list):
        raise ValueError("选人标记无效。")
    for h in c.hints:
        if not (
            isinstance(h, list)
            and h[0] in (0, 1, 2)
            and len(h) == (5 if h[0] == 2 else 3)
            and all(0 <= x <= 1 for x in h[1:])
        ):
            raise ValueError("选人标记无效。")


class Project:
    def __init__(self, file):
        self.file = Path(file).resolve()
        if self.file.suffix.lower() != ".matte":
            raise ValueError("请使用 .matte 工程文件。")
        self.lock = QLockFile(str(self.file) + ".lock")
        self.lock.setStaleLockTime(0)
        if not self.lock.tryLock(0):
            raise OSError("工程已在其他窗口打开或当前目录不可写。")
        self.known = set()
        self.saved = None
        self.reverted = False

    def close(self):
        self.lock.unlock()

    def db(self, path, creating=False):
        con = sqlite3.connect(
            path.as_uri() + ("?mode=rwc" if creating else "?mode=rw"), uri=True, timeout=1
        )
        con.execute("PRAGMA trusted_schema=OFF")
        con.execute("PRAGMA temp_store=MEMORY")
        con.execute("PRAGMA synchronous=FULL")
        if creating:
            con.executescript(f"""
            PRAGMA application_id={FORMAT};
            PRAGMA user_version={VERSION};
            CREATE TABLE images(id TEXT PRIMARY KEY, jpeg BLOB NOT NULL);
            CREATE TABLE states(id INTEGER PRIMARY KEY, data BLOB NOT NULL, hash TEXT NOT NULL);
            """)
        elif (
            con.execute("PRAGMA application_id").fetchone()[0] != FORMAT
            or con.execute("PRAGMA user_version").fetchone()[0] != VERSION
        ):
            con.close()
            raise ValueError("文件格式不正确或工程版本不受支持。")
        return con

    def save(self, clips, meta, create=False):
        images = {}
        rows = []
        for c in clips:
            key = digest(c.thumb) if c.thumb else ""
            if key and (create or key not in self.known):
                images[key] = c.thumb
            rows.append(dict(vars(c), thumb=key))
        raw = json.dumps(
            [meta, rows], ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
        checksum = digest(raw)
        if not create and checksum == self.saved and self.file.exists():
            return
        path = self.file.with_name("." + uuid.uuid4().hex + ".tmp") if create else self.file
        try:
            con = self.db(path, create)
            try:
                with con:
                    con.executemany("INSERT OR IGNORE INTO images VALUES (?,?)", images.items())
                    con.execute(
                        "INSERT INTO states(data,hash) VALUES (?,?)", (zlib.compress(raw, 1), checksum)
                    )
                    con.execute(
                        "DELETE FROM states WHERE id NOT IN (SELECT id FROM states ORDER BY id DESC LIMIT 2)"
                    )
            finally:
                con.close()
            if create:
                path.replace(self.file)
        finally:
            if create:
                path.unlink(missing_ok=True)
        self.known.update(images)
        self.saved = checksum

    def read(self):
        con = self.db(self.file)
        try:
            images = dict(con.execute("SELECT id,jpeg FROM images"))
            self.known = set(images)
            for revision, (blob, checksum) in enumerate(
                con.execute("SELECT data,hash FROM states ORDER BY id DESC")
            ):
                try:
                    raw = zlib.decompress(blob)
                    if digest(raw) != checksum:
                        raise ValueError("工程校验失败。")
                    meta, rows = json.loads(raw)
                    clips = []
                    for row in rows:
                        key = row["thumb"]
                        row["thumb"] = images[key] if key else b""
                        if key and digest(row["thumb"]) != key:
                            raise ValueError("缩略图校验失败。")
                        c = Clip(**row)
                        validate(c)
                        clips.append(c)
                    if not (
                        type(meta["auto"]) is bool
                        and all(
                            type(meta[x]) is int and 0 <= meta[x] < n
                            for x, n in [("level", 3), ("margin", 3), ("bg", 6)]
                        )
                        and type(meta["index"]) is int
                        and type(meta["pos"]) is int
                        and Path(meta["folder"]).is_absolute()
                    ):
                        raise ValueError("工程参数无效。")
                    self.saved = None if revision else checksum
                    self.reverted = bool(revision)
                    return clips, meta
                except Exception:
                    logging.exception("project revision broken")
            raise ValueError("无法读取有效的工程快照，已保留原文件。")
        finally:
            con.close()
