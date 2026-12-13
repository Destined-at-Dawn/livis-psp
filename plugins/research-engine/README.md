# Research Engine

`org.linius.research-engine`。在本地建立一份结构化研究简报：研究问题、范围、子问题、带来源的证据账本、矛盾与缺口，并导出带引用的 Markdown 报告和 JSON 摘要。

Local structured research briefs. The plugin records claims, it does not fetch URLs and it does not call a model.

psp/v1 能力名必须是点号分段。下表左边是清单里的名字，右边是同一能力的任务名。

| PSP capability | Task name | 作用 / What it does |
|---|---|---|
| `research.create-brief` | `create_brief` | 写入研究问题、范围、子问题 |
| `research.add-evidence` | `add_evidence` | 把主张、来源、置信档和标签写入 JSON / Markdown 账本 |
| `research.detect-contradictions` | `detect_contradictions` | 标出冲突主张，并列出没覆盖到的子问题和范围 |
| `research.export-report` | `export_report` | 导出引用链接报告，以及 `linius.knowledge.research-report` JSON |

状态在 `workspace`（默认插件目录 `var/research-engine`）下的 `rb_<id>/`。来源为 `http`/`https` 时只当作引用；路径只记录，不读取文件内容。

## 用法 / Usage

```bash
python -m psp validate plugins/research-engine
python -m psp install plugins/research-engine
python -m psp exec --capability research.create-brief --params '{"research_question":"远程办公是否提升产出？","scope":{"summary":"只看有对照的团队研究","in_scope":["样本外地区"]},"sub_questions":["产出是否提升","成本是否下降"]}'
```

`research.add-evidence` 示例：

```json
{
  "brief_id": "rb_0123456789ab",
  "claim": "远程办公提升产出",
  "source": "https://example.com/a",
  "confidence": "high",
  "tags": ["remote"],
  "sub_questions": ["SQ-1"],
  "stance": "supports",
  "polarity": "affirm",
  "subject": "output",
  "value": 12,
  "unit": "percent"
}
```

`confidence`：`high` / `medium` / `low` / `unverified`。`stance`：`supports` / `contradicts` / `contextual`。`polarity` 可省略；省略时，命中「不成立 / 并非 / 没有提升 / not / never」等词语记为 `deny`，否则记为 `affirm`。显式极性优先。

矛盾规则（确定性，不是模型）：

- `conflicts_with` 指向已有证据
- 同一 `subject`，或主张词重合达到 `overlap`（默认 0.45），且极性一个 `affirm` 一个 `deny`
- 同上相关条件，且 `stance` 分别是 `supports` 与 `contradicts`
- 同上相关条件，单位相同，数值相对差大于 `value_tolerance`（默认 0.10）

缺口包括：子问题没有证据、只有低置信、只有一个来源、范围内的条目没有出现在主张或标签里、证据没有挂到子问题、严重度不是 high 的冲突。

报告里的 URL 会写成 `[E-1](https://...)`。本地路径只以证据编号引用，不会被插件打开。

## 已实现 / 未实现

**已实现**：四项能力、中文路径、重复主张跳过、取消与截止时间、凭据字段拒绝、不覆盖外来的 `report.md`。

**未实现 / Not implemented**：抓取网页、调用模型、自动生成子问题、把引用当成已核实事实。

## 许可 / License

本目录代码 MIT。没有复制外部实现。见 `THIRD_PARTY_NOTICES.md`。
