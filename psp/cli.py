# -*- coding: utf-8 -*-
"""psp 命令行。

用法：
    python -m psp validate <插件目录>
    python -m psp install <插件目录> [--home DIR]
    python -m psp list [--json]
    python -m psp capabilities [--json]
    python -m psp health <插件 ID>
    python -m psp enable|disable|uninstall <插件 ID>
    python -m psp exec --capability apk.search --params '{"apk_path":"a.apk","query":"login"}'
    python -m psp engines [--plugin ID]

约定：stdout 只放机器可读结果（--json 时是 JSON），诊断信息走 stderr。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .errors import PspError
from .executor import Executor
from .manifest import load, validate
from .registry import Registry, default_home


def _emit(payload, *, as_json: bool) -> None:
    if as_json or isinstance(payload, (dict, list)):
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        print(payload)


def cmd_validate(args) -> int:
    root = Path(args.path)
    try:
        plugin = load(root)
    except PspError as exc:
        _emit({"ok": False, "error": exc.as_dict()}, as_json=True)
        return 1
    _emit({
        "ok": True,
        "id": plugin.id,
        "version": plugin.version,
        "capabilities": [c["name"] for c in plugin.capabilities],
        "platform": plugin.raw.get("platform"),
        "warnings": plugin.warnings,
        "missing_engines": plugin.missing_engines(),
    }, as_json=True)
    return 0


def cmd_install(args) -> int:
    registry = Registry(Path(args.home) if args.home else None)
    try:
        result = registry.install(Path(args.path), copy=not args.no_copy)
    except PspError as exc:
        _emit({"ok": False, "error": exc.as_dict()}, as_json=True)
        return 1
    _emit({"ok": True, **result}, as_json=True)
    return 0


def cmd_list(args) -> int:
    registry = Registry(Path(args.home) if args.home else None)
    rows = registry.rows()
    if args.json:
        _emit({"home": str(registry.home), "packages": rows}, as_json=True)
        return 0
    if not rows:
        print("没有已安装插件。")
        return 0
    for row in rows:
        flag = "启用" if row.get("enabled") else "停用"
        print(f"{row['id']}  {row.get('version')}  [{flag}]  {row.get('name')}")
        print(f"  能力：{', '.join(row.get('capabilities') or [])}")
    return 0


def cmd_capabilities(args) -> int:
    registry = Registry(Path(args.home) if args.home else None)
    rows = registry.capabilities()
    if args.json:
        _emit({"capabilities": rows}, as_json=True)
        return 0
    if not rows:
        print("没有可用能力。")
        return 0
    for row in rows:
        print(f"{row['capability']:<26} {row['plugin']:<28} {row['summary']}")
    return 0


def cmd_health(args) -> int:
    registry = Registry(Path(args.home) if args.home else None)
    try:
        report = registry.health(args.plugin_id)
    except PspError as exc:
        _emit({"ok": False, "error": exc.as_dict()}, as_json=True)
        return 1
    _emit({"ok": True, "health": report}, as_json=True)
    return 0 if report.get("ok") else 2


def cmd_toggle(args) -> int:
    registry = Registry(Path(args.home) if args.home else None)
    try:
        result = registry.set_enabled(args.plugin_id, args.command == "enable")
    except PspError as exc:
        _emit({"ok": False, "error": exc.as_dict()}, as_json=True)
        return 1
    _emit({"ok": True, **result}, as_json=True)
    return 0


def cmd_uninstall(args) -> int:
    registry = Registry(Path(args.home) if args.home else None)
    try:
        result = registry.uninstall(args.plugin_id)
    except PspError as exc:
        _emit({"ok": False, "error": exc.as_dict()}, as_json=True)
        return 1
    _emit({"ok": True, **result}, as_json=True)
    return 0


def cmd_exec(args) -> int:
    registry = Registry(Path(args.home) if args.home else None)
    try:
        params = json.loads(args.params or "{}")
    except ValueError as exc:
        _emit({"ok": False, "error": {"code": "PSP-E009", "message": f"params 不是合法 JSON：{exc}"}}, as_json=True)
        return 1
    payload = {
        "capability": args.capability,
        "params": params,
        "timeout_ms": args.timeout_ms,
    }
    response = Executor(registry).execute(payload)
    _emit(response, as_json=True)
    return 0 if response.get("status") == "ok" else 3


def cmd_engines(args) -> int:
    registry = Registry(Path(args.home) if args.home else None)
    if args.plugin:
        plugin = registry.plugin(args.plugin)
        root = plugin.root
    else:
        root = Path(args.path or "plugins/apk-inspector")
    sys.path.insert(0, str(root))
    try:
        from apk_engine import engines as engines_mod  # noqa: PLC0415
    except ImportError as exc:
        _emit({"ok": False, "error": {"code": "PSP-E014", "message": str(exc)}}, as_json=True)
        return 1
    status = engines_mod.probe()
    _emit({
        "ok": True,
        "engines": {name: item.as_dict() for name, item in status.items()},
        "capabilities": engines_mod.supported_capabilities(status),
    }, as_json=True)
    return 0


def cmd_scaffold(args) -> int:
    """从一个仓库地址或一段想法，生成可校验的插件草稿。"""
    from . import github, scaffold

    if not args.repo:
        _emit({"ok": False, "error": {"code": "PSP-E009",
                                      "message": "需要 --repo <github 地址>；只给想法时请配合 --repo 说明要接哪个项目"}},
              as_json=True)
        return 1
    try:
        owner, repo, ref = github.parse_repo_url(args.repo)
        audit = github.audit(owner, repo, ref=ref)
        draft = scaffold.build(audit, Path(args.out), intent=args.idea or "",
                               plugin_id=args.id or "")
    except PspError as exc:
        _emit({"ok": False, "error": exc.as_dict()}, as_json=True)
        return 1
    _emit({
        "ok": True,
        **draft.as_dict(),
        "findings": [f.as_dict() for f in draft.findings],
        "next": [f"看 {Path(args.out) / 'AUDIT.md'} 的【待补清单】",
                 f"补完后运行：python -m psp validate {args.out}"],
    }, as_json=True)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="psp", description="PSP 插件标准协议命令行")
    parser.add_argument("--home", help=f"PSP 数据目录，默认 {default_home()}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate", help="校验插件清单")
    p.add_argument("path")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("install", help="安装（或升级）插件")
    p.add_argument("path")
    p.add_argument("--no-copy", action="store_true", help="原地登记，不复制到数据目录")
    p.set_defaults(func=cmd_install)

    p = sub.add_parser("list", help="列出已安装插件")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("capabilities", help="列出可用能力")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_capabilities)

    p = sub.add_parser("health", help="健康检查")
    p.add_argument("plugin_id")
    p.set_defaults(func=cmd_health)

    for name in ("enable", "disable"):
        p = sub.add_parser(name, help=f"{name} 插件")
        p.add_argument("plugin_id")
        p.set_defaults(func=cmd_toggle)

    p = sub.add_parser("uninstall", help="卸载（保留目录）")
    p.add_argument("plugin_id")
    p.set_defaults(func=cmd_uninstall)

    p = sub.add_parser("exec", help="执行一次能力调用")
    p.add_argument("--capability", required=True)
    p.add_argument("--params", default="{}", help="JSON 对象")
    p.add_argument("--timeout-ms", type=int, default=30000)
    p.set_defaults(func=cmd_exec)

    p = sub.add_parser("engines", help="探测 APK Inspector 引擎可用性")
    p.add_argument("--plugin")
    p.add_argument("--path", help="插件目录，默认 plugins/apk-inspector")
    p.set_defaults(func=cmd_engines)

    p = sub.add_parser("scaffold", help="从 GitHub 仓库生成插件草稿（不执行上游代码）")
    p.add_argument("--repo", required=True, help="仓库地址，如 https://github.com/owner/repo")
    p.add_argument("--out", required=True, help="输出目录（必须为空）")
    p.add_argument("--idea", default="", help="你想用它做什么，写进审计报告作为待补提示")
    p.add_argument("--id", default="", help="插件 ID，默认按 owner.repo 生成")
    p.set_defaults(func=cmd_scaffold)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except PspError as exc:
        _emit({"ok": False, "error": exc.as_dict()}, as_json=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
