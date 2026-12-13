# X Bookmark Notes

`org.linius.x-bookmark-notes`。把已经导出到本地的 X 收藏收成索引，按规则分类，再写成 Markdown 笔记和汇总页。

不登录 X，不读取 cookie 或 token，不下载图片，不调用分类模型。参数名里出现凭据字段会直接拒绝。

## 能力

| 能力 | 作用 |
|---|---|
| `xbookmarks.ingest` | 接受 `items`、`text` 或 `path`。格式 `auto` / `json` / `csv` / `html` / `text`。按数字状态 id 去重；没有 id 和 URL 时用正文哈希，并给出警告 |
| `xbookmarks.classify` | 关键词与正则规则，外加线程、链接、代码块、教程的形态识别。`save_rules` 把规则留在本地索引里 |
| `xbookmarks.note.render` | 写出带 `author`、`url`、`created_at`、`tags`、`category`、`media` 的 frontmatter。内容不变则跳过。不覆盖不是本插件生成的文件 |
| `xbookmarks.digest` | `day` 或 `week` 窗口的汇总，并刷新 `moc.md` |

笔记目录用 `notes_dir`。相对路径落在 workspace 内；绝对路径表示这次调用明确授权的目录。

JSON 可以是数组，或带 `bookmarks` / `items` / `data` 的对象。字段接受 `tweet_id`、`id`、`text`、`full_text`、`url`、`author`、`screen_name` 以及字符串或对象形式的 `user`。这是本插件自己的输入契约，不是某个上游导出器的私有格式。

HTML 只抽取状态链接和其后的一段文本，属于尽力解析。

## 已实现 / 未实现

**已实现**：四种本地输入、去重与更新、规则分类、幂等渲染、日/周汇总和索引页、中文路径、取消。

**未实现**：从 X 拉收藏、OAuth、媒体下载、删除已消失收藏（不 prune）、模型分类。

## 许可

本目录代码 MIT。三份参考仓库也是 MIT，但仍按洁净室 `reference-only` 实现，见 `THIRD_PARTY_NOTICES.md`。
