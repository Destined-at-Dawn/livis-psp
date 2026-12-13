# -*- coding: utf-8 -*-
"""蓝图编排能力。项目目录由调用方指定的 workspace 授权。"""
from __future__ import annotations

import re
import time
from pathlib import Path

from psp.errors import PspError

import blueprint_edict as edict

ENGINE = "edict"
VERSION = "psp-edict/1"
ID_RE = re.compile(r"^bp_[0-9a-f]{12}$")


def handle(capability: str, params: dict, ctx: dict) -> dict:
    if not isinstance(params, dict):
        raise PspError("PSP-E009", "params 必须是对象")
    guard(ctx)
    routes = {
        "blueprint.create": _create,
        "blueprint.review": _review,
        "blueprint.node.update": _update,
        "blueprint.export": _export,
    }
    fn = routes.get(capability)
    if fn is None:
        raise PspError("PSP-E015", f"插件未实现能力：{capability}")
    return fn(params, ctx or {})


def guard(ctx) -> None:
    if not isinstance(ctx, dict):
        raise PspError("PSP-E009", "ctx 必须是对象")
    cancelled = ctx.get("cancelled")
    if callable(cancelled) and cancelled():
        raise PspError("PSP-E008", "请求已取消")
    deadline = ctx.get("deadline")
    if isinstance(deadline, (int, float)) and not isinstance(deadline, bool):
        if time.time() > float(deadline):
            raise PspError("PSP-E007", "已超过请求截止时间")


def _workspace(params: dict, ctx: dict) -> Path:
    root = Path(ctx.get("root") or ".").resolve()
    default = root / "var" / "blueprint-orchestrator"
    raw = str(params.get("workspace") or "").strip()
    if not raw:
        default.mkdir(parents=True, exist_ok=True)
        return default
    path = Path(raw).expanduser()
    if ".." in path.parts:
        raise PspError("PSP-E005", "拒绝目录穿越")
    if not path.is_absolute():
        path = default / path
    path = path.resolve()
    if path == Path(path.anchor):
        raise PspError("PSP-E005", "拒绝把文件系统根目录当作工作目录")
    if path.exists() and not path.is_dir():
        raise PspError("PSP-E009", "workspace 必须是目录")
    if not path.exists():
        if not path.parent.is_dir():
            raise PspError("PSP-E009", "workspace 的父目录不存在")
        path.mkdir()
    return path


def _project(params: dict, ctx: dict) -> tuple[Path, Path]:
    workspace = _workspace(params, ctx)
    raw = str(params.get("project_path") or "").strip()
    if raw:
        path = Path(raw).expanduser()
        if ".." in path.parts:
            raise PspError("PSP-E005", "拒绝目录穿越")
        if not path.is_absolute():
            path = workspace / path
        path = path.resolve()
        base = workspace.resolve()
        if path != base and base not in path.parents:
            raise PspError("PSP-E005", "项目路径越出工作目录")
        return workspace, path
    blueprint_id = str(params.get("blueprint_id") or "").strip()
    if not ID_RE.match(blueprint_id):
        raise PspError("PSP-E009", "需要合规的 blueprint_id 或 project_path")
    return workspace, workspace / blueprint_id


def _done(data: dict, summary: str, warnings: list[str] | None = None) -> dict:
    return {
        "data": data,
        "engine": ENGINE,
        "engine_version": VERSION,
        "warnings": list(warnings or []),
        "output_summary": summary,
    }


def _create(params: dict, ctx: dict) -> dict:
    goal = params.get("goal")
    if not isinstance(goal, str):
        raise PspError("PSP-E009", "goal 必须是字符串")
    mode = str(params.get("mode") or "")
    title = params.get("title") or ""
    if not isinstance(title, str):
        raise PspError("PSP-E009", "title 必须是字符串")
    nodes = None
    if "nodes" in params and params.get("nodes") is not None:
        nodes = edict.normalize_custom(params.get("nodes"))
    doc = edict.create_document(goal, mode, title, nodes)
    workspace = _workspace(params, ctx)
    project = workspace / doc["id"]
    edict.save_project(project, doc)
    return _done(edict.public_doc(doc), f"mode={mode} id={doc['id']}")


def _review(params: dict, ctx: dict) -> dict:
    _workspace_unused, project = _project(params, ctx)
    doc = edict.load_project(project)
    decision = str(params.get("decision") or "")
    comment = params.get("comment") or ""
    if not isinstance(comment, str):
        raise PspError("PSP-E009", "comment 必须是字符串")
    messages = edict.apply_review(doc, decision, comment)
    edict.save_project(project, doc)
    data = edict.public_doc(doc)
    data["finding_messages"] = messages
    warnings = [item for item in messages if decision == "inspect"]
    return _done(data, f"decision={decision} status={doc['status']}", warnings)


def _relative_output(project: Path, raw: str) -> str:
    path = Path(raw.strip())
    if not raw.strip() or path.is_absolute() or ".." in path.parts:
        raise PspError("PSP-E005", "产出路径必须是项目目录内的相对路径")
    dest = (project / path).resolve()
    base = project.resolve()
    if dest != base and base not in dest.parents:
        raise PspError("PSP-E005", "产出路径越出项目目录")
    return path.as_posix()


def _update(params: dict, ctx: dict) -> dict:
    _workspace_unused, project = _project(params, ctx)
    doc = edict.load_project(project)
    node_id = str(params.get("node_id") or "").strip()
    if not node_id:
        raise PspError("PSP-E009", "缺少 node_id")
    output = None
    if params.get("output_path"):
        if not isinstance(params.get("output_path"), str):
            raise PspError("PSP-E009", "output_path 必须是字符串")
        output = _relative_output(project, params["output_path"])
        target = project / output
        if not target.exists():
            pass
    note = params.get("note")
    if note is not None and not isinstance(note, str):
        raise PspError("PSP-E009", "note 必须是字符串")
    role = params.get("role")
    if role is not None and not isinstance(role, str):
        raise PspError("PSP-E009", "role 必须是字符串")
    status = params.get("status")
    if status is not None and not isinstance(status, str):
        raise PspError("PSP-E009", "status 必须是字符串")
    result = edict.update_node(
        doc, node_id,
        status=status, role=role, output_path=output, note=note,
    )
    if output and not (project / output).exists():
        result["warnings"].append("产出路径尚未落盘")
    edict.save_project(project, doc)
    data = edict.public_doc(doc)
    data["node"] = result["node"]
    return _done(data, f"node={node_id} status={result['node']['status']}", result["warnings"])


def _export(params: dict, ctx: dict) -> dict:
    _workspace_unused, project = _project(params, ctx)
    doc = edict.load_project(project)
    fmt = str(params.get("format") or "all")
    if fmt not in {"json", "mermaid", "report", "all"}:
        raise PspError("PSP-E009", "format 只能是 json、mermaid、report 或 all")
    chart = edict.mermaid(doc)
    body = edict.report(doc)
    data = edict.public_doc(doc)
    data["mermaid"] = chart
    data["report"] = body
    written = []
    if params.get("write"):
        folder = project / "export"
        folder.mkdir(exist_ok=True)
        if fmt in {"json", "all"}:
            (folder / "blueprint.json").write_text(
                __import__("json").dumps(edict.public_doc(doc), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            written.append("blueprint.json")
        if fmt in {"mermaid", "all"}:
            (folder / "topology.mmd").write_text(chart, encoding="utf-8")
            written.append("topology.mmd")
        if fmt in {"report", "all"}:
            (folder / "report.md").write_text(body, encoding="utf-8")
            written.append("report.md")
    data["written"] = written
    if fmt == "mermaid":
        data.pop("nodes", None)
    return _done(data, f"format={fmt} status={doc['status']}")
