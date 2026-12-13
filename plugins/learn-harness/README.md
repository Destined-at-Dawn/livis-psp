# Learn Harness

`org.linius.learn-harness`。本地学习教练：摸底、按前置依赖排路径、记录教学步骤、做练习、把命题写入知识图谱。

不调用大模型，不联网。掌握度、维度分和未给分时的练习分都是启发式，不是测量结果。

## 能力

| 能力 | 作用 |
|---|---|
| `learn.diagnose` | 记录主题与掌握度（0–1，或 0–100），给出分段、薄弱点和摸底题 |
| `learn.plan` | 用 `depends_on` 做拓扑分阶段。只有字符串、没有依赖时视为同一阶段的并列项。缺省是五阶段路径 |
| `learn.teach-step` | `current` / `record` / `advance`。命题写入图谱，关系为 `supports` |
| `learn.practice` | 生成回忆、应用或边界题。显式 `score` 直接使用；只有回答时用字面重合度，并在 warnings 里说明 |
| `learn.graph.query` | 分页查询命题与推理边，可导出到 workspace 内的 `.json` / `.md` |
| `learn.notes.import` | 读一篇 Markdown 或纯文本。标题、列表和句末句子入图；`因此` / `therefore` 记为 `derived` |

状态在 `workspace`（默认插件目录 `var/learn-harness`）里的 `learn.sqlite3`。

## 已实现 / 未实现

**已实现**：上表六个能力，取消与截止时间检查，路径穿越拒绝，笔记体积与条数上限。

**未实现**：间隔重复、外部课程包、模型出题、多设备同步。

## 许可

本目录代码 MIT。设计参考见 `THIRD_PARTY_NOTICES.md`。参考仓库是 AGPL-3.0，这里没有它的源码。
