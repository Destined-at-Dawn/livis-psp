# -*- coding: utf-8 -*-
"""把仓库审计结果生成 PSP 插件草稿。

原则：生成器不猜能力语义。
它能确定的是"这个仓库怎么被调用"（有命令行？是库？是服务端？），
不能确定的是"用户到底想用它做什么"——那部分留成显式的 TODO，
写进 AUDIT.md，交给用户或 AI 去补。

产出必须能通过 psp validate，否则这个工具本身就没有意义。
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .errors import PspError
from .github import Audit, Finding
from .manifest import load as load_manifest

PERMISSIVE = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "0BSD", "Unlicense"}
COPYLEFT = {"GPL-2.0", "GPL-3.0", "AGPL-3.0", "LGPL-2.1", "LGPL-3.0", "MPL-2.0", "EPL-2.0"}

SEGMENT_RE = re.compile(r"[^a-z0-9]+")


def normalize_id(owner: str, repo: str) -> str:
    def seg(text: str) -> str:
        cleaned = SEGMENT_RE.sub("-", text.strip().lower()).strip("-")
        if not cleaned:
            return "x"
        if not cleaned[0].isalpha():
            cleaned = "p" + cleaned
        return cleaned[:40]

    return f"{seg(owner)}.{seg(repo)}"


def capability_name(repo: str, intent: str = "") -> str:
    head = SEGMENT_RE.sub("-", repo.strip().lower()).strip("-") or "tool"
    if not head[0].isalpha():
        head = "t" + head
    return f"{head[:30]}.run"


@dataclass
class Draft:
    root: Path
    plugin_id: str
    capability: str
    license_id: str
    license_verdict: str
    runtime_kind: str
    findings: list[Finding] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "root": str(self.root),
            "id": self.plugin_id,
            "capability": self.capability,
            "license": self.license_id,
            "license_verdict": self.license_verdict,
            "runtime": self.runtime_kind,
            "warnings": self.warnings,
            "files": self.files,
        }


def license_verdict(license_id: str) -> tuple[str, str]:
    """返回 (判定, 说明)。"""
    if license_id in PERMISSIVE:
        return "ok", f"{license_id}：可商用，保留版权与许可声明即可"
    if license_id in COPYLEFT:
        return "caution", f"{license_id}：属于传染性许可，分发前需评估完整义务；进程隔离不自动豁免"
    if license_id in {"NOASSERTION", "", "none", "None"}:
        return "block", "无许可证：按【保留所有权利】处理，不得复制代码，只能调用其公开接口或独立实现"
    return "caution", f"{license_id}：非标准/少见许可，需人工阅读 LICENSE 全文"


def pick_runtime(findings: list[Finding]) -> tuple[str, Finding]:
    for kind in ("service", "mcp", "cli", "library"):
        for finding in findings:
            if finding.kind == kind:
                return kind, finding
    return "unknown", findings[0]


def suggest_capabilities(audit: Audit, intent: str) -> list[str]:
    """能力拆分建议。

    只从 README 里摘上游自己写的功能条目与二级标题，不做关键词猜名字——
    猜出来的名字（search/download/...）看着有用，实际和项目无关，是噪音。
    """
    skip = {"installation", "install", "usage", "contributing", "license", "acknowledgements",
            "changelog", "development", "testing", "faq", "安装", "贡献", "许可", "更新日志"}
    ideas: list[str] = []
    for raw in (audit.readme or "").splitlines():
        line = raw.strip()
        item = ""
        if line.startswith(("- ", "* ", "• ")) and 6 <= len(line) <= 90:
            item = line[2:].strip()
        elif line.startswith("## ") and 3 <= len(line) <= 60:
            item = line[3:].strip()
        if not item or item.lower().rstrip(":：") in skip:
            continue
        if item not in ideas:
            ideas.append(item)
        if len(ideas) >= 5:
            break
    if intent.strip():
        ideas.insert(0, "（你的用途，优先实现）" + intent.strip()[:80])
    if not ideas:
        ideas.append("上游 README 没给出功能条目：先手动跑一遍它，再决定拆成哪些能力")
    return ideas[:6]


def build(audit: Audit, out_dir: Path, *, intent: str = "", plugin_id: str = "") -> Draft:
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise PspError("PSP-E009", f"目标目录非空，避免覆盖已有文件：{out_dir}")

    pid = plugin_id or normalize_id(audit.owner, audit.repo)
    cap = capability_name(audit.repo, intent)
    kind, primary = pick_runtime(audit.findings)
    verdict, verdict_text = license_verdict(audit.license_id)

    warnings: list[str] = []
    if kind == "service":
        warnings.append("这是服务端项目（需要数据库/容器），做成插件等于把运维成本转给用户；建议走 api 模式连接用户自建实例")
    if kind == "mcp":
        warnings.append("MCP 服务端：PSP v1 未实现 mcp runtime，需先补适配层")
    if kind == "library":
        warnings.append("没有命令行入口：需要在 capabilities.py 里写 Python 包装，调用其公开 API")
    if kind == "unknown":
        warnings.append("没探测到可执行入口，capabilities.py 里全是 TODO")
    if verdict == "block":
        warnings.append("许可证缺失：只能调用公开接口或独立实现，不得复制源码")
    if audit.meta.get("archived"):
        warnings.append("仓库已归档，上游不再维护")

    out_dir.mkdir(parents=True, exist_ok=True)

    target = primary.command or audit.repo
    manifest = _manifest(audit, pid, cap, primary, intent, verdict, target)
    (out_dir / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
    (out_dir / "capabilities.py").write_text(_adapter(audit, cap, primary, intent, target), encoding="utf-8")
    (out_dir / "AUDIT.md").write_text(_audit_doc(audit, pid, cap, primary, intent, verdict, verdict_text,
                                                  warnings), encoding="utf-8")
    (out_dir / "draft.json").write_text(json.dumps({
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "generator": "psp scaffold 0.1.0",
        "input": {"repo": audit.full_name, "url": audit.meta.get("html_url"), "intent": intent},
        "audit": audit.as_dict(),
        "plugin_id": pid,
        "capability": cap,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 自校验：产不出合法清单就不算成功
    try:
        load_manifest(out_dir)
    except PspError as exc:
        raise PspError("PSP-E001", f"生成的清单没通过校验，生成器有 bug：{exc.message}",
                       detail=exc.detail) from exc

    return Draft(root=out_dir, plugin_id=pid, capability=cap, license_id=audit.license_id,
                 license_verdict=verdict, runtime_kind=kind, findings=audit.findings,
                 warnings=warnings,
                 files=sorted(p.name for p in out_dir.iterdir() if p.is_file()))


def _manifest(audit: Audit, pid: str, cap: str, primary: Finding, intent: str, verdict: str,
              target: str) -> dict:
    mode = "api"
    notes = f"通过其公开接口调用，不复制源码（探测依据：{primary.evidence}）"
    if verdict == "block":
        notes += "；许可证未确认，禁止复制代码"
    return {
        "apiVersion": "psp/v1",
        "id": pid,
        "version": "0.1.0",
        "name": audit.repo,
        "description": (intent.strip()[:120] or f"接入 {audit.full_name}（草稿，能力待细化）"),
        "author": {"name": str((audit.meta.get("owner") or {}).get("login") or audit.owner),
                   "url": audit.meta.get("html_url")},
        "source": {
            "repo": audit.meta.get("html_url") or f"https://github.com/{audit.full_name}",
            "commit": audit.commit_hint,
            "license": audit.license_id,
            "distribution": "external",
        },
        "runtime": {"type": "python", "entry": "capabilities.py"},
        "platform": ["windows", "macos", "linux"],
        "capabilities": [{
            "name": cap,
            "summary": (intent.strip()[:100] or f"调用 {audit.repo}（草稿：能力语义待补）"),
            "engines": [audit.repo],
            "requires": {"process": True},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "args": {"type": "array", "items": {"type": "string"},
                             "description": "原样传给目标命令的参数数组"},
                },
            },
            "outputSchema": {
                "type": "object",
                "properties": {"stdout": {"type": "string"}, "exit_code": {"type": "integer"}},
            },
        }],
        "permissions": {
            "filesystem": {"read": ["用户显式传入的路径"], "write": []},
            "network": False,
            "process": {"exec": [audit.repo]},
            "device": [],
        },
        "dependencies": [{
            "name": target,
            "kind": "binary",
            "executable": target,
            "optional": True,
            "provides": [cap],
        }],
        "provenance": [{
            "engine": audit.repo,
            "mode": mode,
            "repo": audit.meta.get("html_url") or f"https://github.com/{audit.full_name}",
            "commit": audit.commit_hint,
            "license": audit.license_id,
            "notes": notes,
        }],
        "security": {"defaultReadOnly": True, "requiresConfirmation": [cap]},
    }


def _adapter(audit: Audit, cap: str, primary: Finding, intent: str, target: str) -> str:
    intent_line = f"# 用户意图：{intent.strip()[:200]}" if intent.strip() else "# 用户意图：未填写（用 --idea 说明你想用它做什么）"
    return f'''# -*- coding: utf-8 -*-
"""接入 {audit.full_name} 的适配器（脚手架生成，未完成）。

{intent_line}
# 探测结论：{primary.detail}
# 证据：{primary.evidence}
#
# 这个文件现在是故意不能跑的：能力语义还没有确定，写个假实现只会误导调用方。
# 补齐步骤见同目录 AUDIT.md 的【待补清单】。
"""
from __future__ import annotations

from psp.errors import PspError

CAPABILITY = "{cap}"
TARGET = "{target}"
UPSTREAM = "{audit.meta.get('html_url') or 'https://github.com/' + audit.full_name}"


def handle(capability: str, params: dict, ctx: dict) -> dict:
    if capability != CAPABILITY:
        raise PspError("PSP-E015", f"未实现能力：{{capability}}")

    raise PspError(
        "PSP-E015",
        f"{{TARGET}} 的适配器尚未实现",
        detail={{
            "upstream": UPSTREAM,
            "next": [
                "在 AUDIT.md 里确认要暴露的能力（一个能力只做一件事）",
                "在 handle() 里用 subprocess 调真实命令，argv 必须是数组",
                "把 plugin.json 的 capabilities 从占位改成真实能力列表",
                "跑 python -m psp validate 与本目录的测试",
            ],
            "params_received": sorted(params),
        }},
    )
'''


def _audit_doc(audit: Audit, pid: str, cap: str, primary: Finding, intent: str,
               verdict: str, verdict_text: str, warnings: list[str]) -> str:
    meta = audit.meta
    lines = [
        f"# 接入审计：{audit.full_name}",
        "",
        f"生成时间：{time.strftime('%Y-%m-%d %H:%M')}　插件 ID：`{pid}`　占位能力：`{cap}`",
        "",
        "## 仓库事实",
        "",
        f"- 地址：{meta.get('html_url')}",
        f"- 许可证：**{audit.license_id}**",
        f"- 语言：{meta.get('language') or '未知'}　Star：{meta.get('stargazers_count')}",
        f"- 默认分支：{audit.commit_hint}　最近推送：{meta.get('pushed_at') or '未知'}",
        f"- 已归档：{'是' if meta.get('archived') else '否'}",
        "",
        "## 入口探测（带证据）",
        "",
    ]
    for finding in audit.findings:
        lines.append(f"- `{finding.kind}`　{finding.detail}")
        lines.append(f"  - 证据：{finding.evidence}")
    lines += [
        "",
        "## 许可证判定",
        "",
        f"**{verdict_text}**",
        "",
        {
            "ok": "可以用 api 模式调用，也可以在其许可范围内复用源码（需保留声明、锁 commit）。",
            "caution": "先读完 LICENSE 全文再决定分发方式；不要把它的代码复制进闭源分发物。",
            "block": "只能调用其公开接口，或按其行为独立实现；不得复制任何代码。",
        }[verdict],
        "",
        "## 建议的能力拆分",
        "",
    ]
    for idea in suggest_capabilities(audit, intent):
        lines.append(f"- {idea}")
    lines += [
        "",
        "## 待补清单",
        "",
        "1. 决定要暴露的能力：一个能力只做一件事，名字描述意图（如 `x.convert`），不描述实现。",
    ]
    if primary.kind == "cli":
        lines.append(f"2. 在 `capabilities.py` 里用 `subprocess.run([...], shell=False)` 调 `{audit.repo}`，"
                     "参数从 `params` 逐项取出，不要拼字符串。")
        lines.append("3. 确认输出格式：有 JSON 就用 JSON，没有就先落到 `stdout` 字符串并说明是原文。")
    elif primary.kind == "service":
        lines.append("2. 这个项目是服务端：先决定是让用户自建实例（走 http api），还是只做本地轻量替代。")
        lines.append("3. 如果是自建实例，插件里只存 base_url 与用户自己的凭据，不代管服务。")
    elif primary.kind == "mcp":
        lines.append("2. MCP runtime 在 PSP v1 里还没实现：要么先补 runtime，要么改成 external-cli 包一层。")
        lines.append("3. 不要假装支持 MCP 的订阅、资源、提示词等能力。")
    else:
        lines.append("2. 没有命令行入口：需要写 Python 包装调用其公开 API，注意不要 import 私有模块。")
        lines.append("3. 若上游没有稳定 API，只能按公开格式独立实现（provenance 改 reimplemented）。")
    lines += [
        "4. 补测试：正常路径、参数错误、上游缺失、大输出截断。",
        "5. 跑 `python -m psp validate <本目录>`，再 `python -m psp install <本目录>` 试装。",
        "",
        "## 需要人工确认的点",
        "",
        "- 许可证是否允许你的分发方式（尤其 copyleft 与无许可证）",
        "- 上游是否有用户协议限制自动化调用（例如禁止批量抓取）",
        "- 目标命令是否需要登录、是否需要用户自己的密钥",
        "- 分析类能力是否需要联网；若需要，`permissions.network` 必须改成 true 并说明用途",
        "",
        "## 为什么不能一键生成完整插件",
        "",
        "工具能确定「怎么调用这个仓库」，不能确定「你要用它做什么」。",
        "能力语义、参数取舍、错误处理、验收标准都属于产品判断，猜出来的结果是看起来能跑、实际会错。",
        "所以这里生成的是可校验的骨架 + 一份写清缺口的清单，剩下的交给人或 AI 按清单补。",
        "",
    ]
    if warnings:
        lines += ["## 风险提示", ""] + [f"- {w}" for w in warnings] + [""]
    if audit.readme:
        head = audit.readme.strip().splitlines()[:12]
        lines += ["## README 摘要", "", "```"] + head + ["```", ""]
    return "\n".join(lines)
