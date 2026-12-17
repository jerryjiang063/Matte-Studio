"""One streaming decode, cut detection on the same CFR grid as mediaio.frames."""

import hashlib, base64, json, logging, os, tempfile, subprocess as sp, uuid
from pathlib import Path
import numpy as np
import cv2 as cv
from localenv import FF, TEMP, HIDDEN, CACHE
from mediaio import info, Cancelled

VERSION = "scene4"


def _read(c, hw, check, progress):
    w, h = 224, 126
    if c.w < c.h:
        w, h = h, w
    start = max(0, (c.start - 0.15) / c.fps)
    cmd = [FF, "-v", "error", "-nostdin", "-threads", "5", "-ss", f"{start:.9f}"]
    if hw:
        cmd += ["-c:v", hw + "_cuvid", "-resize", f"{w}x{h}"]
    cmd += [
        "-i",
        c.path,
        "-map",
        "0:V:0",
        "-an",
        "-sn",
        "-dn",
        "-filter_threads",
        "2",
        "-vf",
        f"fps={c.rate}:round=near,scale={w}:{h}:flags=fast_bilinear",
        "-frames:v",
        str(c.count),
        "-pix_fmt",
        "bgr24",
        "-f",
        "rawvideo",
        "-",
    ]
    features = []
    thumbs = {}
    prev = oldhist = None
    # Correct display aspect for the thumbnails, independently from detection.
    scale = min(224 / c.w, 156 / c.h)
    size = (max(2, round(c.w * scale)), max(2, round(c.h * scale)))
    with tempfile.TemporaryFile(dir=TEMP) as log:
        p = sp.Popen(cmd, stdout=sp.PIPE, stderr=log, creationflags=HIDDEN)
        try:
            for i in range(c.count):
                check()
                im = np.empty((h, w, 3), "u1")
                read = p.stdout.readinto(im)
                if not read:
                    break
                if read != im.nbytes:
                    raise IOError("分镜预览帧不完整")
                if i % 96 == 0:
                    progress(i / c.count, "扫描画面" + (" · NVDEC" if hw else " · CPU"))
                # Blur spatial noise and leave out any frame-border noise.
                small = cv.resize(im[3:-3, 3:-3], (56, 32), interpolation=cv.INTER_AREA)
                gray = cv.cvtColor(small, cv.COLOR_BGR2GRAY)
                hist = cv.calcHist([small], [0, 1, 2], None, [8, 8, 8], [0, 256] * 3)
                if prev is not None and oldhist is not None:
                    d = cv.absdiff(small, prev)
                    diff = sum(cv.mean(d)[:3]) / 3
                    histdiff = 1 - cv.compareHist(hist, oldhist, cv.HISTCMP_INTERSECT) / gray.size
                    active = cv.countNonZero(cv.inRange(d.max(axis=2), 24, 255)) / gray.size
                    change = diff * 0.72 + histdiff * 15 + active * 10
                else:
                    change = diff = active = 0
                features.append((change, diff, active, cv.mean(gray)[0], float(gray.std())))
                if i % 4 == 0 or change >= 12:
                    frame = im if size == (w, h) else cv.resize(im, size)
                    thumbs[i] = cv.imencode(".jpg", frame, [cv.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()
                prev, oldhist = small, hist
            if p.wait() != 0 or not features:
                log.seek(0)
                raise RuntimeError("无法扫描片源。" + log.read().decode("utf8", "replace")[-320:])
        finally:
            if p.poll() is None:
                p.kill()
            p.stdout.close()
            p.wait()
    return np.array(features), thumbs


def boundaries(f, fps, level=1):
    n = len(f)
    if n < 3:
        return [0, n]
    minlen = max(3, round(fps * [0.48, 0.26, 0.15][level]))
    base = [25.0, 18.0, 12.8][level]
    candidates = []
    a = f[:, 0]
    for i in np.nonzero((a > base) & (f[:, 1] > base * 0.48) & (f[:, 2] > 0.15))[0]:
        context = np.r_[a[max(0, i - 6) : i], a[i + 1 : i + 7]]
        noise = np.percentile(context, 75) if len(context) else 0
        if a[i] < max(base, min(54.0, base * 0.72 + noise * 1.45)):
            continue
        # A single white or black flash followed by a rapid return is not a cut.
        if (
            i < n - 2
            and a[i + 1] > base
            and abs(f[i - 1, 3] - f[i + 1, 3]) < 8
            and abs(f[i - 1, 4] - f[i + 1, 4]) < 7
            and (f[i, 3] < 12 or f[i, 3] > 244)
        ):
            continue
        if (
            i > 1
            and i < n - 1
            and a[i - 1] > base
            and abs(f[i - 2, 3] - f[i, 3]) < 8
            and abs(f[i - 2, 4] - f[i, 4]) < 7
            and (f[i - 1, 3] < 12 or f[i - 1, 3] > 244)
        ):
            continue
        candidates.append((a[i], int(i)))
    # Include fades that pass through a sustained near-black or near-white frame.
    blanks = ((f[:, 3] < 8) | (f[:, 3] > 247)) & (f[:, 4] < 10)
    starts = np.nonzero(np.diff(np.r_[False, blanks, False].astype(int)) == 1)[0]
    ends = np.nonzero(np.diff(np.r_[False, blanks, False].astype(int)) == -1)[0]
    for lo, hi in zip(starts, ends):
        if lo and hi < n and hi - lo >= 3:
            candidates.append((base + 0.2, int(hi)))
    keep = np.ones(n, bool)
    keep[:minlen] = False
    keep[max(0, n - minlen + 1) :] = False
    cuts = []
    for _, i in sorted(candidates, reverse=True):
        if keep[i]:
            cuts.append(i)
            keep[max(0, i - minlen + 1) : i + minlen] = False
    return [0, *sorted(cuts), n]


def scan(c, level, check, progress, force=False):
    path = Path(c.path)
    st = path.stat()
    key = hashlib.sha256(
        str((VERSION, c.path, st.st_size, st.st_mtime_ns, c.start, c.end, c.rate, level)).encode()
    ).hexdigest()
    folder = CACHE / "studio" / "cuts"
    folder.mkdir(exist_ok=True, parents=True)
    db = folder / (key + ".json")
    if not force and db.is_file():
        try:
            rows = [(a, b, base64.b64decode(img)) for a, b, img in json.loads(db.read_text("ascii"))]
            if rows and rows[0][0] == c.start and all(a < b and img for a, b, img in rows):
                progress(1, "读取分镜缓存")
                return rows
        except Exception:
            logging.warning("Ignoring invalid scene cache")
    codec = info(c.path)[0]["codec_name"]
    hw = codec if codec in ["hevc", "h264", "av1", "vp9"] else None
    try:
        f, thumbs = _read(c, hw, check, progress)
    except Cancelled:
        raise
    except Exception:
        if not hw:
            raise
        logging.exception("NVDEC unavailable, retrying on CPU")
        f, thumbs = _read(c, None, check, progress)
    check()
    if len(f) < c.count - max(4, round(c.fps)) and hw:
        f, thumbs = _read(c, None, check, progress)
    if len(f) < c.count - max(4, round(c.fps)):
        raise ValueError(f"片源提前结束，扫描 {len(f)} / {c.count} 帧。请确认出点或视频轨时长。")
    cuts = boundaries(f, c.fps, level)
    rows = []
    for a, b in zip(cuts, cuts[1:]):
        check()
        # Aim near 40%, favor clear and well-exposed frames over transitions.
        target = a + 0.4 * (b - a)
        choices = [j for j in range(a, b) if j in thumbs]
        idx = (
            min(
                choices,
                key=lambda j: (
                    abs(j - target) / max(1, b - a) * 44
                    + min(f[j, 0], 45) * 0.36
                    - max(0, min(48, f[j, 4])) * 0.4
                ),
            )
            if choices
            else max(0, a - a % 4)
        )
        rows.append((a + c.start, b + c.start, thumbs[idx]))
    check()
    tmp = db.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(
            json.dumps([(a, b, base64.b64encode(im).decode("ascii")) for a, b, im in rows]), "ascii"
        )
        tmp.replace(db)
    except OSError:
        logging.exception("Cannot write shot cache")
    finally:
        tmp.unlink(missing_ok=True)
    progress(1, "分镜完成")
    return rows
