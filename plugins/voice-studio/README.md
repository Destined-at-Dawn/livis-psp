# Voice Studio

`org.linius.voice-studio`。对已经落盘的音视频做转写接口，并用本地规则润色口播、导出字幕、整理会议纪要。

## 能力

| 能力 | 作用 |
|---|---|
| `voice.transcribe` | `dry_run` 或 `mock_cues` / `mock_srt` 不跑模型。否则探测 whisper、faster-whisper、sherpa-onnx。缺引擎或没有本地模型时返回 `PSP-E006` |
| `voice.polish` | 去掉常见中英口头禅，整理标点，可按句数或时间间隔分段 |
| `voice.subtitle.export` | 写出 SRT 或 VTT。`bilingual` 把 `translation` 作为第二行。重叠默认告警，`strict` 时拒绝 |
| `voice.meeting.notes` | 规则抽取摘要、要点、待办和未决问题 |

真实转写要同时给出 `invoke: true` 和本地 `model_path`。whisper 要的是模型文件，faster-whisper 要的是模型目录，并且只会在库接受 `local_files_only` 时调用。本插件不下载权重。

## 宿主边界

这些不属于本插件，应由宿主自己做：

- 全局快捷键、悬浮球、系统托盘、选区改写
- 麦克风实时流
- 模型下载、微调、翻译

## 已实现 / 未实现

**已实现**：mock / dry-run、润色、字幕时间轴校验、双语合并、纪要模板、whisper argv 契约、faster-whisper 的 `local_files_only` 守卫。

**未执行**：本环境没有安装声学模型。自动化没有跑过真实转写，只替换了进程入口做契约测试。sherpa-onnx 即使出现在 PATH 上也不调用。

## 许可

本目录代码 MIT。say-it 是 GPL-3.0，只作 reference-only，见 `THIRD_PARTY_NOTICES.md`。
