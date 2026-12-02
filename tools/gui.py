#!/usr/bin/env python3
"""开口 · 可视化控制台（本地浏览器界面，只监听 127.0.0.1）。

把原来的命令行步骤搬到网页上：配置环境与模型路径、填写输入/输出、一键运行并实时看日志、
浏览与试听产物、看使用说明。业务仍然调用 tools/ 下原来的脚本（Windows 经 win.py 注入兼容层），
本文件只负责配置持久化、进程调度、日志聚合和静态页面，本身只用标准库。

用法：
    python tools/gui.py [--port 8787] [--host 127.0.0.1]
然后浏览器打开 http://127.0.0.1:8787
"""
import argparse
import itertools
import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATIC = HERE / "gui_static"
CONFIG_PATH = HERE / "gui_config.json"

DEFAULT_CONFIG = {
    "python": r"D:\Ai\ComfyUI_windows_portable\python_embeded\python.exe",
    "comfy_root": r"D:\Ai\ComfyUI_windows_portable\ComfyUI",
    "tts_engine": "qwen",
    "tts_model": "",
    "voxcpm_model": "",
    "longcat_model": "",
    "longcat_tokenizer": "",
    "indextts_model": "",
    "aligner": "",
    "whisper": "",
    "lang": "zh",
    "takes": 4,
    "project_dir": str(ROOT),
    "projects_root": "projects",
    "active_project": "",
    "recorder_port": 8765,
    "audition_port": 8766,
    "env_extra": "",
}

CONFIG_FIELDS = [
    {"key": "python", "label": "Python 解释器", "type": "text", "pathkind": "file",
     "help": "用来跑 tools 脚本的 Python。Windows 建议填 ComfyUI 内嵌的 python.exe。"},
    {"key": "comfy_root", "label": "ComfyUI 根目录", "type": "text", "pathkind": "dir",
     "help": "模型默认从 <此目录>/models 读取；兼容层用它做 KAIKOU_COMFY_ROOT。"},
    {"key": "tts_engine", "label": "声音引擎", "type": "select",
     "options": ["qwen", "voxcpm", "longcat", "indextts"],
     "help": "qwen=Qwen3-TTS（已充分验证，推荐）；voxcpm=VoxCPM2、longcat=LongCat-AudioDiT 3.5B、indextts=IndexTTS-2（都已接接口，保真度未与原版逐一比对）。目录结构是 projects/<工程>/<引擎>/：一个工程一份文字稿，下面每个引擎各有自己的产物，切换引擎=同一工程里换一层，工程保持激活，方便同一稿子多引擎对比。"},
    {"key": "tts_model", "label": "Qwen3-TTS 模型路径", "type": "text", "pathkind": "dir",
     "help": "tts_engine=qwen 时用。留空则 models/Qwen3-TTS/Qwen3-TTS-12Hz-1.7B-Base。"},
    {"key": "voxcpm_model", "label": "VoxCPM 模型路径", "type": "text", "pathkind": "dir",
     "help": "tts_engine=voxcpm 时用。留空则 models/tts/VoxCPM/VoxCPM2。"},
    {"key": "longcat_model", "label": "LongCat 模型路径", "type": "text", "pathkind": "dir",
     "help": "tts_engine=longcat 时用。留空则 models/audiodit/LongCat-AudioDiT-3.5B-bf16。"},
    {"key": "longcat_tokenizer", "label": "LongCat 文本编码器路径", "type": "text", "pathkind": "dir",
     "help": "tts_engine=longcat 时用。留空则 models/audiodit/umt5-base-tokenizer。"},
     {"key": "indextts_model", "label": "IndexTTS-2 模型路径", "type": "text", "pathkind": "dir",
      "help": "tts_engine=indextts 时用。留空则 models/IndexTTS-2。原生 22.05kHz 已自动降到 24k。"},
    {"key": "aligner", "label": "ForcedAligner 模型路径", "type": "text", "pathkind": "dir",
     "help": "留空则用 models/Qwen3-ASR/Qwen3-ForcedAligner-0.6B。"},
    {"key": "whisper", "label": "Whisper 模型路径 (.pt)", "type": "text", "pathkind": "file",
     "help": "留空则用 models/stt/whisper/large-v3.pt。"},
    {"key": "lang", "label": "默认语言", "type": "select", "options": ["zh", "en"],
     "help": "配音与参考清理的默认语言。"},
    {"key": "takes", "label": "每句生成遍数", "type": "number",
     "help": "voice.py 默认每句生成几遍供挑选。"},
    {"key": "project_dir", "label": "工作目录", "type": "text", "pathkind": "dir",
     "help": "全局根目录：放固定不变的 ref/（参考声音）和 projects/（各工程）。没初始化工程时，稿子和产物也直接放这里。"},
    {"key": "projects_root", "label": "工程根目录", "type": "text", "pathkind": "dir",
     "help": "各工程文件夹的存放位置，相对「工作目录」。默认 projects。用左侧「工程初始化」创建和切换工程，不用手填。"},
    {"key": "recorder_port", "label": "录音页端口", "type": "number", "help": "录音工具页端口。"},
    {"key": "audition_port", "label": "盲听页端口", "type": "number", "help": "盲听工具页端口。"},
    {"key": "env_extra", "label": "额外环境变量", "type": "textarea",
     "help": "每行一个 KEY=VALUE，启动脚本时注入；例如 HF_ENDPOINT=https://hf-mirror.com。"},
]


def P(key, kind="text", flag=None, default=None, options=None, help="", required=False, label=None):
    d = {"key": key, "kind": kind, "flag": flag, "default": default,
         "options": options or [], "help": help, "required": required}
    if label:
        d["label"] = label   # 同名参数在不同步骤含义不同（如 dst 有时是文件、有时是目录）
    return d


# 表单里显示中文名，不再让用户猜 script / voodir 这些参数名
PLABELS = {
    "reads": "照稿录音", "free": "没稿子的录音", "out": "输出目录", "script": "项目文字稿 txt", "lang": "语言",
    "rate": "语速倍率", "lufs": "目标响度", "wpe": "去混响", "ref": "参考段 wav",
    "takes": "每句遍数", "hint": "听写提示词", "like": "对照真录音", "voiceprint": "声纹 wav",
    "ref_tempo": "参考变速", "save_voice": "存 voice.json", "voice": "载入 voice.json",
    "voiceprint_only": "只用声纹", "temperature": "采样温度", "chunk_words": "分块词数",
    "fit_rate": "自动匹配语速", "voodir": "配音目录", "wav": "整条旁白 wav",
    "lead": "片头留白", "tail": "片尾留白", "cps": "每秒字数", "wps": "每秒词数",
    "whole": "整段对齐 wav", "pause_scale": "停顿缩放", "timeline": "timeline.json",
    "expect": "期望读法 JSON", "margin": "报疑阈值", "lines": "只查这些句号",
    "max_line": "单句最大字数", "max_breath": "单口气最大字数", "idioms": "成语表",
    "tics": "口头禅表", "src": "输入 wav", "dst": "输出 wav", "tempo": "倍率",
    "report": "报告路径", "head": "片头秒", "kind": "音效预设", "seed": "随机种子",
    "round": "候选 wav 目录", "list": "录音清单 JSON",
    # 工程初始化
    "proj_name": "工程名称", "proj_script": "文字稿 (.txt)",
}

# 「填什么」提示：每个参数标清 目录/文件，并给默认值与示例。
# 按参数 key 索引；同名不同义的（out / dst 等）用 ("步骤id", "key") 覆盖。
# 值格式：(pathkind, example)。pathkind 为 None 时沿用一个 kind 本身的语义。
FIELD_HINTS = {
    # 配置
    "python": ("file", r"D:\Ai\ComfyUI_windows_portable\python_embeded\python.exe"),
    "comfy_root": ("dir", r"D:\Ai\ComfyUI_windows_portable\ComfyUI"),
    "tts_engine": (None, "qwen（推荐）/ voxcpm / longcat / indextts"),
    "tts_model": ("dir", r"D:\Ai\ComfyUI_windows_portable\ComfyUI\models\Qwen3-TTS\Qwen3-TTS-12Hz-1.7B-Base"),
    "voxcpm_model": ("dir", r"D:\Ai\ComfyUI_windows_portable\ComfyUI\models\tts\VoxCPM\VoxCPM2"),
    "longcat_model": ("dir", r"D:\Ai\ComfyUI_windows_portable\ComfyUI\models\audiodit\LongCat-AudioDiT-3.5B-bf16"),
    "longcat_tokenizer": ("dir", r"D:\Ai\ComfyUI_windows_portable\ComfyUI\models\audiodit\umt5-base-tokenizer"),
    "indextts_model": ("dir", r"D:\Ai\ComfyUI_windows_portable\ComfyUI\models\IndexTTS-2"),
    "aligner": ("dir", r"D:\Ai\ComfyUI_windows_portable\ComfyUI\models\Qwen3-ASR\Qwen3-ForcedAligner-0.6B"),
    "whisper": ("file", r"D:\Ai\ComfyUI_windows_portable\ComfyUI\models\stt\whisper\large-v3.pt"),
    "project_dir": ("dir", r"D:\Projects\dsh\kaikou"),
    "projects_root": ("dir", "projects（相对工作目录；放各工程文件夹）"),
    "lang": (None, "zh（中文）/ en（英文）"),
    "takes": (None, "4（交付建议 3–4；快速试跑可填 1）"),
    "recorder_port": (None, "8765"),
    "audition_port": (None, "8766"),
    "env_extra": (None, "HF_ENDPOINT=https://hf-mirror.com"),
    # 步骤参数（通用）
    "script": ("file", "projects/<当前工程>/script.txt（这一期的文字稿，一句一行；整段文字会自动拆句）"),
    "reads": ("files_multi", "ref/raw/S1_1.wav, ref/raw/S1_2.wav（照稿念的 S 系列）"),
    "free": ("files_multi", "ref/raw/F_1.wav（没稿子、随便说的录音）"),
    "ref": ("file", "ref/ref.wav（参考清理挑出的干净参考段）"),
    "like": ("files_multi", "ref/like/（对照真录音，算「像不像」）"),
    "voiceprint": ("files_multi", "ref/like/（只用声纹模式时的对照 wav）"),
    "voodir": ("dir", "vo（里面要有 lines/ 子目录）"),
    "timeline": ("file", "timeline.json"),
    "wav": ("file", "vo/narration.wav（整条旁白 wav）"),
    "whole": ("file", "vo/narration.wav（整段对齐用）"),
    "expect": ("file", "期望读法.json（注意是 JSON 文件路径，不是把句子粘进来）"),
    "idioms": ("file", "成语表.txt"),
    "tics": ("file", "口头禅表.txt"),
    "src": ("file", "vo/narration.wav（输入 wav）"),
    "dst": ("file", "vo/narration_fx.wav（输出 wav）"),
    "report": ("file", "vo/pace_report.txt"),
    "save_voice": ("dir", "vo（保存 voice.json 的目录）"),
    "voice": ("file", "vo/voice.json"),
    "round": ("dir", "vo/takes（候选 wav 所在文件夹）"),
    "list": ("file", "tools/recorder/list_zh.json（留空用默认清单）"),
    "lang": (None, "zh / en（按稿子自动判定，一般不用改）"),
    "takes": (None, "4（每句生成几遍供挑选）"),
    "top": (None, "3（产出几条参考段）"),
    "rate": (None, "1.0（语速倍率，1.1 = 快 10%）"),
    "ref_tempo": (None, "1.0（参考段变速）"),
    "lufs": (None, "-23.0（目标响度）"),
    "tempo": (None, "1.07（倍率，1.1 = 快 10%）"),
    "lead": (None, "1.6（片头留白秒）"),
    "tail": (None, "3.0（片尾留白秒）"),
    "head": (None, "0（片头秒）"),
    "cps": (None, "5.0（中文每秒字数）"),
    "wps": (None, "2.6（英文每秒词数）"),
    "margin": (None, "1.0（报疑阈值）"),
    "max_line": (None, "单句最大字数"),
    "max_breath": (None, "单口气最大字数"),
    "temperature": (None, "采样温度，留空用模型默认"),
    "chunk_words": (None, "英文分块词数"),
    "seed": (None, "随机种子，留空随机"),
    "pause_scale": (None, "停顿缩放"),
    "kind": (None, "canyon 空谷 / tape 老录音机 / water 水下"),
    "hint": (None, "给 Whisper 的提示词，留空用默认"),
    "lines": (None, "只查这些句号，如 1,3,5"),
    "wpe": (None, "勾上做 WPE 去混响"),
    "voiceprint_only": (None, "勾上只用声纹（不传参考文本）"),
    "fit_rate": (None, "勾上自动匹配语速"),
}
# 同一个 key 在不同步骤含义不同时，用 ("步骤id", "key") 覆盖上面的通用提示
FIELD_OVERRIDES = {
    ("ref_prep", "out"): ("dir", "ref（输出目录：ref.wav / ref.txt / like/ 放这里）"),
    ("voice", "out"): ("dir", "vo（输出目录：takes/ / lines/ / cache/ 放这里）"),
    ("recorder", "out"): ("dir", "ref/raw（录音输出目录）"),
    ("polyphone", "out"): ("dir", "polyphone（输出目录）"),
    ("lint", "report"): ("file", "lint_report.txt（检查报告，默认存项目根）"),
    ("timeline", "out"): ("file", "timeline.json（最终时间轴输出文件）"),
    ("timeline", "wav"): ("file", "vo/narration.wav（整条旁白成品，一键填充带出，必填）"),
    ("align", "out"): ("file", "vo/fast/tl_align.json（对齐结果，给停顿规整用）"),
    ("align", "voodir"): ("dir", "vo/fast（变速后的配音目录，里面要有 lines/）"),
    ("fx", "dst"): ("file", "vo/narration_fx.wav（输出 wav 文件）"),
    ("tempo", "src"): ("dir", "vo（配音目录，里面要有 lines/）"),
    ("tempo", "dst"): ("dir", "vo/fast（输出配音目录，脚本自动新建）"),
    ("pace", "src"): ("dir", "vo/fast（配音目录，里面要有 lines/ 和 align/）"),
    ("pace", "dst"): ("dir", "vo/paced（输出配音目录）"),
}


def field_hint(step_id, key):
    """返回 (pathkind, example)；缺省时按参数自身 kind 推断 pathkind。"""
    pk, ex = FIELD_OVERRIDES.get((step_id, key), FIELD_HINTS.get(key, (None, None)))
    return pk, ex


# 高级参数收进折叠区，常用参数一眼看清
ADVANCED_KEYS = {
    "rate", "lufs", "wpe", "hint", "voiceprint", "ref_tempo", "save_voice", "voice",
    "voiceprint_only", "temperature", "chunk_words", "fit_rate", "lead", "tail",
    "cps", "wps", "whole", "pause_scale", "lines", "max_line", "max_breath",
    "idioms", "tics", "head", "report", "seed", "expect", "list",
}


# 步骤编号：主线 0→8，最后一个「最终时间轴」是交付前的收口；工具/可选步骤用 · 前缀（不计序号）。
# 编号即依赖顺序：录音→参考清理→稿子检查(克隆前改稿)→克隆→挑句→(变速→对齐→停顿)→最终时间轴→(多音字/音效)→交付。
STEP_GUIDE = {
    "recorder": "① 点「打开工具页」，按清单逐条录，实时看底噪和信噪比 → ② 录完不用手动整理，下一步「参考清理」会自动发现 ref/raw。",
    "ref_prep": "① 点「一键填充」：只挑「照稿念」的 S 系列录音填入「照稿录音」，R1 房间声 / V 对照句 / F 随便说不进这一栏（F 会单独放进「没稿子的录音」）→ ② 核对对照稿 → ③ 点运行。整段文字稿也能直接用（自动拆句）；输出目录填 ref。只产出「参考条数」个参考段（默认 3，且文字互不重复），其余念对的句子放进 like/ 当对照。",
    "lint": "【克隆前先做】① 点「一键填充」（填好稿子，检查报告默认存 lint_report.txt）→ ② 点运行。看日志里的毛病提示，趁还没克隆先把稿子改成人话——改完再克隆，省得配完重配。报告也会留档，方便改稿前后对比。",
    "voice": "① 点「一键填充」（会自动找 ref.wav、ref/like/、稿子）→ ② 点运行。建议先做完「稿子检查」把文字改好再克隆。想让声音更像，把真录音放进 ref/like/ 后重新填充。",
    "audition": "候选目录填 vo/takes，点「打开工具页」在浏览器里盲听挑版本——先挑念对的，再挑最像你的。",
    "tempo": "【可选·变速】①「输入配音目录」选 vo/（里面要有 lines/ 子目录，是「克隆配音」的产物）→ ②「输出配音目录」填 vo/fast（脚本自动新建）→ ③ 倍率 1.1 = 快 10%。注意：这里填的是目录，不是 wav 文件！填 wav 会被当成目录建出空文件夹。变速后 vocals 时长变了，要接着跑「对齐时间轴」再跑「最终时间轴」。",
    "align": "【配合变速/停顿】这一步给「变速后」的句子重新对齐，生成 align/ 给「停顿规整」用。输入配音目录填 vo/fast，输出 timeline.json 填 vo/fast/tl_align.json，勾上 speech-gap。不做变速/停顿的话可跳过。",
    "pace": "【可选·停顿规整】输入配音目录填 vo/fast（必须先跑过「对齐时间轴」生成 align/）→ 输出填 vo/paced。同样填的是目录，不是 wav。规整完再跑「最终时间轴」拼出整条旁白。",
    "timeline": "【最终·组装】把挑好的句子拼成一条整条旁白，并给每个字标上时间。输入配音目录：没做后期填 vo/；做了变速填 vo/fast；又做了停顿规整填 vo/paced。整条旁白 wav（必填）填 vo/narration.wav（一键填充会带出这个成品路径）。点运行即产出 timeline.json + 整条旁白——到这一步旁白就能用了。",
    "polyphone": "【可选·质检】用 Whisper 给多音字逐处打分，标出可疑读音让你复核（ASR 回听会「按上下文猜对字」，抓不到这类错）。输入是「最终时间轴」产出的 timeline.json 和那条整条旁白 wav。expect 是 JSON 文件路径，不是把句子粘进来；不填也能跑。",
    "fx": "【可选·音效】三种预设任选：canyon 空谷 / tape 老录音机 / water 水下。输入是整条旁白 wav，输出是加过音效的 wav。",
}

# 每一步背后的「为什么」——把原理讲给新手听，避免只会点按钮却不知道在干嘛。
STEP_WHY = {
    "doctor": "先把环境查清楚，免得跑到一半才缺包、缺模型。Windows 用的是 ComfyUI 那套 Python + 兼容层，不是原版 MLX。",
    "recorder": "克隆声音本质是「拿一小段你的真声当模板」。这一段录得干净、自然，后面像不像全靠它。所以要录房间底噪、分场景多念几遍。",
    "ref_prep": "原始录音不能直接当模板：有底噪、有停顿、有念错的句子。这一步用 Whisper 找出「连着念对、6.5–15 秒」的一段当参考 ref.wav（它的文字 ref.txt 必须一字不差，否则会克隆出错误的字音），其余句子切成 like/ 当「像不像你」的对照。语言按稿子自动判定，吻合度太低会直接失败，不会给你一个废参考。",
    "voice": "逐句生成、每句多遍，是因为 TTS 每遍的读音和语气都不一样。挑句子时先挑「念对了」（没有错字、多音字），再挑「像你」（拿 like/ 比对声纹），最后挑「音高协调」。原版实测三个模型的声纹相似度都在 0.96–0.99，区分不出好坏，所以一定要用耳朵盲听，别只看数字。这一步只产出 vo/lines/ 的逐句定稿，还不是整条旁白。",
    "audition": "盲听是为了不被「先看编号」带偏。把几遍打乱顺序只听声音，才是真正挑出最自然、最像你的那句。",
    "lint": "AI 味不只在声音里，也在文字里。这一步按人话规矩查稿子（句长、成语、语气词、AI 腔），先让稿子像人话，再让声音像人。放在克隆之前：文字的毛病现在改只要改 txt，配完了再改就得整句重配。检查结果写进 lint_report.txt 留档，改稿前后可以对比。",
    "tempo": "语速差一点，用变速不变调微调（不改音高），比重新生成整段更省事——重新生成可能就把好不容易念对的那遍弄丢了。倍率 1.1 = 快 10%。变速改了每句时长，所以后面的时间轴要重算。",
    "align": "变速后每句的长短变了，原来对齐出来的字时间就不准了。「停顿规整」要靠每个字的时间去量句内逗号、句尾该停多久，所以必须先用这一步给变速后的句子重新对齐，产出 align/ 给它用。不做变速/停顿就不需要它。",
    "pace": "配音模型每句开头结尾自带的静音长短不一，逗号有时一口气念过去、有时拖很久。这一步只动静音不动念出来的声音：按对齐到的字时间，把句内标点和句首句尾的空白修到该有的长度。规整完还是逐句，要再跑「最终时间轴」才拼成整条。",
    "timeline": "这是收口步骤：把 vo/lines/（或 vo/fast、vo/paced）里的逐句按稿子和停顿拼成一条完整旁白 vo/narration.wav，同时用 ForcedAligner 给每个字/词标上起止时间，产出 timeline.json（《卡字》做逐字画面同步就靠它）。所以它是「时间轴 + 整条旁白」一起产出的：没做后期时跑一次就能交付；做了变速/停顿后时长变了，要等全部后期做完再跑最后一次，旧的那次就作废了。",
    "polyphone": "中文多音字（如「行」「重」）TTS 常念错。麻烦的是普通 ASR 回听会「按上下文猜对字」，比对文字看不出念错。这一步用 Whisper 给几种读法逐一打分，把可疑处缩小到几处让你用耳朵复核——它只是辅助，误报不少，也可能漏，写稿时避开多音字更稳。注意 expect 是 JSON 文件路径，不是句子本身。",
    "fx": "按需加一点环境音效（空谷回声 / 老录音机 / 水下），让旁白有场景感。可选，不是必须；加了之后交付的是音效版，原声版仍保留。",
}

# 本机 PyTorch 兼容层与原版实测的差距，如实告诉用户（原版是 Apple MLX 上的三模型对比）。
STEP_FIDELITY = {
    "voice": "三引擎都已接好接口、能在本机生成音频。①qwen：Qwen3-TTS-1.7B-Base，与原版同款同权重、充分验证，推荐；②voxcpm：本机是 VoxCPM2（原版是 1.5），原生 48k 已自动降到 24k 接入全链路，声纹对照用 MFCC 近似，未做保真对比；③longcat：本机是 3.5B（原版 1B），生成很慢（约 1 分钟/句），声纹用 MFCC 近似、未做保真对比；④indextts：IndexTTS-2，原生 22.05kHz 已自动降到 24k，声纹用 MFCC 近似、未做保真对比。切换引擎后请删掉 vo/cache/ 让旧缓存失效，四个引擎不要同时期望常驻显存（会互斥卸载）。",
    "ref_prep": "本机 Whisper 用的是 large-v3（非原版 turbo），识别吻合度判定更保守；语言现在按稿子自动判定，不会再出现中文稿配 en 识别的假成功。",
    "timeline": "本机用 Qwen3-ForcedAligner-0.6B 官方 PyTorch 版对齐，与原版 MLX 版是同一模型，结果应一致。",
}


STEPS = [
    {"id": "doctor", "name": "0 · 环境检查", "script": "doctor.py", "via_win": False,
     "desc": "检查 Python 包、ffmpeg、CUDA 与模型是否齐全。跑一遍再开工。", "params": []},
    {"id": "recorder", "name": "1 · 录音", "script": "recorder/server.py", "via_win": False,
     "page": "recorder", "desc": "启动录音页，逐条录参考、实时看底噪和信噪比。产物自动进 ref/raw/，不用手动整理。", "params": [
         P("list", "file", "--list", help="录音清单 JSON（留空用默认中文清单）"),
         P("out", "text", "--out", "ref/raw", None, "录音输出目录"),
     ]},
    {"id": "ref_prep", "name": "2 · 参考清理", "script": "ref_prep.py", "via_win": True,
     "desc": "去直流、高通、按需降噪/去混响、裁尾，产出干净的参考段和 like/。", "params": [
         P("reads", "files_multi", help="照稿念的录音（S1/S2…）；一键填充只挑这些", required=True),
         P("free", "files_multi", "--free", help="没稿子、随便说的录音（F*）；用识别结果当稿"),
         P("out", "text", "--out", help="输出目录（ref/）", required=True),
         P("script", "file", "--script", help="本项目的文字稿（用稿子助手拆好句；整段文字也会自动拆；别选文件夹）"),
         P("lang", "select", "--lang", "{{lang}}", ["zh", "en"], "语言"),
         P("top", "number", "--top", "3", None, "参考条数"),
         P("rate", "number", "--rate", help="语速倍率"),
         P("lufs", "number", "--lufs", "-23.0", None, "目标响度"),
         P("wpe", "flag", "--wpe", help="回声重时勾上，做 WPE 去混响"),
     ]},
    {"id": "lint", "name": "3 · 稿子检查", "script": "lint_script.py", "via_win": True,
     "desc": "【克隆前先做】按人话规矩查稿子：句长、成语、语气词、AI 腔等。文字里的毛病趁早改，改完再克隆，省得配完重配。", "params": [
         P("script", "file", help="本项目的文字稿（稿子助手生成，一键填充自动带入）", required=True),
         P("report", "text", "--report", help="检查报告 txt（一键填充默认存项目根 lint_report.txt，便于留档对比）"),
         P("cps", "number", "--cps", help="每秒字数阈值"),
         P("max_line", "number", "--max-line", help="单句最大字数"),
         P("max_breath", "number", "--max-breath", help="单口气最大字数"),
         P("idioms", "file", "--idioms", help="成语表"),
         P("tics", "file", "--tics", help="口头禅表"),
     ]},
    {"id": "voice", "name": "4 · 克隆配音", "script": "voice.py", "via_win": True,
     "desc": "逐句生成，每句多遍。参数与命令行完全一致，输出到 vo/takes/，选好的定稿进 vo/lines/。", "params": [
         P("script", "file", help="本项目的文字稿（一句一行，由稿子助手生成在项目文件夹），一键填充自动带入", required=True),
         P("out", "text", help="输出目录（vo/）", required=True),
         P("ref", "file", "--ref", help="参考段 wav"),
         P("takes", "number", "--takes", "{{takes}}", None, "每句遍数"),
         P("lang", "select", "--lang", "{{lang}}", ["zh", "en"], "语言"),
         P("hint", "text", "--hint", help="给 Whisper 的提示词"),
         P("like", "files_multi", "--like", help="像不像的对照真录音（可多选）"),
         P("voiceprint", "files_multi", "--voiceprint", help="声纹 wav（可多选）"),
         P("rate", "number", "--rate", help="语速倍率"),
         P("ref_tempo", "number", "--ref-tempo", "1.0", None, "参考变速"),
         P("save_voice", "text", "--save-voice", help="保存 voice.json 的目录"),
         P("voice", "file", "--voice", help="载入 voice.json"),
         P("voiceprint_only", "flag", "--voiceprint-only", help="只用声纹模式"),
         P("temperature", "number", "--temperature", help="采样温度"),
         P("chunk_words", "number", "--chunk-words", help="英文分块词数"),
         P("fit_rate", "flag", "--fit-rate", help="自动匹配语速"),
     ]},
    {"id": "audition", "name": "· 盲听挑句", "script": "audition/server.py", "via_win": False,
     "page": "audition", "desc": "工具页：在浏览器里打乱顺序、藏名字，从 vo/takes 里挑出最自然的那遍。", "params": [
         P("round", "dir", help="候选 wav 所在文件夹（如 vo/takes）", required=True, label="候选目录"),
     ]},
    {"id": "tempo", "name": "5 · 变速不变调", "script": "tempo.py", "via_win": True,
     "desc": "【可选后期】整体快一点/慢一点，不改音高。输入输出都是「配音目录」（含 lines/），不是 wav 文件。", "params": [
         P("src", "dir", help="输入配音目录（默认 vo/，里面要有 lines/）", required=True, label="输入配音目录"),
         P("dst", "dir", help="输出配音目录（默认 vo/fast；脚本会新建 lines/、align/、cache/）", required=True, label="输出配音目录"),
         P("tempo", "number", "--tempo", "1.07", None, "倍率（1.1 = 快 10%）"),
     ]},
    {"id": "align", "name": "6 · 对齐时间轴", "script": "timeline.py", "via_win": True,
     "desc": "【配合变速/停顿】给变速后的句子重新对齐，产出 align/ 供「停顿规整」用。不做变速/停顿可跳过。", "params": [
         P("script", "file", help="本项目的文字稿（稿子助手生成，一键填充自动带入）", required=True),
         P("voodir", "dir", help="变速后的配音目录（如 vo/fast，里面要有 lines/）", required=True, label="配音目录"),
         P("out", "text", help="输出对齐 json（如 vo/fast/tl_align.json）", required=True),
         P("speech_gap", "flag", "--speech-gap", help="停顿按听到的空白算（配合停顿规整，勾上）"),
     ]},
    {"id": "pace", "name": "7 · 停顿规整", "script": "pace.py", "via_win": True,
     "desc": "【可选后期】按对齐到的字时间重排静音，规整句内标点和句首句尾。输入输出都是「配音目录」。", "params": [
         P("src", "dir", help="输入配音目录（如 vo/fast，需先跑过「对齐时间轴」生成 align/）", required=True, label="输入配音目录"),
         P("dst", "dir", help="输出配音目录（默认 vo/paced）", required=True, label="输出配音目录"),
         P("report", "text", "--report", help="报告路径"),
         P("head", "number", "--head", help="片头秒"),
         P("tail", "number", "--tail", help="片尾秒"),
     ]},
    {"id": "timeline", "name": "8 · 最终时间轴", "script": "timeline.py", "via_win": True,
     "desc": "【收口·交付】把挑好的句子拼成整条旁白 vo/narration.wav，并给每个字标时间，产出 timeline.json。做到这一步旁白就能用了。", "params": [
         P("script", "file", help="本项目的文字稿（稿子助手生成，一键填充自动带入）", required=True),
         P("voodir", "dir", help="配音目录：没后期填 vo/、变速填 vo/fast、又规整填 vo/paced", required=True, label="配音目录"),
         P("out", "text", help="输出 timeline.json 路径", required=True),
         P("wav", "file", "--wav", "vo/narration.wav", None, "整条旁白成品的输出路径（必填，脚本把拼好的旁白写到这里）", required=True),
         P("speech_gap", "flag", "--speech-gap", help="配合停顿规整：句后停顿按听到的空白算"),
         P("lead", "number", "--lead", "1.6", None, "片头留白秒"),
         P("tail", "number", "--tail", "3.0", None, "片尾留白秒"),
         P("cps", "number", "--cps", "5.0", None, "中文每秒字"),
         P("wps", "number", "--wps", "2.6", None, "英文每秒词"),
         P("whole", "file", "--whole", help="整段对齐用的 wav"),
         P("pause_scale", "number", "--pause-scale", help="停顿缩放"),
     ]},
    {"id": "polyphone", "name": "· 多音字检查", "script": "polyphone.py", "via_win": True,
     "desc": "【可选质检】用 Whisper 给多音字逐处打分，标出疑似读错让你复核。输入是「最终时间轴」的 timeline.json + 整条旁白。", "params": [
         P("timeline", "file", help="timeline.json", required=True),
         P("wav", "file", help="对应的整条旁白 wav", required=True),
         P("out", "text", "--out", "polyphone", None, "输出目录"),
         P("expect", "file", "--expect", help="期望读法 JSON 文件（不是文本本身）"),
         P("margin", "number", "--margin", "1.0", None, "报疑的分数阈值"),
         P("lines", "text", "--lines", help="只查这些句号，逗号分隔"),
     ]},
    {"id": "fx", "name": "· 人声音效", "script": "fx.py", "via_win": True,
     "desc": "【可选】空谷回响 / 老式录音机 / 水下说话，三种预设。输入是整条旁白 wav。", "params": [
         P("kind", "select", help="预设", options=["canyon", "tape", "water", "all"], required=True),
         P("src", "file", help="输入 wav", required=True),
         P("dst", "text", help="输出 wav 路径", required=True),
         P("seed", "number", "--seed", help="随机种子"),
     ]},
]


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text("utf-8")))
        except Exception as e:
            print(f"[gui] 读配置失败，用默认值：{e}", file=sys.stderr)
    return cfg


def save_config(cfg):
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")


def run_env(cfg):
    env = os.environ.copy()
    for key, val in [("KAIKOU_COMFY_ROOT", cfg.get("comfy_root")),
                     ("KAIKOU_TTS_ENGINE", cfg.get("tts_engine") or "qwen"),
                     ("KAIKOU_TTS_MODEL", cfg.get("tts_model")),
                     ("KAIKOU_VOXCPM_MODEL", cfg.get("voxcpm_model")),
                     ("KAIKOU_LONGCAT_MODEL", cfg.get("longcat_model")),
                     ("KAIKOU_LONGCAT_TOKENIZER", cfg.get("longcat_tokenizer")),
                     ("KAIKOU_INDEXTTS_MODEL", cfg.get("indextts_model")),
                     ("KAIKOU_ALIGNER", cfg.get("aligner")),
                     ("KAIKOU_WHISPER", cfg.get("whisper"))]:
        if val:
            env[key] = val
    # 本地模型离线运行；用户可用额外环境变量覆盖
    env.setdefault("HF_HUB_OFFLINE", "1")
    for line in (cfg.get("env_extra") or "").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def project_root(cfg):
    p = Path(cfg.get("project_dir") or ROOT).expanduser()
    return p.resolve() if p.is_absolute() else (ROOT / p).resolve()


def resolve_input(value, cfg):
    """界面填的相对路径相对工作目录；绝对路径原样。"""
    s = str(value).strip()
    if not s:
        return s
    p = Path(s).expanduser()
    if not p.is_absolute():
        p = project_root(cfg) / p
    return str(p)


def list_drives():
    """列出本机所有可用盘符（Windows），供文件浏览器快捷跳转。"""
    import string
    if os.name != "nt":
        return ["/"]
    return [f"{c}:\\" for c in string.ascii_uppercase if Path(f"{c}:\\").exists()]


def safe_path(raw, cfg):
    """本地单机工具（只监听 127.0.0.1）：允许访问任意绝对路径；相对路径相对工作目录。"""
    s = unquote(str(raw)).strip()
    if not s:
        return None
    p = Path(s).expanduser()
    if not p.is_absolute():
        p = project_root(cfg) / p
    try:
        return p.resolve()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 工程（项目）管理：第一层是工程名，工程内再按声音引擎分层，方便同一稿子多引擎对比
#   projects/<工程>/script.txt                  （文字稿，全引擎共用）
#   projects/<工程>/<qwen|voxcpm|longcat|indextts>/vo/…  （各引擎自己的产物）
# 参考声音 ref/ 全局固定，不随工程/引擎切换。兼容旧格式 projects/<工程>/ 与
# projects/<引擎>/<工程>/，老工程不会被读丢。
# ---------------------------------------------------------------------------
def projects_root(cfg):
    """各工程文件夹的存放目录：projects_root 配置相对工作目录，绝对则原样。"""
    pr = Path(cfg.get("projects_root") or "projects").expanduser()
    return (pr if pr.is_absolute() else (project_root(cfg) / pr)).resolve()


def engine_name(cfg):
    """当前声音引擎名——工程目录的第二层，来自配置里的 tts_engine。"""
    e = (cfg.get("tts_engine") or "qwen").strip().lower() or "qwen"
    return re.sub(r"[^a-z0-9_-]", "_", e) or "qwen"


def project_base_dir(cfg, name=None):
    """某个工程的根目录：projects/<工程名>/（第一层是工程，不是引擎）。"""
    n = (name if name is not None else (cfg.get("active_project") or "")).strip()
    if not n:
        return None
    return (projects_root(cfg) / n).resolve()


def active_project_dir(cfg):
    """当前工程 + 当前引擎的产物目录：projects/<工程>/<引擎>/。没激活返回 None。
    产物永远落在工程内的引擎层；即使该引擎层还没建，也返回它的规范路径（调用方
    ensure_engine_dirs 会补建），绝不退回工程根，免得不同引擎串写到同一目录。
    兼容两种旧格式：projects/<工程>/（平铺，见 vo/）与 projects/<引擎>/<工程>/。"""
    base = project_base_dir(cfg)
    if not base:
        return None
    name = (cfg.get("active_project") or "").strip()
    eng = engine_name(cfg)
    if base.is_dir():
        # 新格式：工程根存在就用它的引擎层（哪怕还没建）
        if (base / eng).is_dir() or not (base / "vo").is_dir():
            return (base / eng).resolve()
        # 旧格式：工程根直接平铺着 vo/，没有引擎层
        return base.resolve()
    legacy = (projects_root(cfg) / eng / name)
    if legacy.is_dir():
        return legacy.resolve()
    return None


def ensure_engine_dirs(cfg):
    """当前工程 + 当前引擎的产物目录不存在就建好（切换引擎时调用）。"""
    base = project_base_dir(cfg)
    if not base:
        return None
    d = (base / engine_name(cfg)).resolve()
    for sub in ("vo", "vo/lines", "vo/takes", "polyphone"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


def project_script_path(cfg):
    """这一期工程的正式稿路径：projects/<工程>/script.txt（各引擎共用一份文字），
    没工程退回工作目录根的 script.txt。稿子助手拆句后默认存这里。"""
    base = project_base_dir(cfg)
    target = (base / "script.txt") if base else (project_root(cfg) / "script.txt")
    return _rel(target, project_root(cfg))


def _proj_rel(p, cfg):
    """工程目录里的路径转成相对「工作目录」的字符串，供界面填入（resolve_input 能解析）。"""
    try:
        return str(Path(p).resolve().relative_to(project_root(cfg)))
    except ValueError:
        return str(p)


def _valid_project_name(name):
    n = (name or "").strip()
    if not n or n in (".", "..") or "/" in n or "\\" in n or ":" in n:
        return False, "工程名不能为空，也不能含 / \\ : 等字符"
    if n.startswith("."):
        return False, "工程名不要以 . 开头"
    return True, ""


def project_list(cfg):
    """列出所有工程（第一层 projects/<工程>/），并标出每个工程已建了哪些引擎子目录。"""
    all_root = projects_root(cfg)
    known = ("qwen", "voxcpm", "longcat", "indextts")
    cur_eng = engine_name(cfg)
    active = cfg.get("active_project", "") or ""
    stale, stale_in = "", []
    if active and not active_project_dir(cfg):
        stale, active = active, ""

    out, seen = [], set()
    if all_root.is_dir():
        for d in sorted(all_root.iterdir(), key=lambda x: x.name.lower()):
            if not d.is_dir() or d.name.startswith("."):
                continue
            # 兼容旧格式 projects/<引擎>/<工程>：第一层的引擎名不是工程，
            # 把它的子目录当工程列出来（标 legacy）。
            if d.name in known:
                for sd in sorted(d.iterdir(), key=lambda x: x.name.lower()):
                    if sd.is_dir() and not sd.name.startswith(".") and sd.name not in seen:
                        seen.add(sd.name)
                        out.append({"name": sd.name,
                                    "scripts": [q.name for q in sd.glob("*.txt")][:5],
                                    "has_vo": (sd / "vo").is_dir(),
                                    "has_timeline": (sd / "timeline.json").is_file(),
                                    "engines": [], "active": sd.name == active, "legacy": True})
                continue
            if d.name in seen:
                continue
            seen.add(d.name)
            engines_here = [x.name for x in sorted(d.iterdir(), key=lambda x: x.name.lower())
                            if x.is_dir() and x.name in known]
            scripts = [q.name for q in d.glob("*.txt")]
            ed = d / cur_eng
            if ed.is_dir():
                scripts += [q.name for q in ed.glob("*.txt")]
            out.append({"name": d.name, "scripts": scripts[:5],
                        "has_vo": (ed / "vo").is_dir() or (d / "vo").is_dir(),
                        "has_timeline": (ed / "timeline.json").is_file() or (d / "timeline.json").is_file(),
                        "engines": engines_here, "active": d.name == active, "legacy": False})
    if stale:
        base = all_root / stale
        if base.is_dir():
            stale_in = sorted(x.name for x in base.iterdir() if x.is_dir() and x.name in known)
        if all_root.is_dir():
            for ed in all_root.iterdir():
                if ed.is_dir() and ed.name in known and (ed / stale).is_dir() and ed.name not in stale_in:
                    stale_in.append(ed.name)
    ap = active_project_dir(cfg)
    return {"root": str(all_root), "all_root": str(all_root), "engine": cur_eng,
            "engines": list(known), "legacy": [],
            "active": active, "active_dir": str(ap) if ap else "",
            "stale_active": stale, "stale_in": stale_in,
            "projects": out}


def init_project(cfg, name, script_text=None, script_path=None):
    """新建工程：建 projects/<工程>/ 及其当前引擎子目录，放入文字稿，并设为当前工程。"""
    ok, err = _valid_project_name(name)
    if not ok:
        return None, err
    base = (projects_root(cfg) / name).resolve()
    if base.exists():
        return None, f"工程「{name}」已存在（projects 目录下）"
    d = (base / engine_name(cfg)).resolve()
    try:
        for sub in ("vo", "vo/lines", "vo/takes", "polyphone"):
            (d / sub).mkdir(parents=True, exist_ok=False)
    except Exception as e:
        return None, f"创建工程目录失败：{e}"
    # 稿子放工程根，各引擎共用同一份文字，方便对比不同声音引擎
    written = ""
    try:
        if script_text and script_text.strip():
            lines = split_script_lines(script_text, cfg.get("lang", "zh"))
            (base / "script.txt").write_text("\n".join(lines) + "\n", "utf-8")
            written = _proj_rel(base / "script.txt", cfg)
        elif script_path:
            sp = safe_path(script_path, cfg)
            if sp and sp.is_file():
                import shutil
                shutil.copyfile(sp, base / "script.txt")
                written = _proj_rel(base / "script.txt", cfg)
    except Exception as e:
        return None, f"写入文字稿失败：{e}"
    cfg["active_project"] = name
    save_config(cfg)
    return {"name": name, "engine": engine_name(cfg), "dir": _proj_rel(d, cfg),
            "script": written, "config": cfg}, None


def activate_project(cfg, name):
    """切换当前工程（空字符串 = 回到未初始化状态）。工程按名字找，与引擎无关。"""
    if name:
        ok, err = _valid_project_name(name)
        if not ok:
            return None, err
        if not (projects_root(cfg) / name).is_dir() and not any(
                (projects_root(cfg) / e / name).is_dir() for e in ("qwen", "voxcpm", "longcat", "indextts")):
            return None, f"找不到工程「{name}」"
    cfg["active_project"] = name
    ensure_engine_dirs(cfg)
    save_config(cfg)
    return {"active": name, "projects": project_list(cfg)}, None


# ---------------------------------------------------------------------------
# 帮用户把「不会填」变成「点一下」
# ---------------------------------------------------------------------------
def split_script_lines(text, lang="zh"):
    """整段文字 -> 一句一行。保留 [段落] / {念法=>字幕} / 行尾 | 0.4 语法。"""
    out = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("[") or line.startswith("{"):
            out.append(line)
            continue
        parts = [p.strip() for p in re.split(r"(?<=[。？！；!?])\s*", line) if p.strip()]
        out.extend(parts or [line])
    return out


def _rel(p, root):
    try:
        return str(Path(p).resolve().relative_to(root))
    except ValueError:
        return str(p)


def discover(cfg):
    """扫工作目录里已有的稿子/录音/产物，给出可一键填充的路径。

    有激活工程时：文字稿从工程根 projects/<工程>/ 取（各引擎共用），
    各阶段产物(vo/timeline/polyphone)从 projects/<工程>/<引擎>/ 取，
    参考声音(ref/、ref/raw/、ref/like/)仍是全局固定的。
    """
    root = project_root(cfg)
    proj = active_project_dir(cfg)          # 产物目录：projects/<工程>/<引擎>/
    base = project_base_dir(cfg)            # 工程根：projects/<工程>/（稿子在这里）
    d = {"scripts": [], "raw_wavs": [], "raw_txts": [], "like_wavs": [],
         "ref_wavs": [], "vo_wavs": [], "vo_takes": [], "timelines": [], "dirs": [],
         "project": (cfg.get("active_project") or ""),
         "project_dir": _proj_rel(proj, cfg) if proj else "",
         "project_base": _proj_rel(base, cfg) if base else ""}
    # 全局固定的参考声音：始终从工作目录的 ref/ 取
    global_patterns = [
        ("ref/*.txt", "scripts"),
        ("ref/raw/*.wav", "raw_wavs"), ("ref/raw/*.txt", "raw_txts"),
        ("ref/like/*.wav", "like_wavs"), ("ref/*.wav", "ref_wavs"),
    ]
    # 文字稿目录（工程根，各引擎共用）；产物目录（当前引擎子目录）
    script_scope = base if base else root
    prod_scope = proj if proj else root
    script_patterns = [("*.txt", "scripts")]
    prod_patterns = [
        ("vo/*.wav", "vo_wavs"), ("vo/takes/*.wav", "vo_takes"),
        ("timeline.json", "timelines"), ("vo/timeline.json", "timelines"),
    ]

    def script_rank(v):
        n = Path(v).name.lower()
        # 测试/临时/副本文件排最后；正式稿子排最前
        bad = n.startswith(("_test", "_probe", "test_", "tmp", "~")) or \
              any(k in n for k in ("副本", "copy", " backup", "(1)", " - 副本"))
        good = n in ("script.txt", "script_zh.txt", "script_en.txt") or n.startswith("script")
        # 工程根里的 script.txt / ref/ 下的稿子是正式稿，优先于根目录草稿
        vp = Path(v).as_posix()
        pb = _proj_rel(base, cfg).replace("\\", "/") if base else ""
        in_proj = bool(base) and vp.startswith(pb + "/") and vp.count("/") == pb.count("/") + 1 and n == "script.txt"
        in_ref = vp.startswith("ref/")
        # 工程里的 script.txt 是这一期正稿，优先级最高（比 ref/ 下历史稿还高）
        return (1 if bad else 0, 0 if good else 1,
                0 if in_proj and not bad else (1 if in_ref and not bad else 2), n)

    for scope, pats in ((root, global_patterns), (script_scope, script_patterns), (prod_scope, prod_patterns)):
        for pat, key in pats:
            found = sorted(scope.glob(pat), key=lambda x: script_rank(_rel(x, root)) if key == "scripts" else x.name.lower())
            for q in found[:300]:
                v = _rel(q, root)
                if v not in d[key]:
                    d[key].append(v)
    # 目录：ref 系列全局；vo 系列从产物目录取
    for name in ("ref", "ref/raw", "ref/like"):
        if (root / name).is_dir():
            d["dirs"].append(name)
    for name in ("vo", "vo/takes", "vo/fast", "vo/paced", "vo/final", "vo/main"):
        cand = prod_scope / name
        if cand.is_dir():
            v = _rel(cand, root)
            if v not in d["dirs"]:
                d["dirs"].append(v)
    # 合并后统一排序：正式稿子优先，测试/临时文件沉底
    d["scripts"] = sorted(d["scripts"], key=script_rank)
    return d


def detect_lang(text):
    """按稿子里汉字数量判断语言：明显是中文就返回 zh，否则 en。
    目的：全局 lang 与每一步的 lang 是两套值，前端缓存旧值容易错配（中文稿配 en 识别，
    吻合度全 0、找不到参考段）。运行前强制按稿子内容覆盖，avoid silent failure。"""
    zh = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    return "zh" if zh > 20 else "en"


def effective_lang(step, params, cfg):
    """对带「稿子 + 语言」的步骤，按稿子内容给出应该用的语言；没有稿子则用配置里的默认。"""
    if not any(p["key"] == "lang" for p in step["params"]):
        return None
    sc = params.get("script") or params.get("scr_source") or ""
    if not sc:
        return params.get("lang") or cfg.get("lang", "zh")
    try:
        p = Path(resolve_input(sc, cfg))
        if p.is_file() and p.suffix.lower() in (".txt", ".md"):
            return detect_lang(p.read_text("utf-8"))
    except Exception:
        pass
    return params.get("lang") or cfg.get("lang", "zh")


def recording_index(cfg):
    """读录音清单（list_zh.json / list_en.json），按 wav 文件名前缀给出每条录音的用途：
    S*=照稿念（有文字稿）、R*=房间声、V*=对照句（不进参考）、F*=随便说（无稿，走 --free）。
    一键填充据此分类，避免把没有稿子的 R1/F/V 当成照稿录音塞给 reads。"""
    idx = {}
    root = project_root(cfg)
    d = discover(cfg)
    lang_dir = cfg.get("lang", "zh")
    candidates = [root / "tools" / "recorder" / f"list_{lang_dir}.json",
                  root / "tools" / "recorder" / "list_zh.json",
                  root / "tools" / "recorder" / "list_en.json"]
    # 从已发现的录音反推前缀 -> 用途（清单文件缺失时也能工作）
    for rel in d.get("raw_wavs", []):
        key = Path(rel).name.split("_")[0].upper()
        if key.startswith("S"):
            idx[rel] = "read"      # 照稿念
        elif key.startswith("R"):
            idx[rel] = "room"      # 房间声
        elif key.startswith("V"):
            idx[rel] = "compare"   # 对照句，不进参考
        elif key.startswith("F"):
            idx[rel] = "free"      # 随便说，无稿
        else:
            idx[rel] = "read"
    # 清单存在时按 text/lines/prompts 字段校正（更准确）
    for path in candidates:
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text("utf-8"))
            items = {}
            for it in data.get("items", []):
                k = str(it.get("key", "")).upper()
                kind = "read" if it.get("type") == "read" else (
                    "room" if it.get("type") == "room" else
                    "free" if it.get("type") == "free" else "other")
                # V 对照句标 compare，即使 type=read 也不进参考
                if k == "V" or "对照" in str(it.get("title", "")):
                    kind = "compare"
                items[k] = kind
            for rel, prefix in list(idx.items()):
                key = Path(rel).name.split("_")[0].upper()
                if key in items:
                    idx[rel] = items[key]
            break
        except Exception:
            continue
    return idx


def autofill(step_id, cfg):
    """按步骤给出建议参数；只填探测到的，不覆盖用户已有输入由前端决定。

    有激活工程时：稿子带工程前缀（projects/<工程>/script.txt），产物带工程+引擎
    前缀（如 projects/我的工程/qwen/vo），参考声音 ref/ 始终全局固定不带前缀。
    """
    d = discover(cfg)
    first = lambda k: d[k][0] if d.get(k) else ""
    proj = active_project_dir(cfg)
    pre = _proj_rel(proj, cfg) if proj else ""
    def hasdir(name):
        """判断工程内某个标准目录是否存在（d["dirs"] 存的是相对工作目录的路径）。"""
        return pout(name).replace("/", "\\") in d["dirs"] or pout(name) in d["dirs"]
    def pout(name):
        """工程内的产物路径（相对工作目录）。"""
        return f"{pre}/{name}" if pre else name
    s = {}
    if step_id == "ref_prep":
        # 只把「照稿念」(S*) 的录音放进 reads；R1 房间声、V 对照句、F 随便说都不该进参考。
        kinds = recording_index(cfg)
        s["reads"] = [w for w in d["raw_wavs"] if kinds.get(w) == "read"]
        s["free"] = [w for w in d["raw_wavs"] if kinds.get(w) == "free"]
        s["out"] = "ref"
        sc = first("scripts")
        if not sc and d["raw_txts"]:
            sc = d["raw_txts"][0]
        if sc:
            s["script"] = sc
            # 语言按稿子内容自动判定，避免中文稿配 en 识别导致吻合度全 0
            try:
                p = Path(resolve_input(sc, cfg))
                if p.is_file():
                    s["lang"] = detect_lang(p.read_text("utf-8"))
            except Exception:
                pass
    elif step_id == "voice":
        if first("scripts"):
            sc = first("scripts")
            s["script"] = sc
            try:
                p = Path(resolve_input(sc, cfg))
                if p.is_file():
                    s["lang"] = detect_lang(p.read_text("utf-8"))
            except Exception:
                pass
        s["out"] = pout("vo")
        names = [Path(x).name for x in d["ref_wavs"]]
        if "ref.wav" in names:
            s["ref"] = "ref/ref.wav"
        elif d["ref_wavs"]:
            s["ref"] = d["ref_wavs"][0]
        if "ref/like" in d["dirs"]:
            s["like"] = "ref/like"
    elif step_id == "timeline":
        # 收口步骤：配音目录取「最后完成的那一级」——规整 > 变速 > 原版，
        # 这样无论用户做没做后期，一键填充都能指向正确的目录。
        s["script"] = first("scripts")
        voodir = "vo"
        for cand in ("vo/fast", "vo/paced"):
            if hasdir(cand):
                voodir = cand
        s["voodir"] = pout(voodir)
        s["out"] = pout("timeline.json")
        # 成品输出路径：脚本会把拼好的旁白写到这里，必填，一键填充始终带出工程内路径
        s["wav"] = pout("vo/narration.wav")
        # 做过停顿规整就勾上 speech-gap（停顿按听到的空白算）
        s["speech_gap"] = hasdir("vo/paced")
    elif step_id == "align":
        # 变速后的中间对齐：输入 vo/fast，输出 tl_align.json 供停顿规整用
        s["script"] = first("scripts")
        s["voodir"] = pout("vo/fast" if hasdir("vo/fast") else "vo")
        s["out"] = pout("vo/fast/tl_align.json")
        s["speech_gap"] = True
    elif step_id == "polyphone":
        s["timeline"] = first("timelines")
        wav = next((x for x in d["vo_wavs"] if "narration" in x), "")
        s["wav"] = wav or first("vo_wavs")
    elif step_id == "lint":
        s["script"] = first("scripts")
        # 检查报告默认存到项目根，便于改稿前后对比留档
        s["report"] = pout("lint_report.txt")
    elif step_id == "tempo":
        # 变速是流水线第一步：vo/ → vo/fast。src/dst 都是「配音目录」（含 lines/），
        # 不是 wav 文件！填 wav 会被当成目录建出一堆空文件夹。
        s["src"] = pout("vo" if hasdir("vo") else "")
        s["dst"] = pout("vo/fast")
    elif step_id == "pace":
        # 停顿规整是流水线第三步：vo/fast → vo/paced（需先做过「对齐时间轴」）。
        # 输入不能取 vo/paced，否则输入输出相同会覆盖自己。
        s["src"] = pout("vo/fast" if hasdir("vo/fast") else "vo")
        s["dst"] = pout("vo/paced")
    elif step_id == "fx":
        # fx.py 的 src 是单条旁白 wav，dst 是输出 wav 文件
        wav = next((x for x in d["vo_wavs"] if "narration" in x), "")
        s["src"] = wav or first("vo_wavs")
        s["dst"] = pout("vo/narration_fx.wav")
    elif step_id == "audition":
        s["round"] = pout("vo/takes") if hasdir("vo/takes") else ""
    elif step_id == "recorder":
        s["out"] = "ref/raw"  # 录音是全局固定的参考声音，不随工程走
    return s


def validate_run(step, params, cfg):
    """运行前拦截最常见的填错：必填缺失、选成文件夹、稿子没拆句。"""
    errs = []
    for spec in step["params"]:
        if not spec.get("required"):
            continue
        key = spec["key"]
        v = params.get(key)
        if v is None or v == "" or v == []:
            errs.append(f"必填项「{key}」还没填")
            continue
        if spec["kind"] in ("file", "files_multi"):
            # 最终时间轴的 wav 是「成品输出路径」，跑完才生成，不存在是正常的
            if step["id"] == "timeline" and key == "wav":
                continue
            for x in (v if isinstance(v, list) else [v]):
                p = Path(resolve_input(x, cfg))
                if not p.exists():
                    errs.append(f"「{key}」找不到：{x}")
                elif spec["kind"] == "file" and p.is_dir():
                    errs.append(f"「{key}」选成了文件夹，请选具体文件：{x}")
    if step["id"] == "ref_prep":
        sc = params.get("script")
        if sc:
            p = Path(resolve_input(sc, cfg))
            if p.is_dir():
                errs.append("对照稿选成了文件夹。请在上方「稿子助手」里选这个文件夹，自动拆句生成 txt。")
            elif p.suffix.lower() not in (".txt", ".md"):
                errs.append("对照稿必须是 .txt 文本文件，不能是 wav 或文件夹。")
            else:
                # 整段文字稿无需拦截：ref_prep.py 会自动按句末标点拆句。
                # 语言错配由 /api/run 运行时按稿子内容强制纠正，这里不拦死。
                try:
                    p.read_text("utf-8")
                except Exception as e:
                    errs.append(f"对照稿读不了：{e}")
        reads = params.get("reads") or []
        for x in (reads if isinstance(reads, list) else [reads]):
            p = Path(resolve_input(x, cfg))
            if p.is_file() and p.suffix.lower() not in (".wav", ".mp3", ".m4a", ".flac"):
                errs.append(f"录音不是音频文件：{x}")
    return errs


# ---------------------------------------------------------------------------
# 任务调度
# ---------------------------------------------------------------------------
JOB_SEQ = itertools.count(1)
JOBS = {}
JLOCK = threading.Lock()
SERVICES = {}
SLOCK = threading.Lock()


def _reader(proc, rec):
    for line in proc.stdout:
        with JLOCK:
            rec["log"].append(line.rstrip("\r\n"))
            if len(rec["log"]) > 4000:
                rec["log"] = rec["log"][-3000:]


def _run_job(rec):
    try:
        rec["proc"] = subprocess.Popen(
            rec["cmd"], cwd=rec["cwd"], env=rec["env"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        t = threading.Thread(target=_reader, args=(rec["proc"], rec), daemon=True)
        t.start()
        code = rec["proc"].wait()
        t.join(timeout=2)
        with JLOCK:
            rec["exit"] = code
            rec["status"] = "done" if code == 0 else "error"
            rec["end"] = time.time()
    except Exception as e:
        with JLOCK:
            rec["log"].append(f"[启动失败] {e}")
            rec["exit"] = -1
            rec["status"] = "error"
            rec["end"] = time.time()


def start_job(cmd, cwd, env, label):
    jid = str(next(JOB_SEQ))
    rec = {"id": jid, "label": label, "cmd": cmd, "cwd": str(cwd), "env": env,
           "status": "running", "log": [], "exit": None,
           "start": time.time(), "end": None, "proc": None}
    with JLOCK:
        JOBS[jid] = rec
    threading.Thread(target=_run_job, args=(rec,), daemon=True).start()
    return jid


PATHLIKE_KEYS = {"out", "voodir", "dst", "report", "save_voice", "round"}


def build_args(step, params, cfg):
    args = []
    for spec in step["params"]:
        key = spec["key"]
        val = params.get(key)
        if spec["kind"] == "flag":
            if val:
                args.append(spec["flag"])
            continue
        if val is None or val == "" or val == []:
            continue
        # 凡是带 flag 的参数一律显式传值，不要因为"界面值==默认值"就省略：
        # 脚本 argparse 自己的默认值常常和界面/配置值不一致
        # （lang：界面 zh、脚本默认 en；takes：配置 1、脚本默认 4），
        # 省略会悄悄退回脚本默认值。踩过两个坑了，不再做这个"优化"。
        vals = val if isinstance(val, list) else [val]
        pathlike = spec["kind"] in ("file", "files_multi", "dir") or key in PATHLIKE_KEYS
        for x in vals:
            if spec["flag"]:
                args.append(spec["flag"])
            args.append(resolve_input(x, cfg) if pathlike else str(x))
    return args


def _listeners_on(port):
    """找出占用本地端口的进程 PID（含 GUI 重启前遗留的旧服务）。psutil 不可用时返回空。"""
    pids = set()
    try:
        import psutil
        for c in psutil.net_connections(kind="inet"):
            if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr[1] == port and c.pid:
                pids.add(c.pid)
    except Exception:
        pass
    return pids


def _free_port(port, keep_proc=None):
    """杀掉占用端口的旧工具页服务——不能只信内存里的 SERVICES：GUI 重启后旧进程还在，
    新服务绑不上端口，浏览器却连到旧的那个（表现为「打开的不是候选目录的声音」）。"""
    try:
        import psutil
    except ImportError:
        return
    for pid in _listeners_on(port):
        if keep_proc is not None and pid == keep_proc.pid:
            continue
        if pid == os.getpid():
            continue
        try:
            p = psutil.Process(pid)
            p.terminate()
            try:
                p.wait(timeout=2)
            except Exception:
                p.kill()
        except Exception:
            pass


def start_service(cmd, cwd, env, name, port):
    with SLOCK:
        old = SERVICES.get(name)
        if old and old["proc"].poll() is None:
            old["proc"].terminate()
        # 关键：连 GUI 重启前遗留、已不在 SERVICES 里的旧服务一起清掉
        _free_port(port)
        proc = subprocess.Popen(
            cmd, cwd=str(cwd), env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # 等新进程真正占上端口（最多 5 秒）；占不上就说明被别的进程抢了，报错而不是假装成功
        deadline = time.time() + 5
        while time.time() < deadline and proc.poll() is None:
            if proc.pid in _listeners_on(port):
                break
            time.sleep(0.15)
        else:
            try:
                proc.terminate()
            except Exception:
                pass
            raise RuntimeError(f"工具页端口 {port} 启动失败：可能仍被旧进程占用，请重试一次")
        SERVICES[name] = {"proc": proc, "port": port, "start": time.time()}
    return f"http://127.0.0.1:{port}"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "KaikouGUI/1.0"

    def log_message(self, fmt, *a):
        print("[http] " + (fmt % a), file=sys.stderr)

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        u = urlparse(self.path)
        path, q = u.path, parse_qs(u.query)
        cfg = load_config()

        if path == "/":
            return self._serve_static("index.html")
        if path.startswith("/static/"):
            return self._serve_static(path[len("/static/"):])

        if path == "/api/meta":
            steps = []
            for s in STEPS:
                x = dict(s)
                params = []
                for p in s["params"]:
                    q = dict(p, label=p.get("label") or PLABELS.get(p["key"], p["key"]),
                             advanced=p["key"] in ADVANCED_KEYS)
                    pk, ex = field_hint(s["id"], p["key"])
                    # 目录/文件参数即使前端没写死 kind，也补一个 pathkind 给前端渲染浏览按钮
                    q["pathkind"] = pk or (p["kind"] if p["kind"] in ("file", "dir", "files_multi") else None)
                    q["example"] = ex
                    params.append(q)
                x["params"] = params
                x["guide"] = STEP_GUIDE.get(s["id"], "")
                x["why"] = STEP_WHY.get(s["id"], "")
                x["fidelity"] = STEP_FIDELITY.get(s["id"], "")
                steps.append(x)
            fields = []
            for f in CONFIG_FIELDS:
                q = dict(f)
                pk, ex = field_hint("", f["key"])
                q["pathkind"] = f.get("pathkind") or pk
                q["example"] = ex or f.get("help", "")
                fields.append(q)
            return self._json({"config": cfg, "config_fields": fields,
                               "steps": steps, "root": str(ROOT),
                               "projects": project_list(cfg), "discover": discover(cfg)})
        if path == "/api/projects":
            return self._json(project_list(cfg))
        if path == "/api/discover":
            return self._json(discover(cfg))
        if path == "/api/autofill":
            step_id = q.get("step", [""])[0]
            return self._json(autofill(step_id, cfg))
        if path == "/api/config":
            return self._json(cfg)
        if path == "/api/doctor":
            py = cfg.get("python") or sys.executable
            jid = start_job([py, str(HERE / "doctor.py")], ROOT, run_env(cfg), "环境检查")
            return self._json({"job": jid})
        if path == "/api/job":
            jid = q.get("id", [""])[0]
            since = int(q.get("since", ["0"])[0])
            with JLOCK:
                rec = JOBS.get(jid)
                if not rec:
                    return self._json({"error": "没有这个任务"}, 404)
                out = {"id": jid, "label": rec["label"], "status": rec["status"],
                       "exit": rec["exit"], "start": rec["start"], "end": rec["end"],
                       "lines": rec["log"][since:], "total": len(rec["log"])}
            return self._json(out)
        if path == "/api/services":
            with SLOCK:
                return self._json({k: {"port": v["port"],
                                       "alive": v["proc"].poll() is None}
                                   for k, v in SERVICES.items()})
        if path == "/api/browse":
            raw = q.get("path", [""])[0]
            base = safe_path(raw, cfg) if raw else project_root(cfg)
            if base is None or not base.exists():
                return self._json({"error": "路径不存在或越界"}, 400)
            if base.is_file():
                base = base.parent
            items = []
            try:
                for c in sorted(base.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
                    if c.name.startswith("."):
                        continue
                    items.append({"name": c.name, "dir": c.is_dir(),
                                  "size": c.stat().st_size if c.is_file() else 0,
                                  "path": str(c)})
            except Exception as e:
                return self._json({"error": str(e)}, 400)
            return self._json({"path": str(base), "parent": str(base.parent),
                               "drives": list_drives(), "items": items})
        if path == "/api/file":
            raw = q.get("path", [""])[0]
            p = safe_path(raw, cfg)
            if p is None or not p.is_file():
                return self._json({"error": "文件不存在或越界"}, 404)
            ext = p.suffix.lower()
            types = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
                     ".flac": "audio/flac", ".ogg": "audio/ogg", ".json": "application/json",
                     ".txt": "text/plain; charset=utf-8", ".md": "text/markdown; charset=utf-8",
                     ".tsv": "text/plain; charset=utf-8", ".png": "image/png", ".jpg": "image/jpeg"}
            dtype = types.get(ext, "application/octet-stream")
            try:
                data = p.read_bytes()
            except Exception as e:
                return self._json({"error": str(e)}, 400)
            return self._send(200, data, dtype)
        if path == "/api/doc":
            name = q.get("name", ["SKILL.md"])[0]
            base = project_root(cfg)
            p = base / name if not Path(name).is_absolute() else Path(name)
            try:
                p = p.resolve()
                p.relative_to(base)
            except Exception:
                return self._json({"error": "文档不存在"}, 404)
            if not p.is_file():
                return self._json({"error": "文档不存在"}, 404)
            return self._json({"name": name, "text": p.read_text("utf-8")})
        return self._json({"error": "未知接口"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        path = u.path
        cfg = load_config()

        if path == "/api/config":
            body = self._body()
            old_engine = engine_name(cfg)
            cfg.update({k: v for k, v in body.items() if k in DEFAULT_CONFIG})
            # 新层级 projects/<工程>/<引擎>/：换引擎是同一工程内的另一层，
            # 工程保持激活，只补建新引擎的产物目录（各引擎互不覆盖）。
            if engine_name(cfg) != old_engine and cfg.get("active_project"):
                ensure_engine_dirs(cfg)
            save_config(cfg)
            return self._json({"ok": True, "config": cfg})

        if path == "/api/project/init":
            body = self._body()
            name = body.get("name") or ""
            text = body.get("text")
            sp = body.get("script_path") or ""
            r, err = init_project(cfg, name, script_text=text, script_path=sp)
            if err:
                return self._json({"error": err}, 400)
            return self._json(r)

        if path == "/api/project/activate":
            body = self._body()
            r, err = activate_project(cfg, body.get("name") or "")
            if err:
                return self._json({"error": err}, 400)
            return self._json(r)

        if path == "/api/script/split":
            body = self._body()
            src = body.get("path") or ""
            text = body.get("text")
            sp = safe_path(src, cfg) if src else None
            if not text and (sp is None or not sp.is_file()):
                return self._json({"error": "请先选择一个 txt 稿子文件"}, 400)
            if text is None:
                try:
                    text = sp.read_text("utf-8")
                except Exception as e:
                    return self._json({"error": f"读取失败：{e}"}, 400)
            lines = split_script_lines(text, cfg.get("lang", "zh"))
            # 默认存到当前工程的根目录（script.txt）；没工程则工作目录根。
            out = body.get("out") or project_script_path(cfg)
            if out:
                op = safe_path(out, cfg)
                if op is None:
                    return self._json({"error": "保存路径越界"}, 400)
                if op.suffix.lower() != ".txt":
                    op = op.with_suffix(".txt")
                op.parent.mkdir(parents=True, exist_ok=True)
                op.write_text("\n".join(lines) + "\n", "utf-8")
                saved = _rel(op, project_root(cfg))
            else:
                saved = ""
            return self._json({"lines": lines, "count": len(lines),
                               "saved": saved, "path": saved})

        if path == "/api/mkdir":
            # 文件浏览器里新建文件夹：在当前浏览目录下建一个子目录，建完刷新列表
            body = self._body()
            parent = body.get("parent") or ""
            name = (body.get("name") or "").strip()
            base = safe_path(parent, cfg) if parent else project_root(cfg)
            if base is None or not base.exists() or not base.is_dir():
                return self._json({"error": "当前目录不存在"}, 400)
            if not name or name in (".", "..") or "/" in name or "\\" in name:
                return self._json({"error": "文件夹名不合法（不能含 / 或 \\）"}, 400)
            target = base / name
            if target.exists():
                return self._json({"error": "同名文件或文件夹已存在"}, 400)
            try:
                target.mkdir()
            except Exception as e:
                return self._json({"error": f"创建失败：{e}"}, 400)
            return self._json({"ok": True, "path": str(target)})

        if path == "/api/run":
            body = self._body()
            step = next((s for s in STEPS if s["id"] == body.get("step")), None)
            if not step:
                return self._json({"error": "未知步骤"}, 400)
            params = body.get("params") or {}
            errs = validate_run(step, params, cfg)
            if errs:
                return self._json({"error": "；".join(errs), "errors": errs}, 400)
            # 语言自动判定：按稿子内容强制覆盖 lang，避免前端缓存的旧值/全局默认与稿子错配。
            lang_note = ""
            want = effective_lang(step, params, cfg)
            if want and any(p["key"] == "lang" for p in step["params"]):
                old = params.get("lang")
                if old in ("{{lang}}", None, ""):
                    old = cfg.get("lang")
                if old != want:
                    lang_note = f"语言已按稿子自动纠正为 {want}（原 {old}）。"
                params["lang"] = want
            py = cfg.get("python") or sys.executable
            script = HERE / step["script"]
            cmd = [py]
            if step.get("via_win"):
                cmd.append(str(HERE / "win.py"))
            cmd.append(str(script))
            cmd += build_args(step, params, cfg)
            jid = start_job(cmd, project_root(cfg), run_env(cfg), step["name"])
            return self._json({"job": jid, "cmd": cmd, "lang_note": lang_note})

        if path == "/api/service":
            body = self._body()
            step = next((s for s in STEPS if s["id"] == body.get("step")), None)
            if not step or "page" not in step:
                return self._json({"error": "未知工具页"}, 400)
            params = body.get("params") or {}
            py = cfg.get("python") or sys.executable
            cmd = [py, str(HERE / step["script"])]
            cmd += build_args(step, params, cfg)
            port = int(cfg.get("recorder_port" if step["page"] == "recorder" else "audition_port"))
            url = start_service(cmd, project_root(cfg), run_env(cfg), step["page"], port)
            return self._json({"url": url, "port": port})

        if path == "/api/service/stop":
            body = self._body()
            name = body.get("page")
            with SLOCK:
                svc = SERVICES.get(name)
                if svc and svc["proc"].poll() is None:
                    svc["proc"].terminate()
            return self._json({"ok": True})

        return self._json({"error": "未知接口"}, 404)

    def _serve_static(self, name):
        p = (STATIC / name).resolve()
        try:
            p.relative_to(STATIC.resolve())
        except ValueError:
            return self._json({"error": "越界"}, 403)
        if not p.is_file():
            return self._json({"error": "找不到页面"}, 404)
        types = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
        return self._send(200, p.read_bytes(), types.get(p.suffix, "application/octet-stream"))


def main():
    ap = argparse.ArgumentParser(description="开口 · 可视化控制台")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    STATIC.mkdir(exist_ok=True)
    cfg = load_config()
    if not CONFIG_PATH.exists():
        save_config(cfg)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"开口控制台已启动：http://{a.host}:{a.port}")
    print(f"工作目录：{project_root(cfg)}")
    print(f"Python：{cfg['python']}")
    print("按 Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        srv.shutdown()


if __name__ == "__main__":
    main()
