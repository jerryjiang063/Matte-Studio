import json, re, subprocess as sp, tempfile, math, shutil, os
from pathlib import Path
from fractions import Fraction
from dataclasses import dataclass, field
from contextlib import contextmanager
from localenv import FF, PROBE, TEMP, HIDDEN, EXPORTS
import cv2 as cv
import numpy as np

EXT = {".mov", ".mp4", ".m4v", ".mkv", ".avi", ".webm", ".m2ts", ".ts", ".mpg", ".flv", ".mts", ".wmv"}
MODES = ["BiRefNet", "SAM2Anime", "VideoMaMa"]


@dataclass
class Clip:
    path: str
    w: int
    h: int
    rate: str
    frames: int
    end: int
    start: int = 0
    mode: int = 0
    manual: bool = True
    hints: list = field(default_factory=list)
    feather: int = 0
    adjust: int = 0
    png: bool = False
    status: str = "待处理"
    result: str = ""
    message: str = ""
    checked: bool = True
    thumb: bytes = field(default=b"", repr=False)
    lo: int = 0
    hi: int = 0
    plate: str = ""
    mark: list = field(default_factory=list)
    ticket: str = ""
    anchor: int = -1
    match: int = 0

    @property
    def prompt(self):
        return self.anchor if self.guided and self.start <= self.anchor < self.end else self.start

    @property
    def previewStart(self):
        return max(self.start, min(self.prompt - 12, self.end - 32))

    @property
    def available(self):
        return bool(self.result and self.status in ("完成", "缺少序列"))

    @property
    def fps(self):
        return float(Fraction(self.rate))

    @property
    def count(self):
        return self.end - self.start

    @property
    def guided(self):
        return self.mode == 1 or self.mode == 2 and self.manual

    @property
    def box(self):
        return next((h[1:] for h in reversed(self.hints) if h[0] == 2), None)

    @property
    def points(self):
        return [h for h in self.hints if h[0] != 2]

    @property
    def missing(self):
        return self.guided and not any(h[0] > 0 for h in self.hints)

    def proxy(self, limit=1152):
        scale = min(1, limit / self.w, 720 / self.h)
        return max(1, round(self.w * scale)), max(1, round(self.h * scale))


def info(path):
    r = sp.run(
        [
            PROBE,
            "-v",
            "error",
            "-select_streams",
            "V:0",
            "-show_entries",
            "stream=width,height,avg_frame_rate,r_frame_rate,duration,nb_frames,codec_name,pix_fmt,profile:stream_side_data=rotation:format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        creationflags=HIDDEN,
        timeout=25,
    )
    if r.returncode:
        raise ValueError("无法读取视频，文件可能损坏或不可访问。")
    data = json.loads(r.stdout)
    if not data["streams"]:
        raise ValueError("没有视频轨道。")
    return data["streams"][0], data.get("format", {})


def probe(path):
    s, f = info(path)
    w, h = s["width"], s["height"]
    if any(abs(a.get("rotation", 0)) % 180 == 90 for a in s.get("side_data_list", [])):
        w, h = h, w

    def rate(x):
        try:
            return Fraction(x)
        except Exception:
            return Fraction(0)

    fps = rate(s.get("avg_frame_rate")) or rate(s.get("r_frame_rate"))
    if not 0 < fps <= 500:
        raise ValueError("片源帧率无效。")
    fps = fps.limit_denominator(100000)
    n = int(s.get("nb_frames") or 0)
    if not n:
        n = round(float(s.get("duration") or f.get("duration") or 0) * fps)
    if n < 1:
        raise ValueError("无法读取时长，请先将片源转成常规视频。")
    return Clip(str(path), w, h, str(fps), n, n)


class EndOfClip(Exception):
    pass


class Cancelled(Exception):
    pass


@contextmanager
def frames(clip, start, count, size=None, output=False):
    """Read a bounded raw pipe. Source runs on the same CFR timeline as preview."""
    w, h = size or (clip.w, clip.h)
    at = start - clip.start if output else start
    if at < 0:
        raise ValueError("预览帧不在导出范围内。")
    t = max(0, (at - 0.15) / clip.fps)
    fmt = "rgba" if output else "rgb24"
    chain = f"fps={clip.rate}:round=near,scale={w}:{h}:flags=bicubic:out_range=full"
    cmd = [
        FF,
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "4",
        "-ss",
        f"{t:.9f}",
        "-i",
        clip.result if output else clip.path,
        "-map",
        "0:V:0",
        "-an",
        "-sn",
        "-dn",
        "-filter_threads",
        "3",
        "-vf",
        chain,
        "-frames:v",
        str(count),
        "-pix_fmt",
        fmt,
        "-f",
        "rawvideo",
        "-",
    ]
    with tempfile.TemporaryFile(dir=TEMP) as err:
        p = sp.Popen(cmd, stdout=sp.PIPE, stderr=err, creationflags=HIDDEN)
        ch = 4 if output else 3

        def read():
            frame = np.empty((h, w, ch), "u1")
            n = p.stdout.readinto(frame)
            if n == 0:
                if p.wait() != 0:
                    err.seek(0)
                    raise RuntimeError("解码失败 " + err.read().decode("utf8", "replace")[-400:])
                raise EndOfClip()
            if n != frame.nbytes:
                raise ValueError("片源存在不完整的视频帧。")
            return frame

        try:
            yield read
        finally:
            if p.poll() is None:
                p.terminate()
            p.stdout.close()
            p.wait()


class Output:
    def __init__(self, clip, folder):
        self.clip = clip
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(clip.path).stem).strip(" .")[:65] or "clip"
        self.name = f"{base}_{MODES[clip.mode]}_{clip.start:06d}"
        self.tmp = Path(tempfile.mkdtemp(prefix=".render-", dir=self.folder))
        self.file = self.tmp / (self.name + ".mov")
        self.err = None
        self.proc = None
        self.count = 0

    def __enter__(self):
        try:
            c = self.clip
            if c.png:
                (self.tmp / "PNG").mkdir()
            self.err = tempfile.TemporaryFile(dir=TEMP)
            self.proc = sp.Popen(
                [
                    FF,
                    "-v",
                    "error",
                    "-nostdin",
                    "-n",
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgba",
                    "-s",
                    f"{c.w}x{c.h}",
                    "-r",
                    c.rate,
                    "-i",
                    "-",
                    "-an",
                    "-filter_threads",
                    "3",
                    "-vf",
                    "scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuva444p10le",
                    "-c:v",
                    "prores_ks",
                    "-profile:v",
                    "4444",
                    "-alpha_bits",
                    "16",
                    "-threads",
                    "5",
                    "-colorspace",
                    "bt709",
                    "-color_primaries",
                    "bt709",
                    "-color_trc",
                    "bt709",
                    "-vendor",
                    "apl0",
                    str(self.file),
                ],
                stdin=sp.PIPE,
                stderr=self.err,
                creationflags=HIDDEN,
            )
            return self
        except BaseException:
            self.cleanup()
            raise

    def error(self):
        self.err.seek(0)
        return RuntimeError(
            "导出失败，请检查空间与 FFmpeg。" + self.err.read().decode("utf8", "replace")[-400:]
        )

    def push(self, rgb, a):
        if self.count % 48 == 0 and shutil.disk_usage(self.tmp).free < 256 * 1024**2:
            raise OSError("目标盘剩余不足 256 MB，已停止导出。")
        z = cv.cvtColor(rgb, cv.COLOR_RGB2RGBA)
        z[:, :, 3] = a
        try:
            self.proc.stdin.write(z.data)
        except (BrokenPipeError, OSError):
            raise self.error()
        if self.clip.png:
            ok, b = cv.imencode(
                ".png", cv.cvtColor(z, cv.COLOR_RGBA2BGRA), [cv.IMWRITE_PNG_COMPRESSION, 1]
            )
            if not ok:
                raise OSError("PNG 编码失败。")
            b.tofile(self.tmp / "PNG" / f"{self.count:07d}.png")
        self.count += 1

    def finish(self):
        if not self.count:
            raise ValueError("选定范围没有可导出帧。")
        self.proc.stdin.close()
        if self.proc.wait() != 0:
            raise self.error()
        s, _ = info(self.file)
        if not (
            s["codec_name"] == "prores"
            and s["profile"] == "4444"
            and s["pix_fmt"].startswith("yuva")
            and int(s["nb_frames"]) == self.count
            and (s["width"], s["height"]) == (self.clip.w, self.clip.h)
            and Fraction(s["avg_frame_rate"]) == Fraction(self.clip.rate)
        ):
            raise RuntimeError("输出文件帧数、帧率或 Alpha 检查失败。")
        for i in range(1, 10000):
            dest = self.folder / (self.name + (f"_{i:02d}" if i > 1 else ""))
            if dest.exists():
                continue
            if self.clip.ticket:
                from project_store import commit_intent

                commit_intent(self.clip, self.file, dest / self.file.name, self.count)
            try:
                self.tmp.rename(dest)
            except FileExistsError:
                continue
            self.tmp = None
            return str(dest / self.file.name)
        raise OSError("同名任务过多，请更换目录。")

    def cleanup(self):
        if self.proc:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()
            try:
                self.proc.stdin.close()
            except OSError:
                pass
        if self.err:
            self.err.close()
        if self.tmp and self.tmp.parent == self.folder and self.tmp.name.startswith(".render-"):
            shutil.rmtree(self.tmp, ignore_errors=True)

    def __exit__(self, *args):
        self.cleanup()
