"""查环境：卡字要用到的程序和 Python 包在不在，缺了怎么装。只检查，不安装。

用法：python tools/doctor.py
"""
import importlib.util, platform, shutil, subprocess, sys

ok, miss, opt = [], [], []


def check(name, good, fix):
    (ok if good else miss).append((name, fix))


mac_arm = sys.platform == "darwin" and platform.machine() == "arm64"
win = sys.platform == "win32"
check("Python 3.10 以上", sys.version_info >= (3, 10), "装一个新的 Python，比如 https://www.python.org 或 uv")
for b, fix in [("ffmpeg", "Mac: brew install ffmpeg；Windows: winget install ffmpeg"),
               ("node", "装 Node.js 20 以上：https://nodejs.org"), ("npx", "和 Node.js 一起装")]:
    check(b, shutil.which(b) is not None, fix)
# ffprobe 只是可选的媒体信息查询，本项目的工具链不用它
if shutil.which("ffprobe") is None:
    opt.append(("ffprobe", "查询媒体信息（本项目用不到）", "和 ffmpeg 一起装"))
if shutil.which("node"):
    v = subprocess.run(["node", "-v"], capture_output=True, text=True).stdout.strip()
    check(f"Node.js 版本 {v}", v.startswith("v") and int(v[1:].split(".")[0]) >= 20, "升级到 Node.js 20 以上")
pkgs = {"numpy": "numpy", "soundfile": "soundfile", "scipy": "scipy", "librosa": "librosa", "pyloudnorm": "pyloudnorm"}
if mac_arm:
    pkgs.update({"mlx_audio": "mlx-audio", "mlx_whisper": "mlx-whisper"})
if win:
    # Windows 走 mlx_compat.py 兼容层，实际依赖 PyTorch 版引擎
    pkgs.update({"torch": "torch", "qwen_tts": "qwen-tts", "qwen_asr": "qwen-asr", "whisper": "openai-whisper"})
    try:
        import torch
        check("NVIDIA CUDA 可用", torch.cuda.is_available(), "兼容层可在 CPU 上跑，但很慢；建议 NVIDIA 显卡 + CUDA 版 torch")
    except Exception:
        pass
for mod, pip in pkgs.items():
    check(f"Python 包 {pip}", importlib.util.find_spec(mod) is not None, f"pip install {pip}")

for b, what, fix in [("dovi_tool", "出杜比视界", "brew install dovi_tool，或在 github.com/quietvoid/dovi_tool 下载"),
                     ("MP4Box", "封装杜比视界 MP4", "brew install gpac")]:
    if shutil.which(b) is None:
        opt.append((b, what, fix))
if shutil.which("ffmpeg"):
    enc = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    if "libx265" not in enc:
        opt.append(("ffmpeg 的 libx265", "HDR 编码", "换一个带 x265 的 ffmpeg（brew install ffmpeg 自带），或者用 ENC=vt"))

print(f"系统：{platform.system()} {platform.machine()}，Python {platform.python_version()}")
if win:
    print("Windows 已通过 tools/mlx_compat.py 兼容层支持，用 PyTorch 版引擎，复用本机 ComfyUI 的 Python 环境和模型。")
    print("  用法：python tools/win.py <脚本.py> <原脚本参数...>（所有 tools 脚本都这样跑）")
    print("  默认模型目录：D:\\Ai\\ComfyUI_windows_portable\\ComfyUI\\models（可用 KAIKOU_COMFY_ROOT 覆盖）")
    print("  需要：qwen-tts / qwen-asr / openai-whisper / torch(CUDA)，模型 Qwen3-TTS-12Hz-1.7B-Base、Qwen3-ForcedAligner-0.6B、whisper/large-v3.pt")
elif not mac_arm:
    print("注意：配音（voice.py）和对齐（timeline.py）只在苹果芯片 Mac（MLX）和 Windows（兼容层）实测过；别的平台按官方 PyTorch 用法。")
for n, _ in ok: print("  有  ", n)
for n, f in miss: print("  缺  ", n, "→", f)
for n, what, f in opt: print("  可选", n, f"（{what}才要）→", f)
if mac_arm:
    print("\n第一次配音和对齐会自动下载模型：Qwen3-TTS 1.7B、Qwen3-ForcedAligner 0.6B、Whisper large-v3-turbo，合计几个 GB。")
print("没有问题" if not miss else f"\n缺 {len(miss)} 项，装好再开工。")
