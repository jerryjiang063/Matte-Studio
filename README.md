# Matte Studio

[![切换到简体中文](docs/zh.svg)](README.zh-CN.md)

**Turn anime footage into transparent layers for After Effects.** Drop in an episode, find the shots that feature a character, check the proposed masks, and export the selected shots as ProRes 4444 or transparent PNG sequences.

Matte Studio runs locally on Windows with an NVIDIA GPU. The desktop interface is in Simplified Chinese. The English guide below pairs each action with its on-screen label.

![Matte Studio workspace with a shot list on the left, the viewer and timeline in the center, and matting and export settings on the right](docs/interface.png)

## Choose a workflow

| Goal | Mode | How it works |
| --- | --- | --- |
| Extract everyone | **BiRefNet** · 自动 | Predicts a foreground matte for each frame. No prompt needed. |
| Isolate one character | **SAM2Anime** · 选人 | Draw a box on a clear frame. Tracking runs forward and backward through the shot. |
| Refine edges over time | **VideoMaMa** · 精修 | Uses either of the above as a guide. Optional download. Use a short preview to judge the refined result. |
| Remove the character from a still | **导出背景 PNG** | Reuses visible background from nearby frames and fills gaps with Anime LaMa. Also saves a version with a transparent hole. Hidden details are estimates. |

## Install on Windows

Use Windows x64 with a CUDA-capable NVIDIA GPU and a compatible driver. The app has been tested on an RTX 4070 SUPER with 12 GB of VRAM. Runtime dependencies include Python 3.11, PySide6, PyTorch 2.7.1 with CUDA 12.8, and ONNX Runtime GPU.

1. Install [Git for Windows](https://git-scm.com/download/win), [uv](https://docs.astral.sh/uv/getting-started/installation/) and [FFmpeg](https://ffmpeg.org/download.html). Make sure `git`, `uv`, `curl.exe`, `ffmpeg` and `ffprobe` are on PATH. Alternatively, put both FFmpeg executables in the repository's `bin\` folder.
2. Open PowerShell in a writable folder with space for the runtime, model caches and video exports. Run the following commands.

```powershell
git clone https://github.com/jerryjiang063/Matte-Studio.git
cd Matte-Studio
.\setup.cmd
.\start.cmd
```

Setup creates a private `.venv`, installs Python dependencies, checks out the model code at pinned revisions, and verifies weight downloads with SHA-256. The default models take about **950 MB** in addition to Python, CUDA libraries and upstream source files. The first setup needs internet access. Inference runs locally after setup.

To enable **VideoMaMa**, close the app and run `.\setup.cmd --refine`. This adds about **6.3 GB** of weights. Review the [upstream terms](#model-sources) before enabling it. If a download is interrupted, rerun the same command. On later launches, use `.\start.cmd` or the optional `MatteStudio.exe` built when the Windows C# compiler is available.

## From an episode to an AE layer

1. **Import footage** with **导入视频** or drag it into the window. By default, clips of at least 60 seconds are split into shots. For shorter videos, use **自动分镜**. Correct missed or extra cuts with **此处切开** and **合并下镜**.
2. **Pick a target.** Choose **SAM2Anime**, pause on a clear frame, and draw a box around one character. Left-click to include foreground points and right-click to exclude other characters. Use **跨镜头找人** to search the same source video.
3. **Review the matches.** Inspect each proposed target, adjust the similarity threshold, and uncheck mistakes. Green marks indicate the target and red points exclude distractors. The score is a ranking signal, not a probability. Click **确认并应用** to update the queue.
4. **Check motion** with **试播** for up to 32 frames around the marked frame. Switch the viewer between checkerboard, black, white, alpha and split view. VideoMaMa's single-frame preview shows only its guide.
5. **Export** with **批量导出**. Each checked, unfinished shot gets its own silent ProRes 4444 MOV with straight alpha. Enable **同时保存透明 PNG 序列** for an additional image sequence. Output uses the source dimensions and a constant rate based on its average frame rate, in SDR BT.709. In After Effects, interpret alpha as **Straight – Unmatted** and set a PNG sequence to the source frame rate.

### Reuse a character in another episode

Open **角色库** (Character Library), select **新建角色**, and enter the series and character names. Add clear views with **从当前帧添加**, **导入图片**, or **存入角色库** in the match review. Include different expressions, outfits, lighting and camera angles. When importing several images together, use one subject per image. You can crop a new copy and disable an unsuitable original.

After splitting another episode, select the saved character and click **在本集查找**. No new box is required. The app combines enabled references and shows the closest one for each match. The first search builds a local index. Later searches reuse it. Brief appearances, occlusions and similar-looking characters can still cause missed or incorrect matches.

## Projects and storage

Edits autosave. The last project reopens on startup. **Ctrl+S** saves immediately, **Ctrl+Shift+S** saves a copy, **Ctrl+Shift+O** opens a project and **Ctrl+N** starts a new one. **I** and **O** set inclusive shot boundaries. **Space** toggles playback.

| Default location | Contents |
| --- | --- |
| `data/Projects/` | Single-file `.matte` projects with thumbnails, shot ranges, prompts, checks, model settings and export records |
| `data/CharacterLibrary/` | Shared character database with reference copies and cached features |
| `data/Exports/` | Movies, optional sequences and background stills |
| `data/cache/`, `data/src/`, `data/weights/` | Episode indexes, upstream code and model files |
| `data/logs/` | Local diagnostics |

Set `MATTE_STUDIO_HOME` to an absolute writable directory **before setup and at launch** to move the runtime data. The Python environment stays beside the source. Keep projects and the character database private. They can contain media paths, thumbnails and reference images.

Projects refer to original videos and exports by path. Use **工程 → 重新关联当前片源** to relink a moved source. Batch export skips recorded outputs even when offline. Restore the file and choose **重新检查成片**, or intentionally rerender with **导出当前视频**. Interrupted shots restart from their in-point.

## Verify the installation

```powershell
.\.venv\Scripts\python.exe tools\setup_models.py --check
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Add `--refine` to the verification command if you installed VideoMaMa. If CUDA fails, check the driver and run `.\.venv\Scripts\python.exe -c "import torch; print(torch.cuda.is_available())"`. For application errors, see `data/logs/studio.log`.

## Model sources

Model weights, upstream inference repositories, videos, personal projects and reference images are excluded from this repository. [The setup manifest](tools/setup_models.py) lists exact revisions, download URLs and checksums. Check each upstream project's terms for your intended use, especially for commercial work.

- [BiRefNet](https://github.com/ZhengPeng7/BiRefNet) via [TheAnimeScripter](https://github.com/NevermindNilas/TheAnimeScripter) and [Real Anime Lite](https://huggingface.co/Zarxrax/BiRefNet-Real_Anime)
- [SAM 2](https://github.com/facebookresearch/sam2) and [SAM2Anime](https://huggingface.co/Zarxrax/SAM2Anime)
- [Anime person detection](https://huggingface.co/deepghs/anime_person_detection), [head detection](https://huggingface.co/deepghs/anime_head_detection) and [CCIP](https://huggingface.co/deepghs/ccip_onnx)
- [Anime Manga LaMa](https://github.com/Sanster/models/releases/tag/AnimeMangaInpainting)
- Optional [VideoMaMa](https://huggingface.co/SammyLim/VideoMaMa), [SVD VAE](https://huggingface.co/stabilityai/stable-video-diffusion-img2vid-xt) and [Sammie Roto 2 pipeline and its license](https://github.com/Zarxrax/Sammie-Roto-2/blob/307e6df1be14a09c734d41df85cde4ca5d703278/videomama/License.md)
