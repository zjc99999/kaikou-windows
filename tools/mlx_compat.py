"""MLX → PyTorch 兼容层（Windows / NVIDIA 版）。

原项目（kaikou）的 voice.py 和 timeline.py 是为 Apple Silicon 的 MLX 写的。
本模块模拟它们依赖的 MLX 接口，让业务代码一行不改就能在 Windows + CUDA 上跑：

  - mlx.core.array / zeros  → 轻量包装，内部就是 numpy 数组（TTS/Whisper 入口接受 numpy）
  - mlx_audio.tts.utils.load_model → qwen_tts.Qwen3TTSModel（本地模型）
  - mlx_audio.tts.generate.generate_audio → model.generate_voice_clone（本地 24kHz）
  - mlx_audio.stt.load → qwen_asr.Qwen3ForcedAligner（本地模型）
  - mlx_whisper.transcribe → openai-whisper / faster-whisper（本地 large-v3）

所有模型路径默认指向 D:\\Ai\\ComfyUI_windows_portable\\ComfyUI\\models，离线运行。
可通过环境变量覆盖：KAIKOU_COMFY_ROOT / KAIKOU_TTS_MODEL / KAIKOU_ASR_MODEL / KAIKOU_ALIGNER / KAIKOU_WHISPER。
"""
import os
import sys
import types
from importlib.machinery import ModuleSpec
from pathlib import Path

import numpy as np


def _fake_module(name):
    """造一个带 __spec__ 的假模块：transformers 会用 find_spec 探测包名，缺 __spec__ 会抛 ValueError。"""
    mod = types.ModuleType(name)
    mod.__spec__ = ModuleSpec(name, loader=None, is_package=name in ("mlx", "mlx_audio", "mlx_whisper"))
    mod.__path__ = []  # 标记为包，允许 find_spec 找到子模块
    return mod

COMFY = Path(os.environ.get("KAIKOU_COMFY_ROOT", r"D:\Ai\ComfyUI_windows_portable\ComfyUI")).resolve()
MODELS = COMFY / "models"

# 默认模型路径（本地已有）。repo id 也接受，由 HuggingFace 缓存解析。
TTS_MODEL = os.environ.get("KAIKOU_TTS_MODEL", str(MODELS / "Qwen3-TTS" / "Qwen3-TTS-12Hz-1.7B-Base"))
ALIGNER = os.environ.get("KAIKOU_ALIGNER", str(MODELS / "Qwen3-ASR" / "Qwen3-ForcedAligner-0.6B"))
WHISPER = os.environ.get("KAIKOU_WHISPER", str(MODELS / "stt" / "whisper" / "large-v3.pt"))

# ---------------------------------------------------------------------------
# 1) mlx.core 的最小模拟：数组包装器（内部 numpy，torch 入口接受 numpy/str）
# ---------------------------------------------------------------------------
class MxArray:
    """模拟 mlx.core.array：业务代码只做 np.array(x) 与 mx.array(x) 两种转换。"""
    __slots__ = ("_a",)

    def __init__(self, a):
        self._a = np.asarray(a)

    def __array__(self, dtype=None):
        return self._a if dtype is None else self._a.astype(dtype)

    def reshape(self, *shape):
        return MxArray(self._a.reshape(*shape))

    @property
    def shape(self):
        return self._a.shape

    @property
    def dtype(self):
        return self._a.dtype

    def item(self):
        return self._a.item()

    def __repr__(self):
        return f"MxArray({self._a!r})"


def _mx_array(a, dtype=None):
    return MxArray(np.asarray(a, dtype=dtype) if dtype else a)


def _mx_zeros(*shape, dtype=np.float32):
    return MxArray(np.zeros(shape, dtype=dtype))


def _mx_logsumexp(a, axis=None, keepdims=False):
    """numpy 版稳定 logsumexp（对应 mlx.core.logsumexp，polyphone.py 用）。"""
    x = np.asarray(a)
    m = np.max(x, axis=axis, keepdims=True)
    out = m + np.log(np.sum(np.exp(x - m), axis=axis, keepdims=True))
    if not keepdims and axis is not None:
        out = np.squeeze(out, axis=axis)
    return out


mx = _fake_module("mlx.core")
mx.array = _mx_array
mx.zeros = _mx_zeros
mx.logsumexp = _mx_logsumexp
mx.float32 = np.float32
mx.float16 = np.float16
mx.int32 = np.int32
mx.int64 = np.int64

mlx_pkg = _fake_module("mlx")
mlx_pkg.core = mx
sys.modules.setdefault("mlx", mlx_pkg)
sys.modules.setdefault("mlx.core", mx)

# ---------------------------------------------------------------------------
# 2) mlx_audio.tts：Qwen3-TTS PyTorch 版
# ---------------------------------------------------------------------------
_TTS_CACHE = {}


def _load_tts(model_id=None, device=None, dtype=None):
    """加载 Qwen3-TTS。

    业务脚本传的是原项目的 HF repo id（mlx-community/...），本机没有缓存且离线，
    所以这里一律映射到本地模型目录（可用 KAIKOU_TTS_MODEL 覆盖）。
    """
    import torch
    from qwen_tts import Qwen3TTSModel

    mid = TTS_MODEL  # 忽略传入的 repo id，始终用本地模型
    key = (str(mid), str(device or "cuda:0"), str(dtype or "bfloat16"))
    if key in _TTS_CACHE:
        return _TTS_CACHE[key]
    dev = device or ("cuda:0" if torch.cuda.is_available() else "cpu")
    dt = dtype or (torch.bfloat16 if dev.startswith("cuda") else torch.float32)
    model = Qwen3TTSModel.from_pretrained(mid, device_map=dev, dtype=dt)
    # voice.py 用 model.extract_speaker_embedding（wrapper 上的属性）取声纹，传 1 维 numpy、
    # 不传 sr，且随后用 np.array(..., dtype=np.float32) 直转；CUDA 张量 / bfloat16 都转不了。
    # 注意：Qwen3-TTS 内部 create_voice_clone_prompt 调的是 core.extract_speaker_embedding
    # （core = model.model），它需要 torch 张量并能 .to()，所以绝不能动 core 上的方法。
    # 只给 wrapper 挂一个返回 float32 numpy 的 shim。
    core = model.model
    orig_extract = core.extract_speaker_embedding

    def _extract(audio, sr=24000):
        with torch.no_grad():
            emb = orig_extract(np.asarray(audio).reshape(-1), sr)
        if hasattr(emb, "detach"):
            # numpy 不支持 bfloat16，必须先 .float() 再 .numpy()
            return emb.detach().cpu().float().numpy()
        return np.asarray(emb)

    model.extract_speaker_embedding = _extract
    _TTS_CACHE[key] = model
    return model


def _generate_audio(text, model, ref_audio, ref_text, lang_code, file_prefix, verbose=False,
                    max_tokens=2048, **samp):
    """对应 mlx_audio.tts.generate.generate_audio：生成一段音频并写到 file_prefix.wav。"""
    import soundfile as sf

    # lang_code: "chinese"/"english" → Qwen3-TTS 接受 "Chinese"/"English"
    language = (lang_code or "Chinese").capitalize()
    kwargs = dict(max_new_tokens=max_tokens)
    kwargs.update(samp)
    wavs, sr = model.generate_voice_clone(
        text=text, language=language, ref_audio=str(ref_audio), ref_text=ref_text, **kwargs
    )
    p = Path(str(file_prefix) + ".wav")
    sf.write(p, np.asarray(wavs[0], dtype=np.float32), sr, subtype="PCM_16")
    return [p]


tts_utils = _fake_module("mlx_audio.tts.utils")
tts_utils.load_model = _load_tts
tts_gen = _fake_module("mlx_audio.tts.generate")
tts_gen.generate_audio = _generate_audio
tts_pkg = _fake_module("mlx_audio.tts")
tts_pkg.utils = tts_utils
tts_pkg.generate = tts_gen
mlx_audio = _fake_module("mlx_audio")
mlx_audio.tts = tts_pkg
sys.modules.setdefault("mlx_audio", mlx_audio)
sys.modules.setdefault("mlx_audio.tts", tts_pkg)
sys.modules.setdefault("mlx_audio.tts.utils", tts_utils)
sys.modules.setdefault("mlx_audio.tts.generate", tts_gen)

# ---------------------------------------------------------------------------
# 3) mlx_audio.stt：Qwen3-ForcedAligner（timeline.py 用）
# ---------------------------------------------------------------------------
_ALIGN_CACHE = {}


class _Seg:
    """对齐结果的单个片段：同时支持 x["text"] 与 x.text 两种访问方式。"""
    __slots__ = ("text", "start", "end")

    def __init__(self, text, start, end):
        self.text = text
        self.start = start
        self.end = end

    def __getitem__(self, key):
        return {"text": self.text, "start": self.start, "end": self.end}[key]


class _AlignerWrapper:
    def __init__(self, model):
        self.model = model

    def generate(self, audio, text, language):
        results = self.model.align(audio=audio, text=text, language=language)
        # qwen-asr 0.0.6: align() -> list[ForcedAlignResult]，每个 result.items 是
        # list[ForcedAlignItem(text, start_time, end_time)]，单条输入取 results[0]。
        result = results[0] if results else None
        tokens = getattr(result, "items", []) if result is not None else []
        out = []
        for t in tokens:
            # 双模：既支持 x["text"]（timeline.py），也支持 x.text（其它调用方）
            out.append(_Seg(text=t.text, start=t.start_time, end=t.end_time))
        return type("Result", (), {"segments": out})()


def _load_stt(model_id=None, **kwargs):
    import torch
    from qwen_asr import Qwen3ForcedAligner

    mid = ALIGNER  # 忽略传入的 HF repo id，始终用本地模型
    if mid not in _ALIGN_CACHE:
        dev = "cuda:0" if torch.cuda.is_available() else "cpu"
        dt = torch.bfloat16 if dev.startswith("cuda") else torch.float32
        _ALIGN_CACHE[mid] = _AlignerWrapper(Qwen3ForcedAligner.from_pretrained(mid, device_map=dev, dtype=dt))
    return _ALIGN_CACHE[mid]


stt_mod = _fake_module("mlx_audio.stt")
stt_mod.load = _load_stt
sys.modules.setdefault("mlx_audio.stt", stt_mod)

# ---------------------------------------------------------------------------
# 4) mlx_whisper：openai-whisper 后端，输出与 mlx_whisper 同构
# ---------------------------------------------------------------------------
_WHISPER_CACHE = {}


def _get_whisper(name=None):
    import whisper

    key = WHISPER  # 忽略传入的 HF repo id，始终用本地 large-v3.pt
    if key not in _WHISPER_CACHE:
        model = whisper.load_model(key)  # 本地 .pt 路径或 repo id
        _WHISPER_CACHE[key] = model
    return _WHISPER_CACHE[key]


def _transcribe(audio, path_or_hf_repo=None, language=None, initial_prompt=None,
                word_timestamps=False, condition_on_previous_text=False, **kwargs):
    """兼容 mlx_whisper.transcribe：接受文件路径或 numpy 数组，返回同构 dict。"""
    import soundfile as sf

    model = _get_whisper(path_or_hf_repo)
    if isinstance(audio, (str, Path)):
        a = str(audio)
    elif isinstance(audio, np.ndarray):
        # whisper 接受 float32 16kHz numpy
        a = audio.astype(np.float32)
    else:
        a = audio
    r = model.transcribe(
        a, language=language, initial_prompt=initial_prompt,
        word_timestamps=word_timestamps,
        condition_on_previous_text=condition_on_previous_text,
        fp16=(next(model.parameters()).is_cuda if hasattr(model, "parameters") else False),
    )
    return {"text": r.get("text", ""), "segments": r.get("segments", [])}


class _WhisperForScoring:
    """mlx_whisper.load_models.load_model 的代理：polyphone.py 用它做内部打分。
    openai-whisper 的 embed_audio/logits 是 torch 方法，这里做 numpy↔torch 转换。
    """
    def __init__(self, model):
        self._m = model

    def __getattr__(self, k):
        return getattr(self._m, k)

    def embed_audio(self, mel):
        import torch
        # mlx-whisper mel: (batch, frames, n_mels) → openai whisper: (batch, n_mels, frames)
        dev = next(self._m.parameters()).device
        if isinstance(mel, torch.Tensor):
            t = mel.float()
            if t.ndim == 3 and t.shape[-1] == self._m.dims.n_mels:
                t = t.transpose(1, 2)
            return self._m.embed_audio(t.to(dev))
        arr = np.asarray(mel)
        if arr.ndim == 3 and arr.shape[-1] == self._m.dims.n_mels:
            arr = np.transpose(arr, (0, 2, 1))
        return self._m.embed_audio(torch.as_tensor(arr, dtype=torch.float32, device=dev))

    def logits(self, tokens, feats):
        import torch
        t = torch.as_tensor(np.asarray(tokens), dtype=torch.long)
        dev = feats.device if isinstance(feats, torch.Tensor) else None
        if dev is not None:
            t = t.to(dev)
        out = self._m.logits(t, feats)
        return out.detach().cpu().numpy()


def _load_whisper_for_scoring(name=None):
    return _WhisperForScoring(_get_whisper(name))


mlx_whisper = _fake_module("mlx_whisper")
mlx_whisper.transcribe = _transcribe
load_models = _fake_module("mlx_whisper.load_models")
load_models.load_model = _load_whisper_for_scoring
mlx_whisper.load_models = load_models
sys.modules.setdefault("mlx_whisper", mlx_whisper)
sys.modules.setdefault("mlx_whisper.load_models", load_models)

# mlx_whisper.audio / tokenizer 是 polyphone.py 用的内部 API：
# 用 openai-whisper 的实现兜底，log_mel_spectrogram 需把 MxArray 转成 torch tensor。
try:
    import torch
    import whisper.audio as _wa

    def _log_mel(audio, *a, **kw):
        if not isinstance(audio, torch.Tensor):
            audio = torch.as_tensor(np.asarray(audio), dtype=torch.float32)
        # openai: (n_mels, T)；mlx-whisper: (T, n_mels) → 转置对齐 polyphone.py 的 axis=-2
        return _wa.log_mel_spectrogram(audio, *a, **kw).transpose(0, 1)

    _audio = _fake_module("mlx_whisper.audio")
    _audio.log_mel_spectrogram = _log_mel
    _audio.pad_or_trim = _wa.pad_or_trim
    _audio.N_SAMPLES = _wa.N_SAMPLES
    _audio.N_FRAMES = _wa.N_FRAMES
    mlx_whisper.audio = _audio
    sys.modules.setdefault("mlx_whisper.audio", _audio)

    from whisper import tokenizer as _wt

    _tok = _fake_module("mlx_whisper.tokenizer")
    _tok.get_tokenizer = _wt.get_tokenizer
    mlx_whisper.tokenizer = _tok
    sys.modules.setdefault("mlx_whisper.tokenizer", _tok)
except Exception as e:
    print(f"[mlx_compat] whisper audio/tokenizer shim 失败: {e}")


def install():
    """供脚本显式调用（模块 import 时已自动注入 sys.modules）。"""
    return True
