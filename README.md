# 开口 Kaikou

**让克隆的声音，一开口就说人话。**

开源的声音克隆模型已经很强了，可同一个人、同一个模型，做出来的效果可以相差非常远。AI 味不光藏在字里，还藏在声音里：录音的环境、参考的讲法、挑哪一遍、稿子怎么写、后期怎么收，每一步都会留下痕迹。

开口是一个给 AI 助手（Claude Code、Codex 等）用的 skill，把这一整条流程交给它：

1. **录音与预处理**：先空录 5 秒量底噪，环境不行先换环境；清理参考，回声重时去混响。
2. **分场景录参考**：讲解、聊天、讲故事、中英夹杂、有劲的开场，做什么内容用什么讲法。
3. **克隆**：本地运行四个开源模型（Qwen3-TTS、VoxCPM2、LongCat-AudioDiT、IndexTTS-2），一句一句生成，每句 4 遍。
4. **挑句**：另一个 AI 回听，先看念对，再看像不像，最后看和前后句协不协调。
5. **改文案**：配出来听，哪句一听就是 AI 就改哪句；句子说完整、多用双字词、长短穿插、语气词和口头禅挑着放、成语俗语点到为止。
6. **后期**：变速不变调、停顿按意思重排、逐句响度拉平、轻处理。
7. **音效设计**（可选）：空谷回响、老式录音机、水下说话。

和只改稿子的去 AI 味工具不同，开口管的是从录音到成片的整条链。

## 安装

把这个仓库的地址发给你的 AI 助手，跟它说"帮我安装这个 skill"。或者手动：

```bash
git clone https://github.com/syydaniel/kaikou ~/.claude/skills/kaikou
pip install -r ~/.claude/skills/kaikou/tools/requirements.txt
python ~/.claude/skills/kaikou/tools/doctor.py
```

然后跟 AI 说："用开口，帮我用自己的声音配这段旁白。"

### Windows 快速上手：可视化控制台（不用写命令行）

本仓库（kaikou-windows）是针对 **Windows + NVIDIA** 的移植版：不用 mlx-audio，复用本机 ComfyUI 的 Python 环境和模型，业务脚本一行不改。最简单的方式是开浏览器控制台：

```bash
python tools/gui.py
# 浏览器打开 http://127.0.0.1:8787
```

- **配置页**：确认 Python 解释器（建议 `D:\Ai\ComfyUI_windows_portable\python_embeded\python.exe`）、ComfyUI 根目录、四个声音引擎的模型路径和工作目录；「声音引擎」可选 `qwen`（推荐）/ `voxcpm` / `longcat` / `indextts`。
- **工作台**：左侧按 `0 → 8` 的依赖顺序列出全部步骤；选中一步点「✨ 一键填充」自动带出路径，点「运行」实时看日志。每步有「💡 这一步到底在干嘛」的原理说明和中文参数提示，路径字段标注「📄 文件 / 📁 目录」并附示例。
- **工程（项目）管理**：左上角可为每一期配音建独立工程，`projects/<工程名>/script.txt` 放共用文字稿，`projects/<工程名>/<引擎>/` 放各引擎产物——同一稿子多引擎对比不串味；参考声音 `ref/` 全局固定共用。
- **稿子助手 / 录音页 / 盲听页**：整段文字自动拆句并存入当前工程；录音、盲听都能在浏览器里直接打开。
- 配置保存在 `tools/gui_config.json`，只监听 `127.0.0.1`，所有音频不出本机。

完整的操作顺序、每一步的输入输出、流程图和常见问题见 **`tools/GUI_README.md`**（界面「使用说明」页也能直接看）。

## 需要什么

- **苹果芯片的 Mac**：原装支持，三个克隆模型通过 mlx-audio 本地运行。
- **Windows + NVIDIA 显卡**（已实测）：用 `tools/mlx_compat.py` 兼容层，复用本机 ComfyUI 的 Python 环境和模型，不需要 mlx-audio。所有 tools 脚本用 `python tools/win.py <脚本.py> <参数...>` 运行；模型默认从 `D:\Ai\ComfyUI_windows_portable\ComfyUI\models` 读取，可用环境变量覆盖。保真可用的是 Qwen3-TTS-12Hz-1.7B-Base（与原项目一致）；VoxCPM2 / LongCat-3.5B / IndexTTS-2 与原项目版本不同，只接了接口、能出声但未做逐句保真比对。详见 `SKILL.md` 的"平台与 Python 环境"和 `tools/GUI_README.md`。
- 大约 20 分钟的录音时间（手机语音备忘录就够）。
- 不需要联网调用任何付费接口。

## 目录

```
SKILL.md        给 AI 看的总说明
docs/           每一步的规矩和原因
tools/          录音页、参考清理、克隆、回听打分、稿子检查、停顿和变速、音效
```

## 和《卡字》的关系

开口是《卡字》（让讲解动画卡在旁白的字上，https://github.com/syydaniel/kazi）的姊妹 skill。卡字管"画面跟着声音走"，开口管"声音本身像个人"。两个可以一起用：先用开口配出旁白，再交给卡字做画面。

## 许可

MIT。四个克隆模型各自的许可：Qwen3-TTS 和 VoxCPM 是 Apache-2.0，LongCat-AudioDiT 是 MIT，IndexTTS-2 见其官方仓库（Apache-2.0，模型权重可能有额外使用约定）；用之前请再看一眼它们的最新许可。克隆别人的声音之前，请先取得本人同意。
