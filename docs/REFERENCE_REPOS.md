# 已审计的外部项目

审计时间：2026-10-29，其中 learnharness、say-it、blueprint 与三份 X 收藏笔记仓库补记于 2026-12-13。许可证与 star 数取自 GitHub API 的实时返回，是本机当时的快照，
会随时间变化；许可证以仓库内 LICENSE 文件为准，不以 README 自述为准。

## 汇总

| 项目 | 许可证 | 语言 | Stars | 与 PSP 的关系 | 采用方式 |
|---|---|---|---|---|---|
| [skylot/jadx](https://github.com/skylot/jadx) | Apache-2.0 | Java | 51,362 | APK 反编译引擎（可选） | `api`：命令行调用，不链接 |
| [iBotPeaches/Apktool](https://github.com/iBotPeaches/Apktool) | Apache-2.0 | Java | 26,791 | Smali 查看引擎（可选） | `api`：命令行调用，不链接 |
| [MG1937/ASC](https://github.com/MG1937/ASC) | Apache-2.0 | Python | 2,589 | 功能设计参考 | `reference-only` |
| [android-security-engineer/ApkToolSkills](https://github.com/android-security-engineer/ApkToolSkills) | Apache-2.0 | Java | 2 | 未采用 | 不接入 |
| [lyming99/wzstudy](https://github.com/lyming99/wzstudy) | MIT | Go | 6 | 学习闭环设计参考 | `reference-only` |
| [microsoft/markitdown](https://github.com/microsoft/markitdown) | MIT | Python | 192,827 | 文档转 Markdown | `api` |
| `apkq` | 未知 | 未知 | 未知 | **未解析（unresolved）** | 不接入 |
| [amosblomqvist/learnharness](https://github.com/amosblomqvist/learnharness) | AGPL-3.0 | TypeScript | 17755 | 学习教练工作流参考 | `reference-only` |
| [henjicc/say-it](https://github.com/henjicc/say-it) | GPL-3.0 | Rust | 105 | 离线转写与字幕工作流参考 | `reference-only` |
| [wbohui123-sys/blueprint](https://github.com/wbohui123-sys/blueprint) | AGPL-3.0 | JavaScript | 59 | 多节点任务蓝图参考 | `reference-only` |
| [hfknight/x-bookmarks-sync](https://github.com/hfknight/x-bookmarks-sync) | MIT | TypeScript | 27 | 收藏到 Markdown 笔记的目标参考 | `reference-only` |
| [dososo/markharbor](https://github.com/dososo/markharbor) | MIT | TypeScript | 5 | 本地优先导出范围参考 | `reference-only` |
| [web3Tom/x-bookmarks](https://github.com/web3Tom/x-bookmarks) | MIT | Python | 2 | 收藏分类后再写笔记的流程参考 | `reference-only` |
| 结构化深研 / HIMC 迭代 / 本地聊天摘要 | unresolved | — | — | 任务书中的方法名。没有核实到仓库、LICENSE 与 commit | `reimplemented`，不引用地址 |

---

## skylot/jadx

**是什么**：Dex 到 Java 的反编译器，带 GUI 与 CLI，长期维护，Android 逆向的事实标准。

**为什么选它**：按需反编译单个类是"从日志线索定位到代码"的最后一公里；自研反编译器
不现实，成本与正确性都不划算。

**怎样接入**：`api`。只调用命令行，接收文本输出，不做任何源码级链接。代价是用户需要
自己装 JVM 与 jadx；没装时 `apk.class.decompile` 返回 `unsupported`，不返回近似结果。

**风险**：JVM 依赖（体积约 200MB）；输出格式随版本变化，解析要允许失败并降级为原文透传；
Apache-2.0 允许商用，但若未来改为静态链接其 jar，需要重新评估分发义务。

## iBotPeaches/Apktool

**是什么**：APK 资源解码与 Smali 反汇编工具，与 jadx 互补：jadx 看 Java 语义，
apktool 看字节码级细节。

**怎样接入**：`api`，同 jadx。未安装时 `apk.smali.inspect` 返回 `unsupported`。

**风险**：它同时具备重打包能力。PSP 明确禁止用插件做重签名与再分发（见规范第 9 节第 10 条），
插件只调用解码方向的命令，不调用 `b`（build）子命令。

## MG1937/ASC

**是什么**：跨 DEX 搜索字符串、类、方法、字段引用，支持按需反编译单个类。

**为什么只做设计参考**：它的核心价值是"功能切分"——把"搜索"与"查看"拆成两步，
避免一次全量反编译。这个切分方式直接影响了 `apk.search` 与 `apk.class.decompile`
的能力划分。但它的实现依赖链较重（Python + 若干二进制），且本机未验证其稳定性，
因此不采用代码，也不把它列为可选引擎。

**如果将来要接入**：先验证其许可证文件与依赖清单，再按 `api` 模式评估；
在此之前不应把它写进任何"支持列表"。

## android-security-engineer/ApkToolSkills

**是什么**：提供类、方法、资源、Manifest 查询命令，支持 JSON 输出。

**为什么不接入**：2 stars，无发布版本，无使用案例。一个能力提供者只有被真实使用过才
值得依赖；把它列进候选会让插件背上不必要的维护风险。

**记录它的理由**：当初它出现在候选名单里，说明"能提供 JSON 输出"这个特性有吸引力。
这个需求由自研的 DEX 解析引擎覆盖了，代价更低、可控性更好。

## lyming99/wzstudy

**是什么**：温知学习系统，RSS 订阅 + AI 采集 + 记忆曲线复习。Go + Postgres + Docker 的服务端，
配 admin 后台与 69 个 HTTP 端点（v0.3.0）。

**为什么不做成"打包上游"的插件**：它是服务端产品而非插件；Go + Postgres 无法塞进
32MB 的插件包；本机没有 Go/Docker，无法验证。已另做一个本机侧重写版（Python + SQLite），
语义对齐、存储换掉。

**这个案例的教训**：判断一个开源项目能否"变成插件"，第一件事是看它的部署形态，
不是看功能列表。服务端项目接进来，等于把运维成本转嫁给用户。

## microsoft/markitdown

**是什么**：把 PDF、Office、图片等转成 Markdown。MIT，微软维护，体量大。

**怎样接入**：`api`，作为独立插件的引擎，通过其 Python 包调用。

**风险**：包体较大（含多个文档解析依赖）；转换质量随格式差异大，需要允许"部分转换"，
并在输出里标注哪些页或段落未成功。

## apkq

**状态：unresolved。**

用户在需求里提到"apkq"，但没有给出仓库地址。本轮通过 GitHub 搜索与常见命名变体
（`apkq`、`apk-q`、`apk-query`）均未找到可确认为同一项目的仓库，因此：

- 不猜测它的 URL、安装命令、许可证或 API 形态；
- 不把它列为任何能力的引擎；
- 该问题不阻塞架构建设，APK Inspector 以 DEX 自研解析 + jadx/apktool 可选引擎实现。

**如果后续确认了它的真实地址**，按 `PLUGIN_INTEGRATION_SOP.md` 走完整流程，
不要跳过许可证核实。

---

## amosblomqvist/learnharness

**审计时点**：2026-12-13。默认分支 `main`，HEAD `811f7cb797b8df8f8b85fb72360076483ab7da29`。未归档。语言 TypeScript。

**许可证**：仓库 `LICENSE` 文件为 GNU Affero General Public License Version 3。GitHub SPDX 标识为 `AGPL-3.0`（旧标识）。任务书写作 `AGPL-3.0-only`。未阅读源文件头，因此不另作 or-later 判断。

**怎样接触**：`reference-only`。没有读实现源码，没有复制，没有打包。本仓库的 `plugins/learn-harness` 是独立的本地 SQLite 学习循环。

## henjicc/say-it

**审计时点**：2026-12-13。默认分支 `main`，HEAD `884afbdeb99dc4e4a824b7e8e54f4099c30d8452`。未归档。语言 Rust。仓库描述包含离线识别、润色与字幕，也包含悬浮球等桌面交互。

**许可证**：`LICENSE` 为 GNU General Public License Version 3。GitHub SPDX 为 `GPL-3.0`。

**怎样接触**：`reference-only`。PSP 插件只做文件级转写接口、规则润色和字幕。全局快捷键与悬浮球留在宿主层。whisper / faster-whisper / sherpa-onnx 是另外的可选引擎，许可证分别是 MIT、MIT、Apache-2.0，不来自 say-it。

## wbohui123-sys/blueprint

**审计时点**：2026-12-13。默认分支 `main`，HEAD `1a35b21f8fc8f52c5f886a2cf783c0f4aea21f35`。未归档。语言 JavaScript。仓库描述是可视化多代理任务蓝图。

**许可证**：`LICENSE` 为 GNU Affero General Public License Version 3。GitHub SPDX 为 `AGPL-3.0`。

**怎样接触**：`reference-only`。`plugins/blueprint-orchestrator` 用本地项目目录实现中书省规划、门下省可封驳、尚书省派发和回奏。不启动上游代理，不画 GUI。

## hfknight/x-bookmarks-sync、dososo/markharbor、web3Tom/x-bookmarks

**审计时点**：2026-12-13。三份 `LICENSE` 文件都是 MIT License。GitHub SPDX 都是 `MIT`。

| 仓库 | 默认分支 HEAD | 形态 |
|---|---|---|
| hfknight/x-bookmarks-sync | `876a0824500af340c040c6b4a0078720d5bf9c6b` | TypeScript，把收藏写成 Obsidian 笔记 |
| dososo/markharbor | `4cfcbe6e9d29b96642e0b7c492c500050f574724` | TypeScript，本地优先导出 |
| web3Tom/x-bookmarks | `bc47eeec426e543b1cac67597aa14ddb5b14e829` | Python，分类后写成 Markdown |

**怎样接触**：尽管许可证允许复用，本插件仍用 `reference-only`。没有读取这三个仓库的实现源码。`plugins/x-bookmark-notes` 只接受已经导出到本地的 JSON、CSV、HTML 或粘贴文本。

## 结构化深研、HIMC 迭代、本地聊天摘要

**状态：unresolved。** 任务书使用了这些方法名，但没有给出可确认的仓库。本轮不猜测 URL、许可证或 commit，也不把它们写成 `reference-only` 的上游。

`plugins/research-engine`、`plugins/iter-engine`、`plugins/wechat-digest` 按书面能力契约独立实现，`provenance.mode` 为 `reimplemented`，插件自身 MIT。研究来源不抓取，迭代不执行实验，聊天摘要不打开数据库。

**如果后续确认了真实地址**，按 `PLUGIN_INTEGRATION_SOP.md` 补审计，不要把推测写进 `provenance.repo`。

## 许可证判定说明

### 为什么"进程隔离"不能自动豁免许可证

有一种常见误解：只要用子进程调用 GPL 程序，不链接它的库，就不受 GPL 约束。

这不成立，理由有三：

1. GPL 的义务绑定在**分发**动作上。如果插件包里捆绑了 GPL 程序的二进制，那就是在分发
   它，义务随之而来，与调用方式无关。
2. AGPL 更进一步：网络服务场景下，即使不分发二进制，只要用户通过网络与它交互，
   也可能触发源码提供义务。
3. "聚合"与"衍生"的边界是法律判断，不是技术判断。argv 调用通常被视为独立程序间的
   交互（较安全），但把 GPL 代码复制进插件、或用其头文件与数据结构，就可能构成衍生作品。

因此本规范的处理方式是：**只要不复制代码、不捆绑二进制、只要求用户自行安装，就按 `api`
处理并明确记录；一旦涉及分发，逐案审查。** 这条写进规范第 10 节。

### Apache-2.0 与 MIT 的实际差异

对本项目影响最大的两点：

1. Apache-2.0 含专利授权条款，对使用者更安全；MIT 没有，但更宽松。
2. Apache-2.0 要求保留 NOTICE 文件（若上游有），MIT 只要求保留版权声明。

两者都允许商用与闭源分发，前提是保留声明、不借用商标。jadx、apktool、ASC 都是
Apache-2.0，可以放心通过 CLI 调用。

### 无许可证的项目

默认是"保留所有权利"。只能通过 `api`（调用其公开接口）或 `reimplemented`
（按公开规范自己写）接触，不得复制代码。这类项目也无法作为插件包的一部分分发。
