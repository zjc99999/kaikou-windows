---
name: kaikou
description: 开口：用开源模型克隆自己的声音，配出听不出 AI 味的旁白。一整条流程：录底噪和预处理、分场景录参考、本地克隆（Qwen3-TTS / VoxCPM / LongCat）、每句配几遍让另一个 AI 回听挑选、把稿子改成人话、变速和停顿响度规整，外加空谷回响、老录音机、水下这类人声音效。Use when the user wants voice cloning, a cloned voice-over or narration, 声音克隆, 克隆配音, AI 配音去 AI 味, 口播稿改成人话, natural-sounding TTS narration, or voice effects like echo, old tape or underwater.
---

# 开口

开源的克隆模型已经很强了，可同一个人、同一个模型，做出来的效果可以相差非常远。
差距在流程里：录音的环境、参考的讲法、挑哪一遍、稿子怎么写、后期怎么收。AI 味不光藏在字里，还藏在声音里，光改字只改对了一头。

这份说明给你（AI）看。每一步的细节在 `docs/` 里，用到哪步读哪步。
下文的 `tools/`、`docs/` 都在这个 skill 自己的目录里（和本文件同一层），用的时候换成完整路径。

## 七步，四个停顿

| 步 | 做什么 | 产出 | 细节 |
|---|---|---|---|
| 1 录音与预处理 | 先空录 5 秒量底噪；环境不行先换环境；清理参考 | `ref/room.wav`、`ref/*_clean.wav` | docs/01_录音与预处理.md |
| 2 分场景录参考 | 讲解、聊天、讲故事、中英夹杂、有劲的开场，每种 3 遍 | `ref/<场景>/` | docs/02_分场景参考.md |
| ⏸ 停一 | 用一段没念过的稿子，每种参考各配一遍，让用户盲听选（`tools/audition/`） | `ref/audition/round1/picks.json` | tools/audition/README.md |
| 3 克隆 | 一句一句生成，每句 4 遍 | `vo/takes/` | docs/03_克隆.md |
| 4 挑句 | 先看念对，再看像不像，最后看和前后句协不协调 | `vo/lines/` | docs/04_挑句.md |
| ⏸ 停二 | 让用户试听一段（30 到 60 秒），确认声音 | `vo/sample.wav` | |
| 5 改文案 | 配出来听，哪句一听就是 AI，就改哪句，只重配改过的句子 | `script.txt` 新版 | docs/05_改文案.md |
| ⏸ 停三 | 改过的稿子和重配的句子给用户看、听 | | |
| 6 后期 | 变速不变调、停顿规整、逐句响度拉平、轻处理 | `vo/narration.wav` | docs/06_后期.md |
| 7 音效设计（可选） | 空谷回响、老式录音机、水下说话 | `vo/fx/` | docs/07_音效设计.md |
| ⏸ 停四 | 整条旁白和检查报告一起交给用户 | | |

用户已经有稿子、只要配音，就从第 1 步做到第 6 步，第 5 步只查不大改。
用户只要改稿子（不配音），就只做第 5 步，但要告诉他：稿子的毛病很多要配出来才听得见。
用户明确说"不用停"时可以跳过停顿，但第 4 步的回听和第 6 步的响度检查一定要跑。

## 开工前

1. 跑 `python tools/doctor.py`，看缺什么。
2. 问清楚（用户没说的才问）：旁白给什么片子用、大概多长、有没有现成的稿子、能不能录 20 分钟左右的参考。
3. 录音用 `tools/recorder/`：浏览器打开，按提示一条一条录，页面会实时显示底噪和信噪比。

### 平台与 Python 环境

- **苹果芯片 Mac**：直接用系统 Python，靠 mlx-audio / mlx-whisper 跑，第一次会自动下载模型。
- **Windows + NVIDIA（本机已实测）**：不用 mlx-audio，走 `tools/mlx_compat.py` 兼容层，复用本机 ComfyUI 的 Python 和模型，业务脚本一行不改。
  - Python 用 `D:\Ai\ComfyUI_windows_portable\python_embeded\python.exe`。
  - 所有 `tools/*.py` 都通过启动器跑：`python tools/win.py <脚本.py> <原参数...>`，例如 `python tools/win.py voice.py script.txt vo --ref ref.wav --lang zh`。
  - 引擎：Qwen3-TTS（PyTorch 版）、Qwen3-ForcedAligner、openai-whisper；模型默认从 `D:\Ai\ComfyUI_windows_portable\ComfyUI\models` 读取，离线可用。
  - 模型路径可用环境变量覆盖：`KAIKOU_COMFY_ROOT` / `KAIKOU_TTS_MODEL` / `KAIKOU_ALIGNER` / `KAIKOU_WHISPER`。
  - 三个克隆引擎里，本机保真可用的是 **Qwen3-TTS-12Hz-1.7B-Base**（与原项目完全一致）；VoxCPM 本机是 VoxCPM2、LongCat 本机是 3.5B，与原项目的 1.5 / 1B 版本不同，只接了接口、不承诺复刻原来的实测效果。

```
项目/
  script.txt     稿子（格式和《卡字》一样：一句一行，| 后面是停顿秒数）
  ref/           房间声、各场景参考、清理后的参考、试听
  vo/            takes/ 每句所有遍，lines/ 每句选中的那一遍，narration.wav 整条
  bench/         实测记录
```

## 每一步最要紧的规矩（为什么都在 docs 里）

**录音**
- 先空录 5 秒。底噪中位数低于 -50 dBFS 算很安静，-42 以内还行；人声要比底噪高 22 dB 以上。
- 环境比麦克风重要：小房间、软装、关空调风扇；手机上的降噪、自动增益、语音隔离全部关掉。参考里有什么，克隆出来就带着什么。
- 降噪看情况：底噪低于 -62 dBFS 不降；高了才降，最多压 12 dB。回声重（字尾电平几乎不掉）先用 WPE 去混响。

**参考**
- 讲什么内容，就用什么讲法的参考。模型会模仿参考的语气和语速。
- 参考的结尾要干净地停在一个字上，后面留 0.2 秒左右；参考的逐字稿必须和录音一字不差。
- 试听用的稿子必须是没念过的。

**克隆**
- 中文一句一句生成，每句 4 遍。整段一口气生成，句间停顿会被吞掉。
- 句子中间不要插静音，插进去就是卡顿。

**挑句**
- 顺序：念对（语音识别转回文字比对）→ 像不像（声纹相似度，用和克隆模型无关的声纹模型，拿没进参考的真录音对照）→ 和前后句的音高协调。
- 相似度有天花板（克隆和真人都在 0.98 到 0.99），剩下的差别靠盲听。多音字识别模型听不出来，要人听。

**改文案**
- 人话的标准：念出来不拗口，听一遍就能懂，听得出是一个具体的人在说话。
- 多用双字词（「测到」写成「测试到」，「需」写成「需要」），大约七八成换成双字，故意留几个单字，别全换。
- 句子说完整，不省主语量词连接词；两个标点之间不超过 22 个字，长短句穿插；语气词每千字 3 到 5 个；口头禅先量自己的频率再挑着留；成语俗语一段最多一处；"这是克隆的声音"全片只说一次。
- 写完跑 `python tools/lint_script.py script.txt --idioms idioms.txt`。

**后期**
- 想整体快一点用变速不变调（`tools/tempo.py`），不要重新生成。
- 停顿按意思重排（`tools/pace.py`），只动静音；逐句统一响度，句间响度差控制在 0.5 LU 以内。
- 低频暖一点、齿音压一压、轻压缩，不加混响。

## 工具

| 工具 | 做什么 | 来源 |
|---|---|---|
| `tools/recorder/` | 浏览器录音页：逐条提示、实时底噪和信噪比、录完回放 | 《AI 做视频工作流》那期的录音页 |
| `tools/audition/` | 盲听页：候选打乱、藏起名字、响度拉平，两项打分，选定后才揭晓 | 《AI 做视频工作流》那期的盲听页，重写 |
| `tools/ref_prep.py` | 参考清理：去直流、70 Hz 高通、按需降噪、WPE 去混响、裁尾 | 《卡字》，加了 WPE 和裁尾 |
| `tools/voice.py` | 一句一句生成、每句 4 遍、回听打分 | 《卡字》，三个模型的接法见 docs/03 |
| `tools/polyphone.py` | 多音字检查 | 《卡字》 |
| `tools/lint_script.py` | 稿子检查（人话规矩） | 《卡字》，加了 AI 稿高频写法、句长变化、语气词、口头禅、成语 |
| `tools/pace.py`、`tools/tempo.py`、`tools/timeline.py` | 停顿规整、变速不变调、逐字时间 | 《卡字》 |
| `tools/fx.py` | 人声音效预设 | 开口新写 |
| `tools/doctor.py` | 环境检查 | 《卡字》 |
