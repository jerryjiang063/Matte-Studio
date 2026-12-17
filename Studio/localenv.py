"""Local mount points. Import before Qt or a model library."""

import sys, os, shutil, subprocess, logging, traceback
from pathlib import Path

APP = Path(__file__).resolve().parent
BASE = APP.parent
ROOT = Path(os.environ.get("MATTE_STUDIO_HOME") or BASE / "data").expanduser().resolve()
CACHE = ROOT / "cache"
TEMP = ROOT / "temp" / "studio"
EXPORTS = ROOT / "Exports"
for p in [TEMP, EXPORTS, CACHE / "studio", ROOT / "logs"]:
    p.mkdir(exist_ok=True, parents=True)
for key, loc in {
    "TMP": TEMP,
    "TEMP": TEMP,
    "TMPDIR": TEMP,
    "HF_HOME": CACHE / "hf",
    "HF_HUB_CACHE": CACHE / "hf/hub",
    "HF_XET_CACHE": CACHE / "hf/xet",
    "HUGGINGFACE_HUB_CACHE": CACHE / "hf/hub",
    "TORCH_HOME": CACHE / "torch",
    "CUDA_CACHE_PATH": CACHE / "cuda",
    "TORCH_EXTENSIONS_DIR": CACHE / "extensions",
    "TORCHINDUCTOR_CACHE_DIR": CACHE / "inductor",
    "TRITON_CACHE_DIR": CACHE / "triton",
    "XDG_CACHE_HOME": CACHE,
    "MPLCONFIGDIR": CACHE / "mpl",
    "U2NET_HOME": ROOT / "weights",
    "PYTHONPYCACHEPREFIX": CACHE / "studio/pyc",
    "QT_SHADER_CACHE_PATH": CACHE / "studio/shaders",
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
}.items():
    os.environ[key] = str(loc)
os.environ.pop("TRANSFORMERS_CACHE", None)
sys.dont_write_bytecode = True
sys.path[:0] = list(
    map(str, [ROOT / "src/sam", ROOT / "src/tas/src/segment", ROOT / "src/sammie/videomama"])
)
logging.basicConfig(
    filename=ROOT / "logs/studio.log",
    encoding="utf-8",
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
if sys.stderr is None:
    sys.stderr = open(ROOT / "logs/studio-stderr.log", "a", encoding="utf8", buffering=1)
if sys.stdout is None:
    sys.stdout = sys.stderr


def binary(name):
    found = shutil.which(name)
    if found:
        return str(Path(found).resolve())
    candidate = BASE / "bin" / (name + ".exe")
    if candidate.is_file():
        return str(candidate)
    raise RuntimeError("未找到 " + name + "，请检查 FFmpeg 安装。")


FF = binary("ffmpeg")
PROBE = binary("ffprobe")
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
