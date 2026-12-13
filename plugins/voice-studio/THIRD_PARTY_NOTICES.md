# Third-party notices

本插件是洁净室重写，以 MIT 发布。目录内没有上游源码，也没有上游二进制。

## 设计参考

| 参考 | 审计时点 | 上游许可证 | 本仓库的用法 |
|---|---|---|---|
| https://github.com/henjicc/say-it | `main` @ `884afbdeb99dc4e4a824b7e8e54f4099c30d8452`（2026-12-13） | GNU GPL v3。GitHub SPDX：`GPL-3.0`。仓库 `LICENSE` 已核对 | `reference-only`。只参考离线转写、润色、字幕这条工作流。未读取、未复制该提交的实现。桌面交互不在本插件内 |

## 可选引擎（用户自行安装，本插件不捆绑）

| 引擎 | 许可证 | 用法 |
|---|---|---|
| https://github.com/openai/whisper | MIT | `api`。仅当 PATH 上有 `whisper` 且 `model_path` 是本地文件时，用 argv 调用 |
| https://github.com/SYSTRAN/faster-whisper | MIT | `api`。仅当模型目录在本地且库接受 `local_files_only=True` |
| https://github.com/k2-fsa/sherpa-onnx | Apache-2.0 | 只探测可执行文件。未验证离线参数，因此不调用 |

SRT / WebVTT 按公开字幕格式独立实现，不来自 say-it。
