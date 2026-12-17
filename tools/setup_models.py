"""Fetch only the selected runtime dependencies, with pinned revisions and SHA-256."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

BASE = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("MATTE_STUDIO_HOME") or BASE / "data").resolve()
SOURCES = {
    "tas": (
        "NevermindNilas/TheAnimeScripter",
        "1c61353417b01935c641b47ee4fe99f698ee5ae6",
        ["src/segment/birefnet_arch"],
    ),
    "sam": ("facebookresearch/sam2", "2b90b9f5ceec907a1c18123530e92e794ad901a4", ["sam2"]),
    "sammie": (
        "Zarxrax/Sammie-Roto-2",
        "307e6df1be14a09c734d41df85cde4ca5d703278",
        ["videomama", "checkpoints/videomama"],
    ),
}
VM = "src/sammie/checkpoints/videomama/"
FILES = {
    "weights/BiRefNet-Real_Anime_lite_v1.pth": (
        "https://huggingface.co/Zarxrax/BiRefNet-Real_Anime/resolve/0941b42b19a476116c4c9de3afe7aac7d35bcc19/BiRefNet-Real_Anime_lite_v1.pth",
        "b74490ca173bbdc1ee29b671fe5af4e9129b29e79e31d801ea9f1708988bdb8c",
    ),
    "weights/sam2.1_anime_v1.pt": (
        "https://huggingface.co/Zarxrax/SAM2Anime/resolve/23cd2dae74d161be3c920245d716c84ec33a8976/sam2.1_anime_v1.pt",
        "2e9802ca30ed412ce0816340c2fa5ecde71efb23fc9ca30f1b4662cfcf8a3a5b",
    ),
    "weights/anime-manga-big-lama.pt": (
        "https://github.com/Sanster/models/releases/download/AnimeMangaInpainting/anime-manga-big-lama.pt",
        "479d3afdcb7ed2fd944ed4ebcc39ca45b33491f0f2e43eb1000bd623cfb41823",
    ),
    "weights/identity/person_detect_v1.3_s_model.onnx": (
        "https://huggingface.co/deepghs/anime_person_detection/resolve/e39c744c22432ad01f91dd254fe2b02c8d878b8c/person_detect_v1.3_s/model.onnx",
        "6da88929438cd442e31e45ff4f934dd2d7eb9cf7a423c22885d650ee52550f90",
    ),
    "weights/identity/head_detect_v2.0_s_model.onnx": (
        "https://huggingface.co/deepghs/anime_head_detection/resolve/06604feee81983792a57c21081e539c0ae229833/head_detect_v2.0_s/model.onnx",
        "6679f9b71192298bbf174d82e9e5581c3237b0c3dc67deace7cdbf686b070a00",
    ),
    "weights/identity/ccip-caformer-24-randaug-pruned_model_feat.onnx": (
        "https://huggingface.co/deepghs/ccip_onnx/resolve/eb2acdd29af1703388d3d0c04221add322bc9110/ccip-caformer-24-randaug-pruned/model_feat.onnx",
        "4ea118d16496274f4f6e08d3afc768cc592389e8f7f32f8732ce2215c228ac5f",
    ),
    VM + "unet/diffusion_pytorch_model.safetensors": (
        "https://huggingface.co/SammyLim/VideoMaMa/resolve/e289a7acc8403c4fbe4dea2a1de5a9749ebc9bf5/unet/diffusion_pytorch_model.safetensors",
        "f2442bf16ededad25c1c272ae7535b6411c43cee5c27b012bb6f7fda72d07b8c",
    ),
    VM + "vae/diffusion_pytorch_model.fp16.safetensors": (
        "https://huggingface.co/stabilityai/stable-video-diffusion-img2vid-xt/resolve/9e43909513c6714f1bc78bcb44d96e733cd242aa/vae/diffusion_pytorch_model.fp16.safetensors",
        "af602cd0eb4ad6086ec94fbf1438dfb1be5ec9ac03fd0215640854e90d6463a3",
    ),
}


def fetch_source(name, check):
    repo, rev, dirs = SOURCES[name]
    dest = DATA / "src" / name

    def git(*args):
        return subprocess.check_output(["git", "-C", str(dest), *args], text=True).strip()

    if not check and not dest.exists():
        dest.mkdir(parents=True)
        git("init", "-q")
        git("remote", "add", "origin", "https://github.com/" + repo + ".git")
    if not (dest / ".git").is_dir():
        raise RuntimeError(f"Missing Git checkout or unmanaged directory: {dest}")
    if not check and not (dest / ".git" / "index").is_file():
        if git("remote", "get-url", "origin") != "https://github.com/" + repo + ".git":
            raise RuntimeError(f"Unexpected remote for {name}")
        git("sparse-checkout", "set", "--cone", *dirs)
        git("fetch", "--depth=1", "--filter=blob:none", "origin", rev)
        git("checkout", "--detach", rev)
    if git("rev-parse", "HEAD") != rev or not all((dest / d).is_dir() for d in dirs):
        raise RuntimeError(f"Inspect {dest} and move it aside before retrying.")
    print("OK", repo, rev[:10], flush=True)


def sha(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def fetch_weight(rel, check):
    path = DATA / rel
    url, expected = FILES[rel]
    if not path.is_file():
        if check:
            raise FileNotFoundError(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".part")
        print("Downloading", rel, flush=True)
        subprocess.run(
            [
                "curl.exe",
                "-fL",
                "--retry",
                "3",
                "--progress-bar",
                "--continue-at",
                "-",
                "--output",
                str(temp),
                url,
            ],
            check=True,
        )
        if sha(temp) != expected:
            raise ValueError(f"SHA-256 mismatch. Remove {temp} before retrying.")
        temp.rename(path)
    elif sha(path) != expected:
        raise ValueError(f"Unexpected contents at {path}. Move that file aside and retry.")
    print("OK", rel, flush=True)


def main():
    parse = argparse.ArgumentParser(description=__doc__)
    parse.add_argument(
        "--refine", action="store_true", help="Include optional VideoMaMa and SVD assets (~6.3 GB)"
    )
    parse.add_argument(
        "--check", action="store_true", help="Check existing files offline without downloading"
    )
    args = parse.parse_args()
    print("Local runtime:", DATA, flush=True)
    for name in SOURCES:
        if name != "sammie" or args.refine:
            fetch_source(name, args.check)
    for rel in FILES:
        if not rel.startswith(VM) or args.refine:
            fetch_weight(rel, args.check)
    for tool in ["ffmpeg", "ffprobe"]:
        if not shutil.which(tool) and not (BASE / "bin" / (tool + ".exe")).is_file():
            raise FileNotFoundError(f"Install {tool} on PATH or put it in {BASE / 'bin'}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.exit(str(e))
