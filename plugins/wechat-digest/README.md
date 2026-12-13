# WeChat Digest

`org.linius.wechat-digest`。把已经导出到本地的聊天和文章收成话题、待办、决定、截止日期、链接和日/周摘要。一个 workspace 一份索引。

Local-only digest of chat and article exports. The plugin never opens a live chat database and never goes online.

| PSP capability | Task name | 作用 / What it does |
|---|---|---|
| `wechat.ingest-messages` | `ingest_messages` | 读入 JSON、Markdown 或 `items`。拒绝数据库文件和凭据字段 |
| `wechat.build-digest` | `build_digest` | 聚类话题，抽出待办 / 决定 / 截止日期 / 链接，并排序要点 |
| `wechat.export-digest` | `export_digest` | 写出日或周 Markdown，以及 `linius.ui.digest-cards` JSON |

手机号写成 `<phone>`，邮箱写成 `<email>`，再入库。没有显式 `id` 的消息用内容哈希做身份；同一导出再导入会跳过。

## 用法 / Usage

```bash
python -m psp validate plugins/wechat-digest
python -m psp install plugins/wechat-digest
```

Markdown 导出（这是本插件自己的文本契约，不是某个客户端的私有库格式）：

```markdown
# chat: 项目群

## 2026-12-13

- 09:00 张三: 请周五前交周报 https://example.com/a
- 09:05 李四: 我们决定采用方案 B

# article: 深度文章标题

- author: 作者
- url: https://example.com/p
- published_at: 2026-12-01

正文第一段。
```

JSON 可以是数组，或带 `messages` / `items` / `data` 的对象。单条消息：

```json
{
  "id": "m1",
  "chat": "项目群",
  "sender": "张三",
  "sent_at": "2026-12-13T09:00:00",
  "text": "请周五前交远程办公周报 https://example.com/a"
}
```

`kind` 可以是 `message`、`article`、`link`、`decision`、`action`。即使正文没有关键词，显式的 `decision` / `action` 也会进入对应列表。

抽取规则：

- 待办：正文命中「请 / 麻烦 / 需要 / 待办 / TODO / 跟进 / 负责 / action:」，或 `kind=action`
- 决定：命中「决定 / 同意采用 / 拍板 / 结论 / agreed / decision」，或 `kind=decision`
- 截止日期：正文里的 `YYYY-MM-DD` 或「N月N日」；「今天 / 周五 / 下周」等需要同时出现「截止 / 之前 / 前 / deadline / due / before / by」
- 链接：正文或 `url` 里的 `http`/`https`
- 话题：中文二字片段与英文单词的重合。至少两个共同词才并入同一话题
- 要点排序：决定、待办、链接、文章、话题大小和正文长度

`wechat.export-digest` 的 `period` 为 `day` 或 `week`。`week` 是 `anchor` 所在的周一到周日。没有 `sent_at` 的消息不进入窗口。`chat` 按会话名精确过滤。卡片类型有 `highlight`、`action`、`decision`、`deadline`、`link`、`topic`。

文件落在 workspace 的 `store.json`、`last-digest.json` 和 `digests/`。不会覆盖不是本插件生成的摘要文件。路径以 `.db`、`.sqlite`、`.sqlite3` 结尾，或内容以 `SQLite format 3` 开头时直接拒绝。

## 已实现 / 未实现

**已实现**：三种导入、去重与更新、话题聚类、四类抽取、日/周窗口、卡片 JSON、隐私遮蔽、中文路径、取消。

**未实现 / Not implemented**：登录、读取微信数据库、联网、模型摘要、删除用户已有的其他文件。

## 许可 / License

本目录代码 MIT。见 `THIRD_PARTY_NOTICES.md`。
