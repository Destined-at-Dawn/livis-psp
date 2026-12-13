# -*- coding: utf-8 -*-
"""li-edict 蓝图：中书省规划，门下省可封驳，尚书省派发，回奏归档。

每张蓝图是工作目录下的一个项目文件夹。本模块不启动外部代理。
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from psp.errors import PspError

MODES = {"think-through", "delegate", "execute"}
STATUSES = {"pending", "running", "paused", "done", "blocked"}
ROLES = {"", "总负责", "组长", "执行"}
NODE_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
MAX_NODES = 80
MAX_GOAL = 2000


def new_id() -> str:
    return "bp_" + uuid.uuid4().hex[:12]


def default_nodes(mode: str, goal: str) -> list[dict]:
    nodes = [
        _node("zhongshu-plan", "中书省·规划", "plan", "zhongshu", "总负责", [], goal),
        _node("menxia-review", "门下省·审议", "review", "menxia", "总负责", ["zhongshu-plan"], "审议规划是否可放行"),
    ]
    if mode == "think-through":
        nodes.append(_node("archive", "回奏归档", "report", "archive", "总负责", ["menxia-review"], "只归档结论，不派执行"))
    elif mode == "delegate":
        nodes += [
            _node("shangshu-dispatch", "尚书省·派发", "dispatch", "shangshu", "总负责", ["menxia-review"], "把已放行的工作派给组长"),
            _node("lead-track", "组长拆分", "execute", "shangshu", "组长", ["shangshu-dispatch"], "拆成可交付的小块"),
            _node("exec-track", "执行交付", "execute", "shangshu", "执行", ["lead-track"], "按组长拆分完成交付"),
            _node("archive", "回奏归档", "report", "archive", "总负责", ["exec-track"], "汇总交付与未完成项"),
        ]
    else:
        nodes += [
            _node("shangshu-exec", "尚书省·执行", "execute", "shangshu", "执行", ["menxia-review"], "放行后执行"),
            _node("archive", "回奏归档", "report", "archive", "总负责", ["shangshu-exec"], "汇总执行结果"),
        ]
    return nodes


def _node(node_id: str, title: str, kind: str, province: str, role: str, depends: list[str], brief: str) -> dict:
    return {
        "id": node_id,
        "title": title,
        "kind": kind,
        "province": province,
        "status": "pending",
        "role": role,
        "depends_on": list(depends),
        "outputs": [],
        "brief": brief,
        "note": "",
    }


def normalize_custom(raw) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise PspError("PSP-E009", "nodes 必须是非空数组")
    if len(raw) > MAX_NODES:
        raise PspError("PSP-E011", f"节点超过 {MAX_NODES}")
    nodes = []
    for item in raw:
        if not isinstance(item, dict):
            raise PspError("PSP-E009", "每个节点必须是对象")
        node_id = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        if not NODE_ID_RE.match(node_id):
            raise PspError("PSP-E009", f"节点 id 不合规：{node_id}")
        if not title or len(title) > 80:
            raise PspError("PSP-E009", "节点 title 不能为空且不超过 80 字")
        kind = str(item.get("kind") or "execute")
        if kind not in {"plan", "review", "dispatch", "execute", "report"}:
            raise PspError("PSP-E009", f"未知节点类型：{kind}")
        province = str(item.get("province") or "shangshu")
        if province not in {"zhongshu", "menxia", "shangshu", "archive"}:
            raise PspError("PSP-E009", f"未知省署：{province}")
        status = str(item.get("status") or "pending")
        if status not in STATUSES:
            raise PspError("PSP-E009", f"未知节点状态：{status}")
        role = str(item.get("role") or "")
        if role not in ROLES:
            raise PspError("PSP-E009", "负责人角色只能是总负责、组长或执行")
        depends = item.get("depends_on") or []
        if not isinstance(depends, list) or any(not isinstance(x, str) for x in depends):
            raise PspError("PSP-E009", "depends_on 必须是字符串数组")
        nodes.append({
            "id": node_id,
            "title": title,
            "kind": kind,
            "province": province,
            "status": status,
            "role": role,
            "depends_on": depends,
            "outputs": [],
            "brief": str(item.get("brief") or "")[:500],
            "note": "",
        })
    return nodes


def find_cycles(nodes: list[dict]) -> list[str]:
    ids = {node["id"] for node in nodes}
    graph = {node["id"]: [dep for dep in node["depends_on"] if dep in ids] for node in nodes}
    seen = set()
    stack = set()

    def walk(node_id: str) -> bool:
        if node_id in stack:
            return True
        if node_id in seen:
            return False
        stack.add(node_id)
        for dep in graph.get(node_id, []):
            if walk(dep):
                return True
        stack.remove(node_id)
        seen.add(node_id)
        return False

    for node_id in graph:
        if walk(node_id):
            return [node_id]
    return []


def reaches(nodes: list[dict], start: str, targets: set[str]) -> bool:
    graph = {node["id"]: list(node["depends_on"]) for node in nodes}
    seen = set()
    stack = [start]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        if current in targets and current != start:
            return True
        stack.extend(graph.get(current, []))
    return False


def findings_for(doc: dict) -> list[dict]:
    nodes = doc["nodes"]
    found = []
    if not str(doc.get("goal") or "").strip():
        found.append({"id": "goal", "severity": "block", "message": "目标为空"})
    ids = [node["id"] for node in nodes]
    if len(ids) != len(set(ids)):
        found.append({"id": "duplicate", "severity": "block", "message": "节点 id 重复"})
    known = set(ids)
    for node in nodes:
        if not node.get("title"):
            found.append({"id": "title", "severity": "block", "message": f"{node['id']} 缺少标题"})
        for dep in node["depends_on"]:
            if dep not in known:
                found.append({"id": "missing-dep", "severity": "block", "message": f"{node['id']} 依赖了不存在的 {dep}"})
        if node["kind"] == "execute" and node.get("role") not in {"总负责", "组长", "执行"}:
            found.append({"id": "role", "severity": "block", "message": f"执行节点 {node['id']} 没有负责人角色"})
        if node["kind"] == "execute" and not node.get("brief"):
            found.append({"id": "acceptance", "severity": "warn", "message": f"执行节点 {node['id']} 没有验收说明"})
    if find_cycles(nodes):
        found.append({"id": "cycle", "severity": "block", "message": "节点依赖存在循环"})
    if not any(node["kind"] == "plan" for node in nodes):
        found.append({"id": "no-plan", "severity": "block", "message": "缺少中书省规划节点"})
    if not any(node["kind"] == "review" for node in nodes):
        found.append({"id": "no-review", "severity": "block", "message": "缺少门下省审议节点"})
    review_ids = {node["id"] for node in nodes if node["kind"] == "review"}
    mode = doc.get("mode")
    if mode in {"delegate", "execute"}:
        for node in nodes:
            if node["kind"] == "execute" and not reaches(nodes, node["id"], review_ids):
                found.append({
                    "id": "bypass",
                    "severity": "block",
                    "message": f"执行节点 {node['id']} 没有经过门下省审议",
                })
    if mode == "think-through" and any(node["kind"] == "execute" for node in nodes):
        found.append({"id": "think-execute", "severity": "block", "message": "think-through 不应包含执行节点"})
    return found


def create_document(goal: str, mode: str, title: str, nodes: list[dict] | None) -> dict:
    if mode not in MODES:
        raise PspError("PSP-E009", "mode 只能是 think-through、delegate 或 execute")
    goal = goal.strip()
    if not goal:
        raise PspError("PSP-E009", "goal 不能为空")
    if len(goal) > MAX_GOAL:
        raise PspError("PSP-E011", "goal 过长")
    if title and len(title) > 80:
        raise PspError("PSP-E011", "title 过长")
    chosen = nodes if nodes is not None else default_nodes(mode, goal)
    doc = {
        "id": new_id(),
        "title": (title or goal).strip()[:80],
        "goal": goal,
        "mode": mode,
        "status": "draft",
        "phase": "planning",
        "nodes": chosen,
        "reviews": [],
    }
    blocked = [item for item in findings_for(doc) if item["severity"] == "block" and item["id"] in {"cycle", "duplicate", "missing-dep"}]
    if blocked:
        raise PspError("PSP-E009", blocked[0]["message"], detail={"findings": blocked})
    return doc


def apply_review(doc: dict, decision: str, comment: str) -> list[str]:
    if decision not in {"pass", "veto", "inspect"}:
        raise PspError("PSP-E009", "decision 只能是 pass、veto 或 inspect")
    comment = comment.strip()
    if decision == "veto" and not comment:
        raise PspError("PSP-E009", "封驳必须写明理由")
    found = findings_for(doc)
    blocks = [item for item in found if item["severity"] == "block"]
    if decision == "pass" and blocks:
        raise PspError("PSP-E009", "审议未通过：存在阻断项", detail={"findings": blocks})
    doc["reviews"].append({
        "decision": decision,
        "comment": comment,
        "findings": found,
    })
    if decision == "inspect":
        return [item["message"] for item in found]
    if decision == "pass":
        doc["status"] = "approved"
        doc["phase"] = "dispatch"
        for node in doc["nodes"]:
            if node["kind"] == "review":
                node["status"] = "done"
            elif node["kind"] == "plan":
                node["status"] = "done"
    else:
        doc["status"] = "rejected"
        doc["phase"] = "planning"
        for node in doc["nodes"]:
            if node["kind"] == "review":
                node["status"] = "blocked"
            elif node["kind"] == "plan":
                node["status"] = "pending"
            elif node["kind"] in {"execute", "dispatch"}:
                node["status"] = "blocked"
    return [item["message"] for item in found]


def update_node(doc: dict, node_id: str, *, status: str | None, role: str | None,
                output_path: str | None, note: str | None) -> dict:
    node = next((item for item in doc["nodes"] if item["id"] == node_id), None)
    if node is None:
        raise PspError("PSP-E010", "找不到节点")
    if node["kind"] == "review" or node["province"] == "menxia":
        raise PspError("PSP-E009", "审议节点只能经由 blueprint.review 变更")
    if status is not None:
        if status not in STATUSES:
            raise PspError("PSP-E009", "节点状态只能是 pending、running、paused、done 或 blocked")
        if status in {"running", "done"} and node["kind"] in {"execute", "dispatch", "report"}:
            if doc["status"] not in {"approved", "running", "archived"}:
                raise PspError("PSP-E009", "门下省尚未放行")
            by_id = {item["id"]: item for item in doc["nodes"]}
            for dep in node["depends_on"]:
                dep_node = by_id.get(dep)
                if dep_node is None or dep_node["status"] != "done":
                    raise PspError("PSP-E009", "前置节点尚未完成")
        node["status"] = status
    if role is not None:
        if role not in ROLES or role == "":
            raise PspError("PSP-E009", "负责人角色只能是总负责、组长或执行")
        node["role"] = role
    if note is not None:
        if len(note) > 2000:
            raise PspError("PSP-E011", "note 过长")
        node["note"] = note
    if output_path is not None:
        if output_path not in node["outputs"]:
            node["outputs"].append(output_path)
    if status == "running" and doc["status"] == "approved":
        doc["status"] = "running"
        doc["phase"] = "dispatch"
    if doc["nodes"] and all(item["status"] == "done" for item in doc["nodes"]):
        doc["status"] = "archived"
        doc["phase"] = "archive"
    warnings = []
    if node["kind"] == "execute" and node["status"] == "done" and not node["outputs"]:
        warnings.append(f"{node['id']} 已标完成，但没有产出路径")
    return {"node": node, "warnings": warnings}


def mermaid(doc: dict) -> str:
    lines = ["flowchart TD"]
    used = {}
    for index, node in enumerate(doc["nodes"]):
        token = re.sub(r"[^A-Za-z0-9_]", "_", node["id"])
        if not token or token[0].isdigit():
            token = f"n{index}_{token}"
        used[node["id"]] = token
        label = node["title"].replace('"', "'").replace("]", "）").replace("[", "（").replace("\n", " ")
        lines.append(f'  {token}["{label} ({node["status"]})"]')
    for node in doc["nodes"]:
        for dep in node["depends_on"]:
            if dep in used:
                lines.append(f"  {used[dep]} --> {used[node['id']]}")
    return "\n".join(lines) + "\n"


def report(doc: dict) -> str:
    latest = doc["reviews"][-1] if doc["reviews"] else None
    lines = [
        f"# 回奏：{doc['title']}",
        "",
        f"- 目标：{doc['goal']}",
        f"- 模式：{doc['mode']}",
        f"- 状态：{doc['status']}",
        f"- 阶段：{doc['phase']}",
        "",
        "## 门下省审议",
    ]
    if latest:
        lines.append(f"- 最近决定：{latest['decision']}")
        lines.append(f"- 理由：{latest['comment'] or '（无）'}")
    else:
        lines.append("- 还没有审议记录")
    lines += ["", "## 节点"]
    unfinished = []
    for node in doc["nodes"]:
        lines.append(f"- [{node['status']}] {node['title']}（{node['role'] or '未指派'}）")
        if node["status"] != "done":
            unfinished.append(node["title"])
    lines += ["", "## 产出"]
    produced = False
    for node in doc["nodes"]:
        for item in node["outputs"]:
            produced = True
            lines.append(f"- {node['id']}: {item}")
    if not produced:
        lines.append("- （无）")
    lines += ["", "## 未完成"]
    lines += [f"- {item}" for item in unfinished] or ["- （无）"]
    lines += [
        "",
        "## 能力边界",
        "本回奏只归档蓝图状态，不代表外部代理已经执行。",
        "",
    ]
    return "\n".join(lines)


def edict_text(doc: dict) -> str:
    return "\n".join([
        f"# {doc['title']}",
        "",
        f"目标：{doc['goal']}",
        "",
        f"模式：{doc['mode']}",
        "",
        "编排：中书省规划 → 门下省审议（可封驳）→ 尚书省派发 → 回奏归档。",
        "本目录不执行外部代理。",
        "",
    ])


def save_project(project: Path, doc: dict) -> None:
    project.mkdir(parents=True, exist_ok=True)
    (project / "nodes").mkdir(exist_ok=True)
    (project / "artifacts").mkdir(exist_ok=True)
    target = project / "blueprint.json"
    temporary = project / "blueprint.json.tmp"
    temporary.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target)
    (project / "edict.md").write_text(edict_text(doc), encoding="utf-8")


def load_project(project: Path) -> dict:
    path = project / "blueprint.json"
    if not path.is_file():
        raise PspError("PSP-E010", "项目目录里没有 blueprint.json")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PspError("PSP-E010", "blueprint.json 无法解析") from exc
    if not isinstance(doc, dict) or "nodes" not in doc:
        raise PspError("PSP-E010", "blueprint.json 不是蓝图")
    return doc


def public_doc(doc: dict) -> dict:
    return {
        "blueprint_id": doc["id"],
        "title": doc["title"],
        "goal": doc["goal"],
        "mode": doc["mode"],
        "status": doc["status"],
        "phase": doc["phase"],
        "project_name": doc["id"],
        "nodes": doc["nodes"],
        "reviews": [
            {"decision": item["decision"], "comment": item["comment"], "findings": item["findings"]}
            for item in doc["reviews"]
        ],
    }
