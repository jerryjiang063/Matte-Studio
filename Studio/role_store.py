"""Shared offline character library. Reference pixels live in the database."""

import hashlib, sqlite3, uuid, time
from contextlib import contextmanager
from pathlib import Path
import numpy as np
import cv2 as cv
from localenv import ROOT

FEATURE_VERSION = "ccip24-head2-body13-crop1"


def decode(raw):
    im = cv.imdecode(np.frombuffer(raw, "u1"), cv.IMREAD_UNCHANGED)
    if im is None:
        raise ValueError("图片无法解码。")
    if im.dtype == np.uint16:
        im = (im // 257).astype("u1")
    if im.ndim == 2:
        return cv.cvtColor(im, cv.COLOR_GRAY2RGB)
    if im.shape[2] == 4:
        a = im[:, :, 3:].astype("f") / 255
        im = (im[:, :, :3] * a + 171 * (1 - a)).round().astype("u1")
    return cv.cvtColor(im, cv.COLOR_BGR2RGB)


def encode(rgb, limit, quality):
    h, w = rgb.shape[:2]
    if max(w, h) > limit:
        f = limit / max(w, h)
        rgb = cv.resize(rgb, (max(1, round(w * f)), max(1, round(h * f))), interpolation=cv.INTER_AREA)
    ok, jpg = cv.imencode(
        ".jpg", cv.cvtColor(rgb, cv.COLOR_RGB2BGR), [cv.IMWRITE_JPEG_QUALITY, quality]
    )
    if not ok:
        raise ValueError("无法保存参考图。")
    return jpg.tobytes()


def cut(rgb, rect=None):
    if rect is not None:
        h, w = rgb.shape[:2]
        l, t, r, b = np.rint(np.clip(rect, 0.0, 1.0) * [w, h, w, h]).astype(int)
        rgb = rgb[t:b, l:r]
    if min(rgb.shape[:2]) < 12:
        raise ValueError("参考区域太小，请框选更清晰的画面。")
    return rgb


class Library:
    def __init__(self, folder=None):
        self.folder = Path(folder or ROOT / "CharacterLibrary")
        self.path = self.folder / "characters.sqlite3"
        self.folder.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS roles(id TEXT PRIMARY KEY,series TEXT NOT NULL,
                name TEXT NOT NULL,updated INTEGER,UNIQUE(series,name));
            CREATE TABLE IF NOT EXISTS photos(id TEXT PRIMARY KEY,role TEXT REFERENCES roles(id) ON DELETE CASCADE,
                label TEXT NOT NULL,image BLOB NOT NULL,thumb BLOB NOT NULL,sha TEXT NOT NULL,
                active INTEGER DEFAULT 1,model TEXT,vec BLOB,UNIQUE(role,sha));
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA temp_store=MEMORY")
            with db:
                yield db
        finally:
            db.close()

    def roles(self):
        with self.db() as db:
            return [
                dict(r)
                for r in db.execute("""SELECT r.*, (SELECT count(*) FROM photos WHERE role=r.id) AS n,
                (SELECT thumb FROM photos WHERE role=r.id ORDER BY active DESC,rowid LIMIT 1) AS thumb
                FROM roles r ORDER BY updated DESC""")
            ]

    def name(self, series, name, key=None):
        series, name = series.strip(), name.strip()
        if not name:
            raise ValueError("请填写角色名。")
        if len(name) > 48 or len(series) > 64:
            raise ValueError("名称过长。")
        with self.db() as db:
            try:
                if key is None:
                    key = uuid.uuid4().hex
                    db.execute("INSERT INTO roles VALUES(?,?,?,?)", (key, series, name, time.time_ns()))
                else:
                    db.execute(
                        "UPDATE roles SET series=?,name=?,updated=? WHERE id=?",
                        (series, name, time.time_ns(), key),
                    )
            except sqlite3.IntegrityError:
                raise ValueError("该作品下已有同名角色。")
        return key

    def remove(self, key):
        with self.db() as db:
            db.execute("DELETE FROM roles WHERE id=?", (key,))

    def photos(self, key):
        with self.db() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT id,label,thumb,active FROM photos WHERE role=? ORDER BY rowid", (key,)
                )
            ]

    def image(self, pid):
        with self.db() as db:
            row = db.execute("SELECT image FROM photos WHERE id=?", (pid,)).fetchone()
            if not row:
                raise ValueError("参考图已被移除。")
            return decode(row[0])

    def active(self, pid, value):
        with self.db() as db:
            db.execute("UPDATE photos SET active=? WHERE id=?", (int(value), pid))

    def drop(self, pid):
        with self.db() as db:
            db.execute("DELETE FROM photos WHERE id=?", (pid,))

    def add(self, key, rgb, label, rect=None):
        rgb = cut(rgb, rect)
        jpg = encode(rgb, 1280, 96)
        thumb = encode(rgb, 300, 90)
        sha = hashlib.sha256(jpg).hexdigest()
        with self.db() as db:
            pid = uuid.uuid4().hex
            done = db.execute(
                "INSERT OR IGNORE INTO photos(id,role,label,image,thumb,sha) VALUES (?,?,?,?,?,?)",
                (pid, key, label[:180], jpg, thumb, sha),
            ).rowcount
            if not done:
                return None
            db.execute("UPDATE roles SET updated=? WHERE id=?", (time.time_ns(), key))
            return pid

    def selection(self, key):
        with self.db() as db:
            name = db.execute("SELECT name,series FROM roles WHERE id=?", (key,)).fetchone()
            if name is None:
                raise ValueError("请选择角色。")
            refs = [
                dict(r, num=n)
                for n, r in enumerate(
                    db.execute(
                        "SELECT id,thumb,label,active FROM photos WHERE role=? ORDER BY rowid", (key,)
                    ),
                    1,
                )
                if r["active"]
            ]
            if not refs:
                raise ValueError("请至少启用一张参考图。")
            return dict(key=key, folder=str(self.folder), refs=refs, **dict(name))

    def features(self, profile, check, progress):
        from identity import Models, detect, crop, area, color

        vectors = []
        net = None
        for i, photo in enumerate(profile["refs"]):
            check()
            progress(
                0.946 + 0.030 * i / len(profile["refs"]),
                f"提取角色参考特征  {i + 1} / {len(profile['refs'])}",
            )
            with self.db() as db:
                row = db.execute("SELECT model,vec FROM photos WHERE id=?", (photo["id"],)).fetchone()
            if not row:
                raise ValueError("参考图已变更，请重新选择角色。")
            if row["model"] == FEATURE_VERSION and row["vec"] and len(row["vec"]) == 1681 * 4:
                vec = np.frombuffer(row["vec"], "<f4")
                if np.isfinite(vec).all():
                    vectors.append(((vec[:768], vec[768:1536], vec[1536:1680]), bool(vec[-1])))
                    continue
            if net is None:
                net = Models()
            rgb = self.image(photo["id"])
            h, w = rgb.shape[:2]
            f = 512 / max(w, h)
            size = (max(1, round(w * f)), max(1, round(h * f)))
            padded = np.full((576, 576, 3), 150, "u1")
            x = (576 - size[0]) // 2
            y = (576 - size[1]) // 2
            padded[y : y + size[1], x : x + size[0]] = cv.resize(
                rgb, size, interpolation=cv.INTER_AREA if f < 1 else cv.INTER_LINEAR
            )
            inp = cv.dnn.blobFromImage(padded, 1 / 255, (576, 576))
            heads = detect(net.head.run(None, {"images": inp})[0][0], (576, 576), 0.28)

            def quality(item):
                box, q = item
                a, b, u, v = box
                return q * area(box) ** 0.52 * (1 - 0.58 * abs(a + u - 1))

            if heads:
                box, _ = max(heads, key=quality)
                box = np.clip((box * 576 - [x, y, x, y]) / [size[0], size[1], size[0], size[1]], 0, 1)
                if area(box) < 0.001:
                    heads = []
            if heads:
                small = crop(padded, max(heads, key=quality)[0], 0.16)
                head, body = net.embed([small, rgb], check)
                col = color(crop(rgb, box, 0))
            else:
                head = body = net.embed([rgb], check)[0]
                col = color(rgb)
            vec = np.concatenate([head, body, col, [int(bool(heads))]]).astype("<f4")
            with self.db() as db:
                db.execute(
                    "UPDATE photos SET model=?,vec=? WHERE id=?",
                    (FEATURE_VERSION, vec.tobytes(), photo["id"]),
                )
            vectors.append(((head, body, col), bool(heads)))
        return vectors
