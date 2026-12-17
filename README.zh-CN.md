# Matte Studio

[![Switch to English](docs/en.svg)](README.md)

**把番剧视频中的角色抠成可直接用于 After Effects 的透明图层。** 拖入一整集，自动分镜，找出指定角色出现的镜头，预览确认后批量导出 ProRes 4444 或透明 PNG 序列。

Matte Studio 在 Windows 和 NVIDIA 显卡上本地运行。桌面界面使用简体中文，页面顶部的按钮可切换中英文说明。

![Matte Studio 主界面，左侧为镜头列表，中间为预览及时间轴，右侧为抠像和导出设置](docs/interface.png)

## 选择处理方式

| 目标 | 模式 | 使用方法 |
| --- | --- | --- |
| 提取画面中的所有人物 | **BiRefNet · 自动** | 逐帧生成前景蒙版，无须框选。 |
| 只抠一个角色 | **SAM2Anime · 选人** | 在清晰的一帧框选角色，向前、向后追踪整个镜头。 |
| 精修连续画面的边缘 | **VideoMaMa · 精修** | 以上述任一模式的蒙版为引导，需额外安装。建议先试播对比。 |
| 导出移除人物后的单帧背景 | **导出背景 PNG** | 优先使用邻帧中可见的背景，再用 Anime LaMa 补全遮挡区域。另存一张人物位置透明的图片。模型补全的内容是估算结果。 |

## 在 Windows 上安装

需要 64 位 Windows、支持 CUDA 的 NVIDIA 显卡和兼容驱动。实测显卡为 RTX 4070 SUPER 12 GB。运行环境包含 Python 3.11、PySide6、PyTorch 2.7.1 CUDA 12.8 版和 ONNX Runtime GPU。

1. 安装 [Git for Windows](https://git-scm.com/download/win)、[uv](https://docs.astral.sh/uv/getting-started/installation/) 和 [FFmpeg](https://ffmpeg.org/download.html)。确保能在终端直接调用 `git`、`uv`、`curl.exe`、`ffmpeg` 和 `ffprobe`。也可以把 FFmpeg 的两个可执行文件放进仓库根目录下的 `bin\` 文件夹。
2. 选择有写入权限、空间充足的目录，打开 PowerShell，执行以下命令。

```powershell
git clone https://github.com/jerryjiang063/Matte-Studio.git
cd Matte-Studio
.\setup.cmd
.\start.cmd
```

安装脚本会创建独立的 `.venv`，安装 Python 依赖，获取指定版本的模型代码，并用 SHA-256 校验权重。基础权重约 **950 MB**，Python、CUDA 运行库、上游源码、缓存及导出文件需要额外空间。首次安装需要联网，完成后可本地推理。

若要使用 **VideoMaMa**，请先阅读[上游使用条款](#模型来源)，关闭软件后执行 `.\setup.cmd --refine`，会额外下载约 **6.3 GB** 的权重。下载中断后可重新执行同一条命令。日常启动用 `.\start.cmd`，或运行安装脚本在检测到 Windows C# 编译器后生成的 `MatteStudio.exe`。

## 从整集番剧到 AE 透明图层

1. **导入与分镜**。拖入视频或点击「导入视频」。默认对至少 60 秒的视频自动分镜。短片可手动点击「自动分镜」。用「此处切开」和「合并下镜」修正漏切或误切。
2. **框选角色**。选择 SAM2Anime，停在清晰的一帧，拖框圈住单个角色。左键补充前景点，右键排除同框人物。点击「跨镜头找人」搜索当前片源。
3. **核对匹配**。查看候选镜头的目标位置，调节阈值并取消误选。绿色标记指向目标，红点排除干扰人物。相似分只用于筛选和排序。点「确认并应用」更新队列。
4. **检查动态效果**。点击「试播」查看标记帧附近最多 32 帧的结果。可切换棋盘格、纯黑、纯白、蒙版及左右对比。VideoMaMa 的单帧预览只显示引导蒙版，试播和导出才执行时序精修。
5. **导出**。点击「批量导出」，每个勾选且未完成的镜头会生成独立的无声 ProRes 4444 MOV，带直通 Alpha。勾选「同时保存透明 PNG 序列」可额外保存逐帧素材。输出保留源分辨率，按片源平均帧率生成恒定帧率视频，使用 SDR BT.709。AE 中将 Alpha 解释为「直接／无遮罩」，PNG 序列需设置为片源帧率。

### 换一集继续使用已保存的角色

打开「角色库」，点击「新建角色」，填写作品和角色名。可以「从当前帧添加」、批量「导入图片」，也可以在候选确认页点击「存入角色库」。建议挑选不同角度、表情、光线和服装的清晰参考图。批量导入时每张图尽量只包含一个角色。需要时可双击裁剪另存，停用不合适的原图。

新一集完成分镜后，打开角色库，选择已保存的角色，点击「在本集查找」，无须重新框选。工具会综合启用的参考图，在确认页显示每个候选最接近的参考图。首次搜索会建立本地索引，后续可复用。短暂出现、严重遮挡或外观相似仍可能导致漏检和误认。

## 工程与数据目录

修改会自动保存，下次启动恢复上次工程。**Ctrl+S** 立即保存，**Ctrl+Shift+S** 另存为，**Ctrl+Shift+O** 打开工程，**Ctrl+N** 新建工程。用 **I** 和 **O** 设置入出点，包含出点帧。**空格** 切换播放和暂停。

| 默认目录 | 内容 |
| --- | --- |
| `data/Projects/` | 单文件 `.matte` 工程，包含缩略图、分镜范围、人物标记、勾选状态、模型设置和导出记录 |
| `data/CharacterLibrary/` | 跨工程共享的角色库，包含参考图副本和特征缓存 |
| `data/Exports/` | 透明视频、可选 PNG 序列及背景图 |
| `data/cache/`、`data/src/`、`data/weights/` | 角色索引、上游代码和模型文件 |
| `data/logs/` | 本地运行日志 |

如需更改数据位置，请在**安装和每次启动前**将环境变量 `MATTE_STUDIO_HOME` 设为可写目录的绝对路径。Python 环境仍放在源码旁边。工程和角色库可能含有素材路径、缩略图及参考图，应妥善保管。

原视频与成片按路径引用。片源移动后，可通过「工程 → 重新关联当前片源」恢复。批量导出会跳过已有导出记录的镜头，即使成片暂时离线也不会重复处理。恢复原文件后点「重新检查成片」，需要重做时点「导出当前视频」。中断的镜头从入点重新处理。

## 安装后检查

```powershell
.\.venv\Scripts\python.exe tools\setup_models.py --check
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

若安装了 VideoMaMa，请为第一条命令追加 `--refine`。如果 CUDA 不可用，请检查显卡驱动并运行 `.\.venv\Scripts\python.exe -c "import torch; print(torch.cuda.is_available())"`。应用错误可查看 `data/logs/studio.log`。

## 模型来源

本仓库不包含模型权重、上游推理仓库、番剧视频、个人工程和参考图片。[安装清单](tools/setup_models.py) 记录了具体版本、下载地址和校验值。使用前请核对各上游项目的许可条件，尤其是涉及商业用途时。

- [BiRefNet](https://github.com/ZhengPeng7/BiRefNet)、[TheAnimeScripter 中的推理实现](https://github.com/NevermindNilas/TheAnimeScripter) 和 [Real Anime Lite 权重](https://huggingface.co/Zarxrax/BiRefNet-Real_Anime)
- [SAM 2](https://github.com/facebookresearch/sam2) 和 [SAM2Anime](https://huggingface.co/Zarxrax/SAM2Anime)
- [动漫人物检测](https://huggingface.co/deepghs/anime_person_detection)、[头部检测](https://huggingface.co/deepghs/anime_head_detection) 和 [CCIP](https://huggingface.co/deepghs/ccip_onnx)
- [Anime Manga LaMa](https://github.com/Sanster/models/releases/tag/AnimeMangaInpainting)
- 可选的 [VideoMaMa](https://huggingface.co/SammyLim/VideoMaMa)、[SVD VAE](https://huggingface.co/stabilityai/stable-video-diffusion-img2vid-xt) 和 [Sammie Roto 2 推理流程及其许可](https://github.com/Zarxrax/Sammie-Roto-2/blob/307e6df1be14a09c734d41df85cde4ca5d703278/videomama/License.md)
