"""Single GPU runner. The GUI serializes access, including previews."""

import gc, tempfile, time, logging
from contextlib import nullcontext, closing
from dataclasses import replace
from localenv import ROOT, TEMP
from mediaio import Output, frames, EndOfClip, Cancelled, MODES
import cv2 as cv
import numpy as np
import torch
import torch.nn.functional as F
from pathlib import Path

WEIGHTS = ROOT / "weights"
torch.set_num_threads(4)
cv.setNumThreads(3)
torch.backends.cuda.matmul.allow_tf32 = True
torch.backends.cudnn.allow_tf32 = True


class GPU:
    def __init__(self):
        self.current = None
        self.net = None

    def clear(self):
        self.current = None
        self.net = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def use(self, kind):
        if self.current == kind:
            return self.net
        self.clear()
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA 不可用，请检查 NVIDIA 驱动。")
        if kind == 0:
            from birefnet_arch.birefnet import BiRefNet

            net = BiRefNet(bb_pretrained=False)
            net.load_state_dict(
                torch.load(
                    WEIGHTS / "BiRefNet-Real_Anime_lite_v1.pth", map_location="cpu", weights_only=True
                )
            )
            net.eval().cuda()
        elif kind == 1:
            from sam2.build_sam import build_sam2_video_predictor
            import sam2.sam2_video_predictor as sv

            net = build_sam2_video_predictor(
                "configs/sam2.1/sam2.1_hiera_b+.yaml",
                str(WEIGHTS / "sam2.1_anime_v1.pt"),
                hydra_overrides_extra=["++model.fill_hole_area=0"],
            )
            net.fill_hole_area = 0
            sv.load_video_frames = lambda video_path, **kw: (
                video_path,
                video_path.clip.h,
                video_path.clip.w,
            )
            sv.tqdm = lambda items, **kw: items
        else:
            from pipeline_svd_mask_numpy import VideoInferencePipeline

            p = str(ROOT / "src/sammie/checkpoints/videomama")
            net = VideoInferencePipeline(p, p, vae_encode_chunk_size=1, attention_mode="sdpa")
        self.current = kind
        self.net = net
        return net


gpu = GPU()


class Feed:
    """SAM video predictor requests only the current image in a forward pass."""

    def __init__(self, clip, n, read, check):
        self.clip, self.n, self.read, self.check = clip, n, read, check
        self.idx = -1
        self.mean = torch.tensor([0.485, 0.456, 0.406], device="cuda").view(1, 3, 1, 1)
        self.dev = torch.tensor([0.229, 0.224, 0.225], device="cuda").view(1, 3, 1, 1)

    def __len__(self):
        return self.n

    def __getitem__(self, i):
        if self.idx != i:
            if i != self.idx + 1:
                raise RuntimeError("追踪帧不同步。")
            self.check()
            self.rgb = self.read()
            self.idx = i
            b = torch.from_numpy(self.rgb).cuda().permute(2, 0, 1).float()[None]
            if self.clip.guided:
                z = (
                    F.interpolate(b, (1024, 1024), mode="bicubic", align_corners=False, antialias=True)
                    .clamp(0, 255)
                    .round()
                    / 255
                )
            else:
                z = F.interpolate(b / 255, (1024, 1024), mode="bilinear", align_corners=False)
            self.x = ((z - self.mean) / self.dev)[0]
        return self.x


def backwards(c, check):
    # Decode bounded blocks in chronological order, present them to SAM backwards.
    stop = c.prompt + 1
    block = max(2, min(48, (160 * 1024**2) // (c.w * c.h * 3)))
    while stop > c.start:
        start = max(c.start, stop - block)
        data = []
        with frames(c, start, stop - start) as read:
            for _ in range(stop - start):
                check()
                data.append(read())
        while data:
            yield data.pop()
        stop = start


def segment(c, n, net, feed):
    offset = c.prompt - c.start
    if offset == 0:
        yield from sequential(c, n, net, feed)
        return
    # Retain binary masks only. The forward RGB pipe stays in source order.
    masks = {}
    with closing(backwards(c, feed.check)) as rev:
        back = Feed(c, offset + 1, lambda: next(rev), feed.check)
        try:
            for j, (_, a) in enumerate(sequential(c, offset + 1, net, back)):
                k = offset - j
                if 0 <= k < min(n, offset):
                    masks[k] = cv.imencode(".png", a, [cv.IMWRITE_PNG_COMPRESSION, 1])[1]
        except EndOfClip as e:
            raise RuntimeError("选人帧读取失败，请核对镜头范围。") from e
        del back
    for k in range(min(n, offset)):
        feed.check()
        yield feed.read(), cv.imdecode(masks.pop(k), cv.IMREAD_GRAYSCALE)
    if n > offset:
        yield from sequential(c, n - offset, net, Feed(c, n - offset, feed.read, feed.check))


class TrackCheck:
    # SAM may attach to a background object exactly as a character leaves the shot.
    # Compare the proposed foreground with the anchor and last accepted mask.
    def __init__(self):
        self.base = self.last = None

    def filter(self, rgb, alpha):
        stride = max(1, min(alpha.shape) // 180)
        mask = np.ascontiguousarray(alpha[::stride, ::stride])
        size = cv.countNonZero(mask)
        if size < 12:
            return alpha
        hsv = cv.cvtColor(rgb[::stride, ::stride], cv.COLOR_RGB2HSV)
        hist = cv.calcHist([hsv], [0, 1, 2], mask, [12, 4, 5], [0, 180, 0, 256, 0, 256])
        profile = np.sqrt(hist.ravel() / size)
        _, _, w, h = cv.boundingRect(mask)
        if self.last is None:
            self.base = profile
        else:
            old, area, width, height = self.last
            shrunk = size < area * 0.65 or w < width * 0.55 or h < height * 0.55
            if shrunk and profile @ old < 0.22 and profile @ self.base < 0.24:
                return np.zeros_like(alpha)
        self.last = profile, size, w, h
        return alpha


def sequential(c, n, net, feed):
    if not c.guided:
        for i in range(n):
            y = net(feed[i][None])[-1].sigmoid()
            alpha = F.interpolate(y, (c.h, c.w), mode="bilinear", align_corners=True)[0, 0]
            yield feed.rgb, (alpha.clamp(0, 1) * 255).round().byte().cpu().numpy()
        return
    if c.missing:
        raise ValueError("请先框选人物或添加一个前景点。")
    with torch.autocast("cuda", dtype=torch.bfloat16):
        state = net.init_state(feed)
        pts = np.array([p[1:] for p in c.points], np.float32) * [c.w, c.h] if c.points else None
        labels = np.array([p[0] for p in c.points], np.int32) if c.points else None
        box = np.array(c.box) * [c.w, c.h, c.w, c.h] if c.box else None
        net.add_new_points_or_box(state, frame_idx=0, obj_id=1, box=box, points=pts, labels=labels)
        keep = (
            max(net.max_obj_ptrs_in_encoder, net.num_maskmem * net.memory_temporal_stride_for_eval) + 3
        )
        guard = TrackCheck() if c.match else None
        for i, ids, score in net.propagate_in_video(state):
            if i != feed.idx:
                raise RuntimeError("模型帧号异常。")
            if i > keep:
                state["output_dict_per_obj"][0]["non_cond_frame_outputs"].pop(i - keep, None)
                state["frames_tracked_per_obj"][0].pop(i - keep, None)
            alpha = (score[0, 0] > 0).byte().cpu().numpy() * 255
            yield feed.rgb, guard.filter(feed.rgb, alpha) if guard else alpha


def trim(alpha, c):
    if c.adjust:
        r = abs(c.adjust) * 2 + 1
        kernel = cv.getStructuringElement(cv.MORPH_ELLIPSE, (r, r))
        alpha = (cv.dilate if c.adjust > 0 else cv.erode)(alpha, kernel)
    if c.feather:
        alpha = cv.GaussianBlur(alpha, (0, 0), c.feather / 2)
    return alpha


def refine(c, start, n, masks, pipe, check, progress):
    # 16 frames, four frames of shared context, matching the Benchmark.
    w, h = vm_size(c)
    buf = []
    prior = []
    seq = 0
    with frames(c, start, n) as read:
        while seq < n:
            check()
            total = min(16, n - seq)
            while len(buf) < total:
                check()
                buf.append(read())
            small = [cv.resize(z, (w, h), interpolation=cv.INTER_AREA) for z in buf]
            hints = [
                cv.imread(str(masks / f"{idx}.png"), cv.IMREAD_GRAYSCALE)
                for idx in range(seq, seq + total)
            ]
            if any(z is None for z in hints):
                raise OSError("中间蒙版读取失败。")

            def step(*args, **kwargs):
                check()

            pred = pipe.run(small, hints, seed=42, progress_callback=step)
            if len(pred) != total:
                raise RuntimeError("精修帧数不一致。")
            curr = [z[:, :, 0] for z in pred]
            for j, old in enumerate(prior):
                curr[j] = cv.addWeighted(old, (4 - j) / 5, curr[j], (j + 1) / 5, 0)
            take = total if seq + total == n else 12
            for j in range(take):
                check()
                yield buf[j], cv.resize(curr[j], (c.w, c.h), interpolation=cv.INTER_LINEAR)
            prior = curr[take:]
            buf = buf[take:]
            seq += take


def vm_size(c):
    scale = min(1024 / max(c.w, c.h), 576 / min(c.w, c.h))
    return tuple(max(64, round(x * scale / 64) * 64) for x in (c.w, c.h))


@torch.inference_mode()
def process(c, folder, kind, check, notify):
    """notify(stage, fraction, local frame index, rgb, alpha, is_final)."""
    if c.missing:
        raise ValueError("缺少人物提示。")
    if kind in ("still", "short") and c.prompt != c.start:
        c = replace(c, start=c.prompt if kind == "still" else c.previewStart)
    start = c.start
    n = {"still": 1, "short": min(c.count, 32), "export": c.count}[kind]
    first = int(c.guided)
    check()
    notify("加载 " + MODES[first], 0, 0, None, None, False)
    net = gpu.use(first)
    check()
    refine_on = c.mode == 2 and kind != "still"
    tag = "人物追踪" if c.guided else "自动分割"
    weight = 0.22 if refine_on else 1.0
    with (
        tempfile.TemporaryDirectory(dir=TEMP, prefix="matte-") if refine_on else nullcontext() as temp,
        Output(c, folder) if kind == "export" else nullcontext() as out,
    ):
        count = 0
        with frames(c, start, n) as read:
            feed = Feed(c, n, read, check)
            if c.prompt != c.start:
                notify("从标记帧向前追踪 " + str(c.prompt - c.start) + " 帧", 0, 0, None, None, False)
            source = segment(c, n, net, feed)
            try:
                for i, (rgb, a) in enumerate(source):
                    check()
                    count += 1
                    if refine_on:
                        mask = cv.resize(a, vm_size(c), interpolation=cv.INTER_NEAREST)
                        if not cv.imwrite(str(Path(temp) / f"{i}.png"), mask):
                            raise OSError("临时蒙版写入失败。")
                    else:
                        a = trim(a, c)
                        if out:
                            out.push(rgb, a)
                    notify(tag, weight * count / n, i, rgb, a, not refine_on)
            except EndOfClip:
                if not count or count < n - 2:
                    raise RuntimeError(f"片源在第 {start + count} 帧提前结束，请检查出点。")
            finally:
                source.close()
            del feed, source, net
        if refine_on:
            check()
            notify("加载 VideoMaMa", weight, 0, None, None, False)
            model = gpu.use(2)
            check()
            notify("精修首个窗口", weight, 0, None, None, False)
            for i, (rgb, a) in enumerate(refine(c, start, count, Path(temp), model, check, notify)):
                a = trim(a, c)
                if out:
                    out.push(rgb, a)
                notify("精修", weight + (1 - weight) * (i + 1) / count, i, rgb, a, True)
        check()
        if out:
            notify("校验透明通道", 1, count - 1, None, None, True)
            return out.finish(), count
        return "", count
