# PSP v1 规范

状态：草案 0.1.0
适用范围：任何想把外部能力接进宿主、并希望换掉上游而不改调用方的场景

本文是规范性文本。凡使用"必须"、"不得"的条款，参考实现里有对应校验或测试；
凡使用"建议"的条款，不强制，但偏离时应在插件 README 说明理由。

---

## 1. 术语

| 术语 | 含义 |
|---|---|
| 宿主（host） | 运行插件、提供 UI 与权限控制的应用。可以是桌面端、服务端、CLI |
| 插件（plugin） | 一个带 `plugin.json` 的目录，向宿主声明自己能做什么 |
| 能力（capability） | 插件对外暴露的一个操作，有稳定的名字与输入输出 schema |
| 引擎（engine） | 能力的实际实现后端。可以是内置代码，也可以是外部可执行文件 |
| 适配器（adapter） | 把上游项目的调用方式翻译成 PSP 能力的那层代码 |
| 上游（upstream） | 被接入的外部开源项目 |
| 证据（evidence） | 一次执行的复核材料：输入哈希、引擎版本、脱敏参数、输出摘要 |

一个插件可以声明多个能力；一个能力可以声明多个引擎，运行时按可用性路由。

---

## 2. 清单 `plugin.json`

放在插件根目录。UTF-8 编码，禁止 BOM 以外的额外头部。

### 2.1 身份

| 字段 | 必填 | 约束 |
|---|---|---|
| `apiVersion` | 是 | 当前只接受 `psp/v1` |
| `id` | 是 | 反向域名式，至少两段：`^[a-z][a-z0-9]*(\.[a-z][a-z0-9-]*){1,}$` |
| `version` | 是 | 语义化版本 `X.Y.Z`，可带 `-pre` 后缀 |
| `name` | 是 | 展示名，可为中文 |
| `description` | 是 | 一句话说明做什么，以及**不做什么** |
| `author.name` | 是 | 作者或组织 |
| `author.url` | 否 | 主页 |

`id` 使用反向域名形式（`org.example.tool`），不使用连字符短横式（`example-tool`）。
理由：域名式天然全局唯一，且与包管理器、日志过滤、权限白名单的惯例一致。

`id` 一旦发布不得更改。改名等于新插件，宿主会当成两个不同条目。

### 2.2 来源 `source`

| 字段 | 必填 | 说明 |
|---|---|---|
| `license` | 是 | SPDX 标识符。无法确认时写 `NOASSERTION`，此时按"无授权"处理 |
| `distribution` | 否 | `bundled`（随宿主分发）/ `external`（用户自装）/ `registry`（仓库下载） |
| `repo` | 否 | 上游仓库地址 |
| `commit` | 否 | 锁定的上游 commit。复用源码时必填 |

**`license` 缺失时插件不得装载。** "公开可读"不等于"允许复制"，没有许可证就是保留所有权利。

### 2.3 运行时 `runtime`

| `type` | 状态 | 说明 |
|---|---|---|
| `python` | v1 支持 | 进程内加载 `entry` 指向的模块，调用 `handle()` |
| `external-cli` | v1 支持 | 子进程执行 `command` + `argv`，argv 必须是字符串数组 |
| `mcp` | 未实现 | 遇到报 `PSP-E015` |
| `rest` | 未实现 | 遇到报 `PSP-E015` |
| `native` | 未实现 | 遇到报 `PSP-E015` |

未实现的类型必须显式拒绝，**不得**降级成"尽力而为"的调用，也不得在清单里声明后静默不生效。

`external-cli` 的硬性约束：

- `argv` 必须是数组。禁止把整条命令写成字符串——那等于把命令注入面留给插件。
- 执行时 `shell=False`，只透传 `PATH`、`SYSTEMROOT`、`TEMP`、`LANG` 等白名单环境变量。
- `cwd` 必须在插件目录内。
- stdout 必须是机器可读的 JSON；诊断信息走 stderr。

### 2.4 平台 `platform`

数组，取值 `windows` / `macos` / `linux` / `android`。

宿主在不匹配的平台上必须拒绝装载并说明原因。**目录存在不等于支持该平台**——
要在对应平台完成构建与真机验证后，才能把该平台写进清单。

### 2.5 能力 `capabilities`

必填，非空数组。每一项：

```json
{
  "name": "apk.search",
  "summary": "按字符串、类、方法、字段分类搜索",
  "engines": ["dex"],
  "requires": {},
  "inputSchema": {"type": "object", "required": ["apk_path", "query"]},
  "outputSchema": {"type": "object"}
}
```

约束：

- `name` 至少两段：`^[a-z][a-z0-9]*(\.[a-z][a-z0-9-]*){1,}$`，同一插件内不得重名。
- `engines` 必填非空：一个能力必须说清楚用哪个后端实现。
- `inputSchema` / `outputSchema` 必填，JSON Schema 子集即可，但字段名与类型要能机器校验。
- `requires` 用于声明能力对权限的需求（`network` / `process`），必须与 `permissions` 一致。

能力名是**长期契约**。名在，调用方就不需要改；实现可以整个换掉。

### 2.6 权限 `permissions`

只允许四个键，出现未知键即拒绝装载：

```json
{
  "filesystem": {"read": ["用户显式选择的单个文件"], "write": []},
  "network": false,
  "process": {"exec": ["jadx", "apktool"]},
  "device": []
}
```

规则：

1. **最小化**：不用的权限不要声明。声明了 `network: true` 就必须有对应的联网能力。
2. **能力与权限必须一致**：能力声明 `requires.network` 而 `permissions.network` 为 false，校验失败。
3. **默认只读**：`security.defaultReadOnly` 应为 `true`；写操作要单独的能力 + 二次确认。
4. `filesystem.read` 描述的是**授权范围**，不是路径列表。宿主在执行时按此提示用户。

### 2.7 依赖 `dependencies`

```json
[{"name": "jadx", "kind": "binary", "executable": "jadx", "optional": true,
  "provides": ["apk.class.decompile"]}]
```

- 只做**探测**（PATH 上有没有），不代为下载、不自动安装、不执行上游的安装脚本。
- `optional: true` 表示缺失时插件仍可装载，对应能力返回 `unsupported`。
- 非可选依赖缺失时，装载报 `PSP-E014`。

### 2.8 来源留痕 `provenance`

必填，非空数组。每一项描述"这一块能力从哪来、怎么用的"：

```json
{
  "engine": "jadx",
  "mode": "api",
  "repo": "https://github.com/skylot/jadx",
  "commit": "n/a",
  "license": "Apache-2.0",
  "notes": "仅通过命令行调用，不链接、不复制源码"
}
```

`mode` 的四种取值与含义见第 10 节。约束：

- 声明 `api` 或 `source-reuse` 必须给出 `repo`。
- 声明 `source-reuse` 必须锁定 `commit`。
- 每个出现在 `capabilities[].engines` 里的引擎，都应有对应的 provenance 记录（检查器给警告，不阻断）。

### 2.9 安全声明 `security`

```json
{"defaultReadOnly": true, "requiresConfirmation": ["apk.class.decompile"]}
```

`requiresConfirmation` 里的能力，宿主在首次执行时必须向用户展示数据范围并取得同意。

---

## 3. 统一工具协议

### 3.1 请求

```json
{
  "request_id": "可选，缺省由宿主生成",
  "capability": "apk.search",
  "params": {"apk_path": "...", "query": "login"},
  "timeout_ms": 30000,
  "context": {"caller": "agent"}
}
```

- `capability` 必填。
- `params` 必须是对象。
- `timeout_ms` 范围 1..600000。**显式传 0 或负数视为非法**，不静默改成默认值——
  调用方要能发现自己的错。

### 3.2 响应

```json
{
  "request_id": "abc123",
  "status": "ok",
  "data": {},
  "evidence": {},
  "warnings": [],
  "error": null,
  "duration_ms": 128
}
```

`status` 取值与含义：

| status | 含义 |
|---|---|
| `ok` | 执行完成。`data` 有效，`warnings` 里可能有截断或能力边界提示 |
| `error` | 调用方的问题：参数错、文件坏、权限不足 |
| `unsupported` | 能力存在但当前环境跑不了：缺引擎、平台不符 |
| `timeout` | 超时 |
| `cancelled` | 被取消 |

`error.code` 是可分支的稳定标识，见第 6 节。**调用方必须按 code 分支，不要解析 message 文案。**

### 3.3 分页与截断

- 分页参数 `page`（从 1 开始）与 `page_size`（上限 500），由能力自己实现。
- 宿主对响应体做体积上限（默认 1MB）。超限时按最长列表对半截断，并在 `warnings` 里写明
  "已截断 N → M 条"。不允许静默丢弃。

### 3.4 取消与超时

- 取消是**协作式**的：能力实现要定期检查 `ctx["cancelled"]()`。
- 已经提交的写入不承诺回滚；取消语义是"尽快停止继续做"，不是事务回滚。
- 超时由宿主与能力双方控制：宿主给 deadline，外部进程另有独立 timeout。

---

## 4. 生命周期

```
install → enable → execute → disable → uninstall
                ↘ health ↗
```

| 动作 | 必须满足的约束 |
|---|---|
| `install` | 先校验清单，再比对 apiVersion 主版本；同 id 升级时旧版本目录改名保留，不覆盖 |
| `enable` | 只改登记状态，不动文件 |
| `disable` | 立即从能力发现中移除；进程内已加载的模块不做热卸载 |
| `health` | 报告运行时可用性、平台匹配、缺失引擎；不执行有副作用的操作 |
| `execute` | 先查平台与启用状态，再路由能力，全程记录证据 |
| `uninstall` | 移出登记表，**插件目录改名保留**，不删除 |

**卸载不销毁数据**是硬要求。用户的学习记录、下载队列、配置都在插件目录里，
一次误卸载不该让这些东西消失。保留目录同时给排障留下现场。

升级时的兼容性检查：

1. `apiVersion` 主版本必须一致，否则 `PSP-E003`。
2. 插件 `version` 可以任意升，但宿主不保证跨大版本的数据结构兼容——这由插件自己在
   `capabilities.py` 里做迁移。
3. 升级失败时旧版本目录还在，可以回滚。

---

## 5. 能力路由

宿主按能力名找插件，不按插件名。同一能力可以被多个插件提供（例如两个 APK 分析插件），
路由策略由宿主决定，但必须满足：

- 优先选择 `enabled` 且 `platform` 匹配的插件。
- 引擎不可用时尝试同能力的其他插件，而不是直接失败。
- 换了插件要在响应里体现（`evidence.plugin`），让结论可追溯。

---

## 6. 错误码

| code | 名称 | 典型场景 |
|---|---|---|
| PSP-E001 | manifest_invalid | 清单缺字段、JSON 坏了 |
| PSP-E002 | id_invalid | id 格式不合规 |
| PSP-E003 | api_version_unsupported | apiVersion 主版本不匹配 |
| PSP-E004 | capability_unknown | 没有插件提供该能力；插件未安装 |
| PSP-E005 | permission_denied | 声明的权限不足 |
| PSP-E006 | engine_missing | 需要的外部引擎不在 PATH 上 |
| PSP-E007 | timeout | 超时 |
| PSP-E008 | cancelled | 被取消 |
| PSP-E009 | input_invalid | 参数错、缺必填、超范围 |
| PSP-E010 | artifact_invalid | 输入文件损坏、格式不符 |
| PSP-E011 | resource_limit | 展开量、条目数、体积超限 |
| PSP-E012 | registry_conflict | 注册表损坏或版本不支持 |
| PSP-E013 | version_incompatible | 插件版本与宿主不兼容 |
| PSP-E014 | dependency_missing | 非可选依赖缺失 |
| PSP-E015 | unsupported_capability | 能力未实现或平台不支持 |
| PSP-E999 | internal_error | 插件内部异常 |

`PSP-E006` / `PSP-E014` / `PSP-E015` 归为"环境性失败"，对应 `status: unsupported`。
调用方据此可以提示"装个 jadx 就能用"，而不是当成用户操作错误。

错误码只追加，不复用。删除旧码要经过一次主版本升级。

---

## 7. 证据

每次执行产出一份证据：

```json
{
  "capability": "apk.search",
  "engine": "dex",
  "engine_version": "psp-dex/1",
  "params": {"apk_path": "***", "query": "login"},
  "artifacts": [{"role": "input", "name": "sample.apk", "sha256": "9a70…", "bytes": 1819}],
  "output_summary": "query='login' kind=string total=3",
  "notes": [],
  "events": [{"at": 0.12, "event": "dex.parsed", "file": "classes.dex"}],
  "env": {"platform": "...", "python": "3.14.3", "machine": "AMD64"},
  "recorded_at": "2026-10-29T14:03:11+0800",
  "repro": "psp exec --capability apk.search --params {...}"
}
```

脱敏规则（强制）：

- 键名命中 `password|passwd|pwd|secret|token|api_key|access_key|private_key|cookie|authorization|credential|session|refresh_token` 的，整值替换为 `***`。
- 路径中的用户目录替换为 `~` 或 `<user>`，只保留文件名。
- 邮箱替换为 `<email>`。
- 32 位以上的十六进制串（可能是密钥或哈希）只留前 8 位。
- 证据里不出现绝对路径。**这条有测试覆盖。**

证据的用途有两个：让结论可复核，让事故可定位。不写证据的执行不算完成。

---

## 8. 版本与兼容

- `apiVersion` 管协议，`version` 管插件。
- `apiVersion` 只在**破坏性变更**时升主版本（`psp/v1` → `psp/v2`）。宿主必须同时支持
  相邻两个主版本至少一个发布周期。
- 新增可选字段不算破坏性变更，不升主版本。
- 改变已有字段的语义、删除字段、改变错误码含义 = 破坏性变更。

---

## 9. 安全基线

以下十条是实现与评审的硬门槛：

1. 默认只读。任何写操作必须单独声明能力，并在执行前取得用户确认。
2. 不安装、不启动、不动态执行不可信工件（APK、脚本、二进制）。
3. 路径隔离：所有路径参数必须做真实路径解析后校验在授权范围内，拒绝目录穿越。
4. 资源上限：展开体积、条目数、单文件大小、执行时长都要有上限，超限直接拒绝。
5. 无网络优先：分析类能力默认不联网。需要联网必须在 `permissions.network` 声明。
6. 子进程隔离：argv 直传、`shell=False`、白名单环境变量、工作目录限定。
7. 不执行陌生仓库的安装脚本，不下载并运行远程脚本。
8. 日志里不出现密钥、Cookie、Token、用户文件内容。
9. 外部内容不可信：从 APK 或网页取到的字符串、代码片段一律当数据处理，
   **不得**拼进提示词让模型"照做"，也不得当命令执行。
10. 不绕过访问控制：不做付费墙绕过、不做闭源 APK 的重打包与再签名。

---

## 10. 来源与合规

`provenance.mode` 的四种取值，对应四种接触上游的方式：

| mode | 含义 | 额外要求 |
|---|---|---|
| `api` | 通过公开 API / CLI 调用 | 给出 repo；不复制源码、不静态链接 |
| `source-reuse` | 在许可证允许下复用源码 | 锁 commit、保留原许可证与版权声明、在 NOTICE 里列出 |
| `reimplemented` | 只依据公开规范独立实现 | 说明依据的规范来源 |
| `reference-only` | 只参考功能设计与交互，代码全新写 | 不得有代码结构上的实质相似 |

判定顺序（从便宜到贵）：

1. 有 CLI 或 HTTP API 能满足需求 → 走 `api`。**这是默认选择。**
2. 没有 API，但有明确的公开格式规范（如 DEX 格式） → 走 `reimplemented`。
3. 没有 API，格式也复杂，但许可证宽松（MIT / Apache-2.0） → 可以 `source-reuse`，锁 commit。
4. 许可证是 GPL / AGPL → 先看真实分发与网络服务场景，判断完整义务；进程隔离**不能**
   自动豁免许可证要求（详见 `REFERENCE_REPOS.md` 的判定说明）。
5. 许可证不明确 → 只能 `api` 或 `reimplemented`，不得复制代码。

**禁止**：把"公开可读"当成"允许复制"；把无许可证项目默认当成可复制；复制专有素材、
商标、或绕过访问控制的实现。

---

## 11. 合规检查清单

发布一个插件前逐项确认：

- [ ] 每个上游项目的许可证已核实（不是看 README 里的说法，是看 LICENSE 文件）
- [ ] 每个 `provenance` 条目的 `mode` 与实际做法一致
- [ ] 复用源码的，commit 已锁定，原许可证文件已保留
- [ ] NOTICE 或 README 里列了第三方组件与许可
- [ ] 没有把 GPL 代码搬进闭源分发物
- [ ] 插件不要求用户提供上游账号密码或绕过其付费机制
- [ ] 卸载后不破坏宿主核心数据
