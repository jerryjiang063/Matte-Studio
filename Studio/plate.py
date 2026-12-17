"""Background extraction. Outside the removal mask we retain the source RGB."""

import logging, hashlib, shutil, tempfile, re
from pathlib import Path
from contextlib import closing
import numpy as np
import cv2 as cv
import torch
from localenv import ROOT
from mediaio import frames, EndOfClip
from engine import gpu, Feed, segment, trim


def frame_at(c, i, result=False):
    with frames(c, i, 1, output=result) as read:
        return read()


def samples(c, target, indices, check, progress):
    if c.available and Path(c.result).is_file():
        for j, i in enumerate(indices):
            check()
            progress(0.55 * j / len(indices), "读取已导出的 Alpha")
            yield i, frame_at(c, i), frame_at(c, i, True)[:, :, 3]
        return
    progress(0.01, "正在载入人物模型")
    net = gpu.use(int(c.guided))
    if not c.guided:
        for j, i in enumerate(indices):
            check()
            progress(0.55 * j / len(indices), "提取邻帧人物蒙版")
            feed = Feed(c, 1, lambda: frame_at(c, i), check)
            with closing(segment(c, 1, net, feed)) as gen:
                rgb, a = next(gen)
            yield i, rgb, trim(a, c)
    else:
        n = max(indices) - c.start + 1
        with frames(c, c.start, n) as read:
            feed = Feed(c, n, read, check)
            with closing(segment(c, n, net, feed)) as gen:
                try:
                    for j, (rgb, a) in enumerate(gen):
                        if j % 4 == 0:
                            progress(0.55 * j / n, f"追踪所选人物  {j + 1} / {n}")
                        if j + c.start in indices:
                            yield j + c.start, rgb, trim(a, c)
                except EndOfClip:
                    pass


def expanded(a, margin=1):
    area = cv.countNonZero(cv.inRange(a, 22, 255)) / a.size
    # SAM's hard silhouettes can miss fine hair. Allow padding for inpainting
    # while leaving the exported inverse alpha untouched.
    fraction = [0.004, min(0.032, 0.007 + 0.065 * area), 0.045][margin]
    r = min(100, max(2, round(min(a.shape) * fraction)))
    return cv.dilate(
        cv.inRange(a, 22, 255), cv.getStructuringElement(cv.MORPH_ELLIPSE, (r * 2 + 1, r * 2 + 1))
    )


def align(base, other, mask, exclude):
    # Match only background pixels. Reject camera motion or cuts we cannot align.
    h, w = base.shape[:2]
    scale = min(1.0, 560 / max(w, h))
    shape = (round(w * scale), round(h * scale))
    b = cv.resize(base, shape, interpolation=cv.INTER_AREA)
    v = cv.resize(other, shape, interpolation=cv.INTER_AREA)
    m = cv.resize(mask, shape, interpolation=cv.INTER_NEAREST)
    e = cv.resize(exclude, shape, interpolation=cv.INTER_NEAREST)

    def err(rgb, missing):
        valid = (m == 0) & (missing == 0)
        if valid.mean() < 0.06:
            return 1.0e6
        d = cv.absdiff(rgb, b).max(axis=2)[valid]
        return float(np.percentile(d, 85))

    best = err(v, e)
    matrix = None
    if best > 6:
        a = cv.cvtColor(b, cv.COLOR_RGB2GRAY)
        x = cv.cvtColor(v, cv.COLOR_RGB2GRAY)
        p = cv.goodFeaturesToTrack(a, 350, 0.012, 5, mask=cv.bitwise_not(m))
        if p is not None and len(p) > 12:
            q, ok, _ = cv.calcOpticalFlowPyrLK(a, x, p, None)
            good = ok.reshape(-1).astype(bool)
            if good.sum() >= 12:
                mat, support = cv.estimateAffinePartial2D(q[good], p[good], ransacReprojThreshold=1.5)
                if mat is not None and support.sum() >= 10 and 0.82 < np.linalg.det(mat[:, :2]) < 1.22:
                    score = err(
                        cv.warpAffine(v, mat, shape), cv.warpAffine(e, mat, shape, borderValue=255)
                    )
                    if score + 1 < best:
                        best = score
                        matrix = mat
    if best > 16:
        return None
    if matrix is not None:
        matrix[:, 2] /= [shape[0] / w, shape[1] / h]
        other = cv.warpAffine(other, matrix, (w, h), flags=cv.INTER_LINEAR)
        exclude = cv.warpAffine(exclude, matrix, (w, h), borderValue=255)
    return other, exclude


def fill(rgb, mask):
    if not cv.countNonZero(mask):
        return rgb
    gpu.clear()
    path = ROOT / "weights/anime-manga-big-lama.pt"
    with path.open("rb") as f:
        if (
            hashlib.file_digest(f, "sha256").hexdigest()
            != "479d3afdcb7ed2fd944ed4ebcc39ca45b33491f0f2e43eb1000bd623cfb41823"
        ):
            raise ValueError("Anime LaMa 权重校验失败。")
    model = torch.jit.load(str(path), map_location="cuda").eval()
    h, w = mask.shape
    limit = 768 if cv.countNonZero(mask) > mask.size * 0.22 else 1280
    scale = min(1.0, limit / max(h, w))
    dims = tuple(max(8, round(x * scale / 8) * 8) for x in (w, h))
    x = cv.resize(rgb, dims, interpolation=cv.INTER_AREA)
    m = cv.resize(mask, dims, interpolation=cv.INTER_AREA)
    x = torch.from_numpy(x).permute(2, 0, 1)[None].cuda().float() / 255
    m = torch.from_numpy(m > 0)[None, None].cuda().float()
    res = model(x, m)[0].permute(1, 2, 0).clamp(0, 1).mul(255).round().byte().cpu().numpy()
    raw = cv.resize(res, (w, h), interpolation=cv.INTER_CUBIC)
    return np.where(mask[:, :, None] > 0, raw, rgb)


def save_pair(folder, c, i, bg, rgba, check):
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    prefix = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(c.path).stem).strip(" .")[:70]
    name = f"{prefix}_BG_{i:07d}"
    tmp = Path(tempfile.mkdtemp(prefix=".plate-", dir=folder))
    try:
        for file, arr, conv in [
            ("背景.png", bg, cv.COLOR_RGB2BGR),
            ("背景_透明留空.png", rgba, cv.COLOR_RGBA2BGRA),
        ]:
            check()
            if arr is None:
                continue
            ok, data = cv.imencode(".png", cv.cvtColor(arr, conv), [cv.IMWRITE_PNG_COMPRESSION, 3])
            if not ok:
                raise IOError("背景 PNG 写入失败。")
            data.tofile(tmp / file)
        check()
        for version in range(1, 10000):
            dest = folder / (name if version == 1 else name + f"_{version:02d}")
            try:
                tmp.rename(dest)
            except FileExistsError:
                continue
            tmp = None
            return str(dest / ("背景.png" if bg is not None else "背景_透明留空.png"))
        raise OSError("同名背景过多，请更换输出目录。")
    finally:
        if tmp and tmp.parent == folder and tmp.name.startswith(".plate-"):
            shutil.rmtree(tmp, ignore_errors=True)


@torch.inference_mode()
def extract(c, target, folder, check, progress, margin=1):
    if not c.start <= target < c.end:
        raise ValueError("请选择片段范围内的一帧。")
    if c.missing:
        raise ValueError("请先在入点框选人物。")
    offsets = [max(1, round(c.fps * t)) for t in (0.16, 0.45, 1, 2.3)]
    order = list(
        dict.fromkeys(
            [target]
            + [
                target + sign * d
                for d in offsets
                for sign in [-1, 1]
                if c.start <= target + sign * d < c.end
            ]
        )
    )
    pending = {}
    for i, rgb, a in samples(c, target, order, check, progress):
        # Keep only the target RGB and masks. Decode donors again as needed.
        if i == target:
            source, alpha = rgb, a
        pending[i] = a
    if target not in pending:
        raise ValueError("找不到当前帧，请将时间轴向前移动。")
    mask = expanded(alpha, margin)
    hole = mask.copy()
    bg = source.copy()
    total = cv.countNonZero(mask)
    if total > mask.size * 0.985:
        mask = expanded(alpha, 0)
        hole = mask.copy()
        total = cv.countNonZero(mask)
    for j, i in enumerate(order[1:]):
        check()
        if i not in pending or not cv.countNonZero(hole):
            continue
        progress(0.57 + 0.2 * j / len(order), "对齐同一镜头的可见背景")
        donor = frame_at(c, i)
        result = align(source, donor, mask, expanded(pending[i], margin))
        if result is None:
            continue
        donor, exclude = result
        valid = (hole > 0) & (exclude == 0)
        bg[valid] = donor[valid]
        hole[valid] = 0
    check()
    left = cv.countNonZero(hole)
    progress(0.8, "Anime LaMa 修补遮挡区域")
    insufficient = left > mask.size * 0.985
    if insufficient:
        bg[hole > 0] = 0
    else:
        bg = fill(bg, hole)
    check()
    progress(0.96, "保存两张背景图")
    rgba = cv.cvtColor(source, cv.COLOR_RGB2RGBA)
    rgba[:, :, 3] = 255 - alpha
    file = save_pair(folder, c, target, None if insufficient else bg, rgba, check)
    if insufficient:
        return (
            file,
            cv.resize(rgba, c.proxy(), interpolation=cv.INTER_AREA),
            "可见背景太少，仅保存了透明留空图",
        )
    note = (
        f"邻帧覆盖 {(total - left) * 100 / total:.0f}% 的移除区域，余下由模型补全"
        if total
        else "没有检测到人物，保留原图"
    )
    return file, cv.resize(bg, c.proxy(), interpolation=cv.INTER_AREA), note
