"""MLX → PyTorch 兼容层（Windows / NVIDIA 版）。

原项目（kaikou）的 voice.py 和 timeline.py 是为 Apple Silicon 的 MLX 写的。
本模块模拟它们依赖的 MLX 接口，让业务代码一行不改就能在 Windows + CUDA 上跑：

  - mlx.core.array / zeros  → 轻量包装，内部就是 numpy 数组（TTS/Whisper 入口接受 numpy）
  - mlx_audio.tts.utils.load_model → 三个本地引擎之一（见下）
  - mlx_audio.tts.generate.generate_audio → 分发到所选引擎，统一写 <file_prefix>.wav
  - mlx_audio.stt.load → qwen_asr.Qwen3ForcedAligner（本地模型）
  - mlx_whisper.transcribe → openai-whisper（本地 large-v3）

声音引擎由环境变量 KAIKOU_TTS_ENGINE 选择（GUI 配置页「声音引擎」自动注入）：
  qwen    (默认) Qwen3-TTS-1.7B-Base，24kHz，有原生声纹编码，已充分验证；
  voxcpm  VoxCPM2，48kHz，无原生声纹 → 用 24k MFCC 近似「像不像」；
  longcat LongCat-AudioDiT-3.5B-bf16，24kHz，无原生声纹 → 同样 MFCC 近似。
   indextts IndexTTS-2，22.05kHz，无简单声纹 API → MFCC 近似，原生 22050 已重采样到 24k。
四个引擎互斥加载（12G 显存放不下两个），切引擎自动 offload 上一个。

所有模型路径默认指向 D:\\Ai\\ComfyUI_windows_portable\\ComfyUI\\models，离线运行。
可用环境变量覆盖：KAIKOU_COMFY_ROOT / KAIKOU_TTS_ENGINE / KAIKOU_TTS_MODEL /
KAIKOU_VOXCPM_MODEL / KAIKOU_LONGCAT_MODEL / KAIKOU_LONGCAT_TOKENIZER /
KAIKOU_INDEXTTS_MODEL / KAIKOU_ALIGNER / KAIKOU_WHISPER。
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

# 声音引擎（GUI 配置页「声音引擎」→ 环境变量 KAIKOU_TTS_ENGINE）
ENGINE = os.environ.get("KAIKOU_TTS_ENGINE", "qwen").strip().lower()
VOX_MODEL = os.environ.get("KAIKOU_VOXCPM_MODEL", str(MODELS / "tts" / "VoxCPM" / "VoxCPM2"))
LONGCAT_MODEL = os.environ.get("KAIKOU_LONGCAT_MODEL", str(MODELS / "audiodit" / "LongCat-AudioDiT-3.5B-bf16"))
LONGCAT_TOK = os.environ.get("KAIKOU_LONGCAT_TOKENIZER", str(MODELS / "audiodit" / "umt5-base-tokenizer"))
INDEX_MODEL = os.environ.get("KAIKOU_INDEXTTS_MODEL", str(MODELS / "IndexTTS-2"))
# IndexTTS-2 的 Python 包只在 ComfyUI 自定义节点里（vendor）；导入时把 vendor 与 COMFY 根加入 sys.path。
INDEX_VENDOR = str(COMFY / "custom_nodes" / "ComfyUI-Easy-IndexTTS2" / "indextts2" / "vendor")
for _p0 in (INDEX_VENDOR, str(COMFY)):
    if os.path.isdir(_p0) and _p0 not in sys.path:
        sys.path.insert(0, _p0)
# 两个引擎的 Python 包只在 ComfyUI 自定义节点目录里，不在 site-packages。
VOX_SRC = str(COMFY / "custom_nodes" / "ComfyUI-VoxCPM" / "src")
LONGCAT_SRC = str(COMFY / "custom_nodes" / "ComfyUI-LongCat-AudioDIT-TTS")
for _p in (VOX_SRC, LONGCAT_SRC):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

# ---------------------------------------------------------------------------
# 1) mlx.core 的最小模拟：数组包装器（内部 numpy，torch 入口接受 numpy/str）
# ---------------------------------------------------------------------------
class MxArray:
    """模拟 mlx.core.array：业务代码只做 np.array(x) 与 mx.array(x) 两种转换。

    必须是「类型」而不是函数：einops 检测到 mlx 可 import 后会注册 MLX backend，
    生成时调 isinstance(tensor, mx.array) 判断是不是 MLX 张量；若 mx.array 是函数会抛
    TypeError，是类型则对 torch 张量返回 False，einops 正常回落到 torch backend。
    """
    __slots__ = ("_a",)

    def __init__(self, a, dtype=None):
        self._a = np.asarray(a, dtype=dtype) if dtype is not None else np.asarray(a)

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
mx.array = MxArray  # 类型而非函数：einops 的 isinstance(tensor, mx.array) 需要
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
# 2) mlx_audio.tts：三个本地引擎分发（qwen / voxcpm / longcat）
# ---------------------------------------------------------------------------
_LOADED = {"engine": None, "model": None}   # 单引擎互斥：12G 显存放不下两个


def _offload_current():
    """切引擎时把上一个模型挪回 CPU 并清显存，避免双模型 OOM。"""
    prev = _LOADED.get("model")
    if prev is not None:
        try:
            import torch
            for obj in (prev, getattr(prev, "model", None), getattr(prev, "_m", None)):
                if hasattr(obj, "to"):
                    try:
                        obj.to("cpu")
                    except Exception:
                        pass
            _m = getattr(prev, "model", None)
            if _m is not None and hasattr(_m, "clean"):
                try:
                    _m.clean()
                except Exception:
                    pass
            torch.cuda.empty_cache()
        except Exception:
            pass
    _LOADED["engine"] = None
    _LOADED["model"] = None


def _mfcc_embedding(audio, sr=24000):
    """VoxCPM / LongCat 没有原生声纹编码器：用 24k MFCC 均值做「像不像」的近似排序。

    仅供 voice.py 在多遍里挑最像的那遍（相对比较），不是跨引擎可比的声纹向量。
    """
    import librosa
    y = np.asarray(audio, dtype=np.float32).reshape(-1)
    if len(y) < 512:
        y = np.pad(y, (0, 512 - len(y)))
    try:
        mfcc = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=40)
        emb = mfcc.mean(axis=1)
    except Exception:
        emb = np.zeros(40, dtype=np.float32)
    emb = np.asarray(emb, dtype=np.float32)
    return emb / (np.linalg.norm(emb) + 1e-9)


class _LongCatWrap:
    """LongCat 需同时持有 model 与 tokenizer；voice.py 只用 .extract_speaker_embedding。"""
    def __init__(self, model, tok):
        self.model = model
        self.tok = tok
        self.extract_speaker_embedding = lambda audio, sr=24000: _mfcc_embedding(audio, sr)

class _IndexWrap:
    """IndexTTS-2 wrapper: voice.py 只用 .extract_speaker_embedding，用 MFCC 近似。"""
    def __init__(self, model):
        self.model = model
        self.extract_speaker_embedding = lambda audio, sr=24000: _mfcc_embedding(audio, sr)

def _load_indextts(device=None, dtype=None):
    """从 vendor 导入 IndexTTS2 并加载本地模型（infer_v2.py 会 import comfy.utils，需 COMFY 根在 sys.path）。"""
    import torch
    for k in list(sys.modules.keys()):
        if k == "indextts" or k.startswith("indextts."):
            sys.modules.pop(k, None)
    from indextts.infer_v2 import IndexTTS2
    dev = device or ("cuda:0" if torch.cuda.is_available() else "cpu")
    is_fp16 = bool(str(dev).startswith("cuda"))
    tts = IndexTTS2(cfg_path=str(Path(INDEX_MODEL) / "config.yaml"),
                    model_dir=INDEX_MODEL, is_fp16=is_fp16, device=str(dev),
                    use_cuda_kernel=False)
    return _IndexWrap(tts)


def _load_qwen(device=None, dtype=None):
    import torch
    from qwen_tts import Qwen3TTSModel

    mid = TTS_MODEL  # 忽略传入的 repo id，始终用本地模型
    dev = device or ("cuda:0" if torch.cuda.is_available() else "cpu")
    dt = dtype or (torch.bfloat16 if dev.startswith("cuda") else torch.float32)
    model = Qwen3TTSModel.from_pretrained(mid, device_map=dev, dtype=dt)
    # voice.py 用 model.extract_speaker_embedding（wrapper 属性）取声纹，传 1 维 numpy、
    # 不传 sr，且随后用 np.array(..., dtype=np.float32) 直转；CUDA 张量 / bfloat16 都转不了。
    # Qwen3-TTS 内部 create_voice_clone_prompt 调的是 core.extract_speaker_embedding
    # （core = model.model），它需要 torch 张量并能 .to()，所以绝不能动 core 上的方法。
    core = model.model
    orig_extract = core.extract_speaker_embedding

    def _extract(audio, sr=24000):
        with torch.no_grad():
            emb = orig_extract(np.asarray(audio).reshape(-1), sr)
        if hasattr(emb, "detach"):
            return emb.detach().cpu().float().numpy()  # numpy 不支持 bf16，先 .float()
        return np.asarray(emb)

    model.extract_speaker_embedding = _extract
    return model


def _load_voxcpm():
    from voxcpm import VoxCPM
    model = VoxCPM.from_pretrained(VOX_MODEL, load_denoiser=False, optimize=False)
    # VoxCPM 无原生声纹编码器 → MFCC 近似
    model.extract_speaker_embedding = lambda audio, sr=24000: _mfcc_embedding(audio, sr)
    return model


def _load_longcat():
    import torch
    from safetensors.torch import load_file
    from transformers import AutoTokenizer
    must_reload = not (_LOADED.get("engine") == "longcat" and _LOADED.get("model") is not None)
    from audiodit import AudioDiTModel
    p = Path(LONGCAT_MODEL)
    config = AudioDiTModel.config_class.from_pretrained(str(p))
    model = AudioDiTModel(config)
    sd = load_file(str(p / "model.safetensors"))
    model.load_state_dict(sd, strict=False)
    # weight_norm 的 weight_g/weight_v 在 strict=False 下可能没进模型，补一次
    wn = {k: v for k, v in sd.items() if "weight_g" in k or "weight_v" in k}
    if wn:
        model.load_state_dict(wn, strict=False)
    dev = "cuda:0" if torch.cuda.is_available() else "cpu"
    model = model.to(dev).eval()
    tok = AutoTokenizer.from_pretrained(LONGCAT_TOK, local_files_only=True)
    return _LongCatWrap(model, tok)


def _load_tts(model_id=None, device=None, dtype=None):
    """按 KAIKOU_TTS_ENGINE 分发；业务脚本传的 HF repo id 一律忽略，用本地模型。"""
    if ENGINE not in ("qwen", "voxcpm", "longcat", "indextts"):
        raise ValueError(f"未知声音引擎 KAIKOU_TTS_ENGINE={ENGINE!r}（可选 qwen/voxcpm/longcat/indextts）")
    # 互斥：切引擎先卸载上一个
    if _LOADED["engine"] not in (None, ENGINE):
        _offload_current()
    if _LOADED["engine"] == ENGINE and _LOADED["model"] is not None:
        return _LOADED["model"]
    if ENGINE == "qwen":
        model = _load_qwen(device, dtype)
    elif ENGINE == "voxcpm":
        model = _load_voxcpm()
    elif ENGINE == "longcat":
        model = _load_longcat()
    else:
        model = _load_indextts(device, dtype)
    _LOADED["engine"] = ENGINE
    _LOADED["model"] = model
    print(f"[mlx_compat] 声音引擎={ENGINE} 已加载")
    return model


def _approx_duration(text, max_duration=30.0):
    """LongCat 估时长：中文 0.21s/字，英文 0.082s/字符（与节点一致）。"""
    import re
    text = re.sub(r"\s+", "", text)
    zh = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    en = sum(1 for c in text if c.isalpha())
    other = len(text) - zh - en
    if zh > en:
        zh += other
    else:
        en += other
    return min(max_duration, zh * 0.21 + en * 0.082)


def _longcat_text(t):
    import re
    t = re.sub(r"[\u0022\u201c\u201d\u2018\u2019]", " ", str(t).lower())
    return re.sub(r"\s+", " ", t)


def _generate_audio(text, model, ref_audio, ref_text, lang_code, file_prefix, verbose=False,
                    max_tokens=2048, **samp):
    """对应 generate_audio：生成一段并写到 file_prefix.wav，按引擎分发。"""
    import soundfile as sf

    p = Path(str(file_prefix) + ".wav")

    if ENGINE == "qwen":
        language = (lang_code or "Chinese").capitalize()
        kwargs = dict(max_new_tokens=max_tokens)
        kwargs.update(samp)
        wavs, sr = model.generate_voice_clone(
            text=text, language=language, ref_audio=str(ref_audio), ref_text=ref_text, **kwargs
        )
        sf.write(p, np.asarray(wavs[0], dtype=np.float32), sr, subtype="PCM_16")
        return [p]

    if ENGINE == "voxcpm":
        # VoxCPM2 无需 language tag；max_tokens → max_len。参考段既做 reference，
        # 有逐字稿时再叠加 prompt（终极克隆）。
        kwargs = dict(cfg_value=2.0, inference_timesteps=10, retry_badcase=True, normalize=True)
        if max_tokens:
            kwargs["max_len"] = max_tokens
        if ref_audio:
            kwargs["reference_wav_path"] = str(ref_audio)
            if ref_text:
                kwargs.update(prompt_wav_path=str(ref_audio), prompt_text=ref_text)
        wav = model.generate(text=text, **kwargs)
        sr = model.tts_model.sample_rate  # VoxCPM2 原生 48000
        # 整条下游链（timeline.py SR=24000 + ForcedAligner + polyphone）都按 24k 设计，
        # timeline.py:197 更是 assert sr == 24000。这里统一降到 24k 再写盘。
        import librosa
        wav = np.asarray(wav, dtype=np.float32).reshape(-1)
        if sr != 24000:
            wav = librosa.resample(wav, orig_sr=sr, target_sr=24000)
        sf.write(p, wav, 24000, subtype="PCM_16")
        return [p]

    if ENGINE == "indextts":
        # IndexTTS-2: infer(spk_audio_prompt, text, output_path=None) -> (22050, int16 [T,C])
        import librosa
        import soundfile as _sf
        import tempfile as _tf
        m = model.model
        ref, rsr = _sf.read(str(ref_audio), dtype="float32", always_2d=True)
        fd, tmpwav = _tf.mkstemp(suffix=".wav", prefix="idxref_")
        os.close(fd)
        try:
            _sf.write(tmpwav, ref, rsr, subtype="PCM_16")
            res = m.infer(spk_audio_prompt=tmpwav, text=text, output_path=None,
                          verbose=False,
                          max_text_tokens_per_sentence=int(samp.get("max_tokens_per_sentence", 120)))
        finally:
            try:
                os.unlink(tmpwav)
            except OSError:
                pass
        if isinstance(res, tuple):
            sr, wav = res[0], res[1]
        else:
            sr, wav = 22050, res
        wav = np.asarray(wav, dtype=np.float32)
        if wav.ndim > 1:
            wav = wav.mean(axis=1)
        if np.abs(wav).max() > 1.5:
            wav = wav / 32768.0
        wav = wav.reshape(-1)
        if int(sr) != 24000:
            wav = librosa.resample(wav, orig_sr=int(sr), target_sr=24000)
        sf.write(p, np.asarray(wav, dtype=np.float32), 24000, subtype="PCM_16")
        import torch
        torch.cuda.empty_cache()
        return [p]

    # LongCat：走 forward，duration 是 latent 帧数（含 prompt）。
    import torch
    import torch.nn.functional as F
    import librosa
    import random
    m, tok = model.model, model.tok
    sr = m.config.sampling_rate
    hop = m.config.latent_hop
    maxd = m.config.max_wav_duration
    ref, _ = librosa.load(str(ref_audio), sr=sr, mono=True)
    # 节点 comfy_audio_to_tensor 返回 (1, N)，模型 prompt_audio 要 (1, 1, N)。
    # 这里 pw 保持与节点一致的 (1, N)，喂模型/vae 时再 unsqueeze(0)。
    pw = torch.as_tensor(ref, dtype=torch.float32, device=m.device).unsqueeze(0)
    tn, ptn = _longcat_text(text), _longcat_text(ref_text or "")
    full = f"{ptn} {tn}" if ptn else tn
    inputs = tok([full], padding="longest", return_tensors="pt")
    iid = inputs.input_ids.to(m.device)
    am = inputs.attention_mask.to(m.device)
    off = 3
    q = pw.clone()
    if q.shape[-1] % hop:
        q = F.pad(q, (0, hop - q.shape[-1] % hop))
    q = F.pad(q, (0, hop * off))
    with torch.no_grad():
        plt = m.vae.encode(q.unsqueeze(0) if q.ndim == 2 else q)
    if off:
        plt = plt[..., :-off]
    prompt_dur = plt.shape[-1]
    prompt_time = prompt_dur * hop / sr
    dur_sec = _approx_duration(tn, max_duration=max(maxd - prompt_time, 1.0))
    if ptn:
        approx_pd = _approx_duration(ptn, max_duration=maxd)
        ratio = float(np.clip(prompt_time / max(approx_pd, 0.1), 1.0, 1.5))
        dur_sec *= ratio
    duration = int(dur_sec * sr // hop)
    duration = min(duration + prompt_dur, int(maxd * sr // hop))
    seed = samp.get("seed") or random.randint(1, 2**31 - 1)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    with torch.no_grad():
        out = m(input_ids=iid, attention_mask=am,
                prompt_audio=pw.unsqueeze(0) if pw.ndim == 2 else pw,
                duration=duration, steps=16, cfg_strength=4.0,
                guidance_method="apg", seed=seed)
    wav = out.waveform.squeeze().detach().cpu().numpy()
    sf.write(p, np.asarray(wav, dtype=np.float32), sr, subtype="PCM_16")
    # 生成后卸载回 CPU，腾显存给下一句/下一个引擎
    m.to("cpu")
    torch.cuda.empty_cache()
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
