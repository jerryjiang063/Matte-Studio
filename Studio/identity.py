"""Episode-wide local anime character retrieval. RGB throughout inference."""

from pathlib import Path
import hashlib, logging, tempfile, uuid, subprocess as sp, math
import cv2 as cv
import numpy as np
from localenv import ROOT, CACHE, TEMP, FF, HIDDEN
from mediaio import frames, info

MODELS = ROOT / "weights" / "identity"
VERSION = "identity1"


def unit(x):
    return x / np.maximum(1.0e-7, np.linalg.norm(x, axis=-1, keepdims=True))


def shape(c):
    scale = 576 / max(c.w, c.h)
    return tuple(max(64, round(v * scale / 32) * 32) for v in (c.w, c.h))


def detect(a, sz, threshold):
    if a.shape[0] < 10:
        a = a.T
    w, h = sz
    a = a[a[:, 4] > threshold]
    if not len(a):
        return []
    boxes = a[:, :4].copy()
    boxes[:, :2] -= boxes[:, 2:] * 0.5
    keep = cv.dnn.NMSBoxes(boxes.tolist(), a[:, 4].tolist(), threshold, 0.48)
    boxes[:, 2:] += boxes[:, :2]
    boxes = np.clip(boxes / [w, h, w, h], 0, 1)
    return [
        (boxes[j], float(a[j, 4]))
        for j in np.ravel(keep)[:12]
        if (boxes[j, 2] - boxes[j, 0]) * w > 10 and (boxes[j, 3] - boxes[j, 1]) * h > 10
    ]


def area(box):
    x, y, u, v = box
    return max(0, u - x) * max(0, v - y)


def overlap(a, b):
    return area([*np.maximum(a[:2], b[:2]), *np.minimum(a[2:], b[2:])])


def iou(a, b):
    n = overlap(a, b)
    return n / max(1.0e-8, area(a) + area(b) - n)


def pair(heads, people):
    pairs = []
    for j, (head, hq) in enumerate(heads):
        for k, (body, bq) in enumerate(people):
            cover = overlap(head, body) / area(head)
            if cover < 0.66:
                continue
            x, y, u, v = body
            dx = abs(head[0] + head[2] - x - u) / (u - x)
            dy = abs(head[1] - y) / (v - y)
            pairs.append((cover - 0.27 * dx - 0.65 * dy + 0.18 * bq, j, k))
    used = set()
    linked = {}
    for _, j, k in sorted(pairs, reverse=True):
        if j not in linked and k not in used:
            linked[j] = k
            used.add(k)
    for j, (head, hq) in enumerate(heads):
        if j in linked:
            body, bq = people[linked[j]]
            yield head, body, hq, bq
        else:
            yield head, head, hq, 0.0
    for k, (body, bq) in enumerate(people):
        if k not in used and not any(overlap(h, body) > 0.58 * area(h) for h, s in heads):
            yield body, body, 0.0, bq


def crop(im, box, margin):
    h, w = im.shape[:2]
    x, y, u, v = box
    dx = (u - x) * margin
    dy = (v - y) * margin
    a, b, d, e = np.rint(
        np.clip([x - dx, y - 0.65 * dy, u + dx, v + dy * 1.6], 0, 1) * [w, h, w, h]
    ).astype(int)
    return im[b : max(b + 1, e), a : max(a + 1, d)]


def color(im):
    # Root histogram for a small appearance cue independent of the scene.
    h, w = im.shape[:2]
    m = im[h // 8 : max(1, h * 3 // 4), w // 6 : max(1, w * 5 // 6)]
    hsv = cv.cvtColor(m, cv.COLOR_RGB2HSV)
    hist = cv.calcHist([hsv], [0, 1, 2], None, [12, 3, 4], [0, 180, 0, 256, 0, 256])
    return unit(np.sqrt(hist.ravel()))


class Models:
    def __init__(self):
        import torch
        import onnxruntime as rt

        cv.setNumThreads(3)
        if not torch.cuda.is_available():
            raise RuntimeError("当前识别需要 CUDA。")

        def load(file):
            path = MODELS / file
            if not path.is_file():
                raise ValueError("缺少识别模型 " + str(path))
            o = rt.SessionOptions()
            o.intra_op_num_threads = 2
            o.log_severity_level = 3
            s = rt.InferenceSession(
                str(path),
                o,
                providers=[
                    ("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC", "use_tf32": "1"}),
                    "CPUExecutionProvider",
                ],
            )
            if "CUDAExecutionProvider" not in s.get_providers():
                raise RuntimeError("无法启动 ONNX Runtime CUDA。")
            return s

        self.head = load("head_detect_v2.0_s_model.onnx")
        self.body = load("person_detect_v1.3_s_model.onnx")
        self.feat = load("ccip-caformer-24-randaug-pruned_model_feat.onnx")

    def embed(self, crops, check):
        out = []
        for i in range(0, len(crops), 16):
            check()
            x = cv.dnn.blobFromImages(crops[i : i + 16], 1 / 255, (384, 384))
            x -= np.array([0.48145466, 0.4578275, 0.40821073], "f")[:, None, None]
            x /= np.array([0.26862954, 0.26130258, 0.27577711], "f")[:, None, None]
            out.append(unit(self.feat.run(None, {"input": x})[0]))
        return np.concatenate(out) if out else []

    def run(self, batch, check):
        sz = batch[0][1].shape[1::-1]
        x = cv.dnn.blobFromImages([v for k, v in batch], 1 / 255, sz)
        heads = self.head.run(None, {"images": x})[0]
        bodies = self.body.run(None, {"images": x})[0]
        crops = []
        rows = []
        for (f, rgb), a, b in zip(batch, heads, bodies):
            for head, body, hq, bq in pair(detect(a, sz, 0.29), detect(b, sz, 0.29)):
                small = crop(rgb, head, 0)
                j = len(crops)
                crops.append(crop(rgb, head, 0.16 if hq else 0.025))
                if hq and bq:
                    crops.append(crop(rgb, body, 0.018))
                rows.append(([f, *head, *body, hq, bq], j, len(crops) - 1, color(small)))
        vecs = self.embed(crops, check)
        return [(pos, vecs[j], vecs[k], col) for pos, j, k, col in rows]


def decode(c, times, hw, check, progress):
    w, h = shape(c)
    start, end = min(times), max(times)
    t = max(0, (start - 0.15) / c.fps)
    cmd = [FF, "-v", "error", "-nostdin", "-threads", "5", "-ss", f"{t:.9f}"]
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
        str(end - start + 1),
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    with tempfile.TemporaryFile(dir=TEMP) as err:
        p = sp.Popen(cmd, stdout=sp.PIPE, stderr=err, creationflags=HIDDEN)
        try:
            im = np.empty((h, w, 3), "u1")
            for i in range(start, end + 1):
                check()
                n = p.stdout.readinto(im)
                if not n:
                    break
                if n != im.nbytes:
                    raise IOError("解码不完整。")
                if i in times:
                    yield i, im.copy()
            if p.wait() != 0 or i < end - 2:
                err.seek(0)
                raise IOError("识别解码中断。" + err.read().decode("utf8", "replace")[-260:])
        finally:
            if p.poll() is None:
                p.kill()
            p.stdout.close()
            p.wait()


def sample_times(items):
    ret = set()
    for _, c in items:
        steps = max(2, math.ceil(c.count / (0.82 * c.fps)))
        ret.update(
            c.start + min(c.count - 1, round((c.count - 1) * j / steps)) for j in range(steps + 1)
        )
    return sorted(ret)


def cachepath(c, times):
    stat = Path(c.path).stat()
    key = hashlib.sha256(
        repr((VERSION, c.path, stat.st_mtime_ns, stat.st_size, c.rate, times)).encode()
    ).hexdigest()
    folder = CACHE / "studio" / "characters"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (key + ".npz")


def index(items, check, progress):
    c = items[0][1]
    times = sample_times(items)
    db = cachepath(c, times)
    if db.is_file():
        try:
            progress(0.04, "读取角色索引")
            with np.load(db, allow_pickle=False) as data:
                return {key: data[key] for key in data.files}
        except Exception:
            logging.exception("bad character cache")
    progress(0.01, "载入动漫头部、人物和 CCIP 模型")
    net = Models()
    codec = info(c.path)[0]["codec_name"]

    def build(hw):
        batch = []
        rows = []
        offset = [0]
        pictures = bytearray()
        ids = []

        def flush():
            check()
            rows.extend(net.run(batch, check))
            batch.clear()
            if len(ids) % 48 == 0:
                progress(
                    0.02 + 0.91 * len(ids) / len(times),
                    f"角色索引  {len(ids)} / {len(times)} 帧  ·  {len(rows)} 处人物",
                )

        for f, rgb in decode(c, set(times), hw, check, progress):
            ids.append(f)
            pictures.extend(
                cv.imencode(".jpg", cv.cvtColor(rgb, cv.COLOR_RGB2BGR), [cv.IMWRITE_JPEG_QUALITY, 83])[
                    1
                ].tobytes()
            )
            offset.append(len(pictures))
            batch.append((f, rgb))
            if len(batch) == 12:
                flush()
        if batch:
            flush()
        if not rows:
            raise ValueError("未检测到角色，请选择人物较清楚的镜头。")
        cols = list(zip(*rows))
        return dict(
            boxes=np.asarray(cols[0], "f"),
            head=np.asarray(cols[1], "e"),
            body=np.asarray(cols[2], "e"),
            color=np.asarray(cols[3], "e"),
            frames=np.array(ids),
            offset=np.array(offset),
            jpeg=np.frombuffer(pictures, "u1"),
        )

    try:
        data = build(codec if codec in ("h264", "hevc", "av1", "vp9") else None)
    except OSError:
        logging.exception("retry with CPU decode")
        data = build(None)
    check()
    progress(0.94, "保存本集角色索引")
    tmp = db.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("wb") as file:
            np.savez(file, **data)
        tmp.replace(db)
    except OSError:
        logging.exception("could not save index")
    finally:
        tmp.unlink(missing_ok=True)
    return data


def picture(data, i):
    f = data["frames"]
    j = int(np.searchsorted(f, i))
    if j >= len(f) or f[j] != i:
        raise ValueError("索引缺少预览帧。")
    lo, hi = data["offset"][j : j + 2]
    return data["jpeg"][lo:hi].tobytes()


def reference(c, data, check):
    """Link the user's rectangle to a single head, using the exact prompt frame."""
    rect = np.array(c.box, dtype="f")
    if area(rect) < 0.0001:
        raise ValueError("选区太小，请重新框选角色。")
    f = c.prompt
    if f in data["frames"]:
        rgb = cv.imdecode(np.frombuffer(picture(data, f), "u1"), 1)[:, :, ::-1].copy()
        ix = np.flatnonzero(data["boxes"][:, 0] == f)
        choices = [
            (data["boxes"][i], *[data[name][i].astype("f") for name in ("head", "body", "color")])
            for i in ix
        ]
        net = None
    else:
        with frames(c, f, 1, shape(c)) as read:
            rgb = read()
        net = Models()
        choices = net.run([(f, rgb)], check)

    def affinity(row):
        a = np.array(row[0])
        head = a[1:5]
        body = a[5:9]
        q = overlap(head, rect) / max(0.0001, area(head))
        overlapbody = overlap(rect, body) / area(rect)
        score = max(iou(head, rect), iou(body, rect)) + 0.24 * q + 0.10 * overlapbody
        for sign, x, y in c.points:
            if head[0] <= x <= head[2] and head[1] <= y <= head[3]:
                score += 0.35 if sign else -0.6
        return score

    best = max(choices, key=affinity, default=None)
    if best is not None and affinity(best) > 0.33:
        pos, h, b, col = best
        return (h, b, col), bool(pos[9])
    # A close crop can defeat either detector. Use the manually selected area.
    manual = crop(rgb, rect, 0)
    vec = (net or Models()).embed([manual], check)[0]
    return (vec, vec, color(manual)), False


def search(items, source, check, progress, profile=None):
    import sys

    if "engine" in sys.modules:
        sys.modules["engine"].gpu.clear()
    if profile:
        source = None
    else:
        c = dict(items)[source]
    data = index(items, check, progress)
    check()
    if profile:
        from role_store import Library

        samples = Library(profile["folder"]).features(profile, check, progress)
    else:
        samples = [reference(c, data, check)]
    check()
    progress(0.98, "匹配参考角色的头部与服装特征")
    boxes = data["boxes"]
    vectors = [data[name].astype("f") for name in ("head", "body", "color")]

    def score(v, has_head=True):
        weights = [0.68, 0.24, 0.08] if has_head else [0.32, 0.63, 0.05]
        return sum(w * (x @ y) for w, x, y in zip(weights, vectors, v))

    # Keep the strongest pose and use nearby references to verify it. Averaging
    # all poses into a single vector tends to lose uncommon views and outfits.
    sims = []
    for ref, has_head in samples:
        check()
        sims.append(score(ref, has_head))
    matrix = np.stack(sims)
    nearest = np.argmax(matrix, axis=0)
    direct = np.max(matrix, axis=0)
    if len(samples) > 1:
        k = min(3, len(samples))
        corroboration = np.partition(matrix, -k, axis=0)[-k:].mean(axis=0)
        direct = 0.78 * direct + 0.22 * corroboration
    groups = []
    for i, clip in items:
        idx = np.flatnonzero((boxes[:, 0] >= clip.start) & (boxes[:, 0] < clip.end))
        if len(idx):
            groups.append((i, clip, idx))
    # One reliable example per shot, exclude weak hits from template refinement.
    support = [
        idx[direct[idx].argmax()]
        for i, clip, idx in groups
        if i != source and direct[idx].max() >= 0.78
    ]
    support = sorted(support, key=lambda k: -direct[k])[:16]
    scores = direct
    if len(support) >= 3:
        center = [unit(x[support].mean(axis=0)) for x in vectors]
        mix = 0.24 if len(samples) > 1 else 0.36
        scores = (1 - mix) * direct + mix * score(center, len(samples) > 1 or samples[0][1])
    scores = scores - 0.04 * (boxes[:, 9] == 0) - 0.012 * (boxes[:, 10] == 0)
    results = []
    for i, clip, idx in groups:
        check()
        if i == source:
            continue
        # Prefer a reliable, early frame if it is as good as the best hit.
        merit = (
            scores[idx]
            + 0.022 * boxes[idx, 10]
            + 0.014 * boxes[idx, 9]
            - 0.022 * (boxes[idx, 0] - clip.start) / clip.count
        )
        k = idx[merit.argmax()]
        row = boxes[k]
        frame = int(row[0])
        head = row[1:5]
        body = row[5:9]
        pt = (head[:2] + head[2:]) * 0.5
        hints = []
        if row[10]:
            hints.append([2, *body.tolist()])
        hints.append([1, *pt.tolist()])
        for other in idx[boxes[idx, 0] == frame]:
            if other == k or boxes[other, 9] < 0.42:
                continue
            loc = (boxes[other, 1:3] + boxes[other, 3:5]) * 0.5
            if np.linalg.norm(loc - pt) > 0.065:
                hints.append([0, *loc.tolist()])
        results.append(
            dict(
                index=i,
                refnum=int(nearest[k]),
                anchor=frame,
                score=int(np.clip(round(scores[k] * 100), 0, 99)),
                hints=hints,
                outline=body.tolist(),
                jpeg=picture(data, frame),
                onlyhead=not bool(row[10]),
            )
        )
    results.sort(key=lambda x: (-x["score"], x["index"]))
    if not profile:
        results.insert(
            0,
            dict(
                index=source,
                anchor=c.prompt,
                score=100,
                hints=c.hints,
                outline=c.box,
                jpeg=picture(data, c.prompt) if c.prompt in data["frames"] else exact(c),
                onlyhead=False,
            ),
        )
    if not results:
        raise ValueError("当前镜头里未检测到可供匹配的人物。")
    progress(1, "等待核对人物位置")
    return results


def exact(c):
    with frames(c, c.prompt, 1, shape(c)) as read:
        return cv.imencode(".jpg", cv.cvtColor(read(), cv.COLOR_RGB2BGR))[1].tobytes()
