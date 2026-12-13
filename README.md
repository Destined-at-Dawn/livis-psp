# PSP · Plugin Standard Protocol

一套把外部开源项目接进宿主的统一标准：清单、能力、权限、运行时、生命周期、证据、验收。
宿主决定接口、权限与体验；外部项目只是可替换的能力提供者。

参考实现用 Python 标准库写成，不绑定任何具体宿主。`Livis` 是第一个接入方，也是本规范的
主要驱动场景，但规范本身不依赖它。

## 为什么需要它

把第 N 个 GitHub 项目接进产品时，通常会发生这些事：

1. 每个项目的命令、参数、输出格式都不一样，Agent 需要记住 N 套调用方式。
2. 上游改了参数或停止维护，宿主得跟着改。
3. 有人把"公开可读"当成"允许复制"，把许可不明的代码搬进闭源产品。
4. 装上插件后整个应用崩了，卸载后用户数据也没了。
5. 出了问题拿不出证据：不知道当时用的哪个引擎、哪个版本、什么参数。

PSP 对这五件事各给一个明确回答：统一协议、适配器隔离、来源留痕、生命周期隔离、
证据记录。

## 四个角色

```
外部项目（provider）       apkq / jadx / apktool / markitdown ...
        │ 只能通过这三种方式接触
        ├── API / CLI 调用            （不改上游代码）
        ├── 许可证允许时复用源码       （必须锁 commit、留 NOTICE）
        └── 只参考原理，独立实现       （最常见、最安全）
        ▼
适配器（adapter）          把上面的能力包成统一 capability
        ▼
插件（plugin）              manifest + capabilities + permissions + provenance
        ▼
宿主（host）               路由、权限、调度、UI、审计
```

**核心原则**：宿主拥有接口与体验，插件只是能力提供者。换掉上游项目时，插件 ID 与
capability 名不变，调用方不需要改。

## 一个最小插件

```
hello-plugin/
├── plugin.json        # 清单：身份、能力、权限、来源
└── capabilities.py    # 实现：handle(capability, params, ctx)
```

`plugin.json`：

```json
{
  "apiVersion": "psp/v1",
  "id": "org.example.hello",
  "version": "0.1.0",
  "name": "Hello",
  "description": "最小示例",
  "author": {"name": "example"},
  "source": {"license": "MIT", "distribution": "bundled"},
  "runtime": {"type": "python", "entry": "capabilities.py"},
  "platform": ["windows", "macos", "linux"],
  "capabilities": [{
    "name": "hello.greet",
    "summary": "返回一句问候",
    "engines": ["builtin"],
    "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}},
    "outputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}
  }],
  "permissions": {"network": false, "process": [], "device": []},
  "provenance": [{"engine": "builtin", "mode": "reimplemented", "license": "MIT"}],
  "security": {"defaultReadOnly": true}
}
```

`capabilities.py`：

```python
from psp.errors import PspError

def handle(capability, params, ctx):
    if capability == "hello.greet":
        return {"data": {"text": f"你好，{params.get('name', '世界')}"},
                "engine": "builtin", "engine_version": "1",
                "warnings": []}
    raise PspError("PSP-E015", f"未实现：{capability}")
```

运行：

```bash
python -m psp validate examples/hello-plugin
python -m psp install examples/hello-plugin
python -m psp exec --capability hello.greet --params '{"name":"Ada"}'
```

## 看到一个仓库，先让它生成骨架

```bash
python -m psp scaffold \
  --repo https://github.com/microsoft/markitdown \
  --out drafts/markitdown \
  --idea "把 PDF 和 Office 文档转成 Markdown"
```

产物（目录必须为空，不会覆盖任何已有文件）：

```
drafts/markitdown/
├── plugin.json        已通过 psp validate 的清单
├── capabilities.py    适配器骨架，故意不能跑，执行时明确告诉你缺什么
├── AUDIT.md           仓库事实、入口探测证据、许可证判定、待补清单
└── draft.json         生成元信息与原始探测结果
```

它做的事：读仓库元数据与少量清单文件，判断这个项目**怎么被调用**——pip 安装后有没有命令、
npm bin 是什么、cargo 有没有二进制、是不是 docker 服务端、是不是 MCP 服务端。
monorepo 会向下探两层（`packages/<包>/pyproject.toml`）。

它不做的事，也做不到：**判断你想用它做什么**。能力语义、参数取舍、错误处理属于产品判断，
猜出来的结果是"看着能跑、实际会错"。所以适配器里只有一个 `PSP-E015` 加一份下一步清单。

`scaffold` 不克隆仓库、不执行任何上游代码、不下载压缩包，只走 GitHub 公开 API 读文本文件。
默认匿名访问（每小时 60 次），设置 `GITHUB_TOKEN` 可提高限额。

**为什么只支持仓库链接和一段想法，不支持截图和别人的 demo：**
截图与录屏能说明"看起来怎样"，但定不了"接口长什么样"——参数名、返回结构、失败语义都读不出来。
硬从图片生成代码，产出的是看起来合理但无法验证的东西，比不生成更糟。
这类输入的正确用法是：先用文字写下你要它做什么（`--idea`），再拿截图去核对实现结果。

## 规范内容

| 文档 | 内容 |
|---|---|
| [docs/PLUGIN_STANDARD.md](docs/PLUGIN_STANDARD.md) | 清单字段、能力、权限、运行时、生命周期、协议、证据的完整定义 |
| [docs/PLUGIN_INTEGRATION_SOP.md](docs/PLUGIN_INTEGRATION_SOP.md) | 从发现仓库到发布的十步流程，每步的产出物与门禁 |
| [docs/REFERENCE_REPOS.md](docs/REFERENCE_REPOS.md) | 已审计的上游项目：真实许可证、可复用边界、风险 |
| [docs/PLUGIN_DECISIONS.md](docs/PLUGIN_DECISIONS.md) | 架构决策记录：为什么这样定，否决了什么 |
| [schema/](schema/) | JSON Schema，供编辑器与 CI 校验 |

## 代码结构

```
psp/            校验器、注册表、运行时、协议、证据
plugins/        实际插件（见下方目录）
tests/          单元测试与合成夹具
schema/         JSON Schema
docs/           规范与流程
examples/       最小示例
tools/          辅助脚本
```

## 插件目录

| 目录 | ID | 作用 |
|---|---|---|
| `plugins/apk-inspector` | `org.livis.apk-inspector` | APK 只读分析：DEX / Manifest 搜索、日志归因与报告 |
| `plugins/learn-harness` | `org.linius.learn-harness` | 本地学习教练：摸底、路径、教学、练习、知识图谱 |
| `plugins/voice-studio` | `org.linius.voice-studio` | 离线转写接口、口语润色、字幕与会议纪要 |
| `plugins/blueprint-orchestrator` | `org.linius.blueprint-orchestrator` | 中书省 / 门下省 / 尚书省蓝图编排 |
| `plugins/x-bookmark-notes` | `org.linius.x-bookmark-notes` | 本地 X 收藏导入、分类与 Markdown 笔记 |
| `plugins/research-engine` | `org.linius.research-engine` | 结构化研究简报、证据账本、矛盾与引用报告 |
| `plugins/iter-engine` | `org.linius.iter-engine` | HIMC 迭代：基线、假设、测量审计与收敛判断 |
| `plugins/wechat-digest` | `org.linius.wechat-digest` | 本地聊天/文章导出的话题摘要、待办与卡片 |

## 已实现 / 未实现

**已实现并测试**

- 清单校验（必填、格式、枚举、能力与权限一致性、来源留痕）
- 注册表：安装、升级保留旧版、启停、健康检查、卸载保留目录、能力发现
- 运行时：Python 进程内、external-cli 子进程（argv 直传、超时、输出限量）
- 协议：版本化请求响应、稳定错误码、分页、取消、大输出截断
- 证据：输入哈希、引擎与版本、参数脱敏、可复现命令
- 脚手架：从 GitHub 链接生成可校验的插件骨架 + 审计报告（含 monorepo 二层探测）
- APK Inspector：DEX 与二进制 Manifest 解析、分类搜索、组合查询、日志归因、报告
- Learn Harness（`org.linius.learn-harness`）：摸底、前置路径、分步教学、练习与知识图谱，状态在本地 SQLite
- Voice Studio（`org.linius.voice-studio`）：mock / dry-run 转写、口语润色、SRT/VTT、会议纪要；缺本地引擎时返回 `unsupported`
- Blueprint Orchestrator（`org.linius.blueprint-orchestrator`）：规划、可封驳审议、节点派发与回奏导出
- X Bookmark Notes（`org.linius.x-bookmark-notes`）：本地 JSON/CSV/HTML/粘贴文本导入、规则分类、幂等 Markdown 与日/周汇总
- Research Engine（`org.linius.research-engine`）：研究问题、范围、子问题、带来源的证据、矛盾与缺口、引用报告
- Iter Engine（`org.linius.iter-engine`）：可证伪基线、ICE 假设、五点测量审计、软收敛 / 护栏回退 / 结构性撞墙
- WeChat Digest（`org.linius.wechat-digest`）：本地 JSON/Markdown 聊天与文章摘要，不读取数据库
- 单元与端到端测试，含合成 APK 夹具（多 DEX、中英文、中文含空格路径）

learn-harness、voice-studio、blueprint-orchestrator、x-bookmark-notes 是洁净室重写；强传染上游的 `provenance.mode` 为 `reference-only`。research-engine、iter-engine、wechat-digest 按书面能力契约独立实现（`reimplemented`），上游仓库未核实，不含外部源码或二进制。入口说明见各目录的 `README.md`。

**明确未实现**

- `mcp` / `rest` / `native` 三种 runtime：遇到即报 `PSP-E015`，不假装支持
- APK 按需反编译与 Smali：依赖 jadx / apktool，未安装时返回 `unsupported` 并给原因
- 字符串到类的反向引用：需要解析字节码，当前只报字符串存在性与所在 DEX
- 从截图 / 录屏 / 他人 demo 生成插件：能看出样式，看不出接口契约，见上文说明
- 自动把仓库变成"能用的插件"：语义判断不可自动化，只生成骨架
- GUI、Android 端桥接：不在本仓库范围

## 状态

`psp/v1` 草案，0.1.0。API 主版本一旦发布不再变更语义；新增字段只能向后兼容。

## 许可

MIT。第三方组件的许可见 [docs/REFERENCE_REPOS.md](docs/REFERENCE_REPOS.md)。
插件内引用的外部项目各自保留原许可，本仓库不重新授权它们的代码。
