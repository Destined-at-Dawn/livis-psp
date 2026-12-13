# -*- coding: utf-8 -*-
"""学习教练能力。状态只写进本次显式工作目录里的 SQLite。"""
from __future__ import annotations

import re
import time
from pathlib import Path

from psp.errors import PspError

import learn_harness_store as store

ENGINE = "coach"
VERSION = "psp-coach/1"
LEARNER_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def handle(capability: str, params: dict, ctx: dict) -> dict:
    if not isinstance(params, dict):
        raise PspError("PSP-E009", "params 必须是对象")
    guard(ctx)
    routes = {
        "learn.diagnose": _diagnose,
        "learn.plan": _plan,
        "learn.teach-step": _teach_step,
        "learn.practice": _practice,
        "learn.graph.query": _graph_query,
        "learn.notes.import": _notes_import,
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


def _ok(data: dict, summary: str, warnings: list[str] | None = None, artifacts: list | None = None) -> dict:
    payload = {
        "data": data,
        "engine": ENGINE,
        "engine_version": VERSION,
        "warnings": list(warnings or []),
        "output_summary": summary,
    }
    if artifacts:
        payload["artifacts"] = artifacts
    return payload


def _workspace(params: dict, ctx: dict) -> Path:
    root = Path(ctx.get("root") or ".").resolve()
    default = root / "var" / "learn-harness"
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


def _learner(params: dict) -> str:
    raw = str(params.get("learner_id") or "local").strip()
    if not LEARNER_RE.match(raw):
        raise PspError("PSP-E009", "learner_id 只允许字母、数字、点、下划线、冒号和短横线")
    return raw


def _topic(params: dict, key: str = "topic", *, required: bool = True) -> str:
    value = params.get(key)
    if value is None or value == "":
        if required:
            raise PspError("PSP-E009", f"缺少必填参数 {key}")
        return ""
    if not isinstance(value, str):
        raise PspError("PSP-E009", f"{key} 必须是字符串")
    text = value.strip()
    if required and not text:
        raise PspError("PSP-E009", f"{key} 不能为空")
    if len(text) > store.MAX_TOPIC:
        raise PspError("PSP-E011", f"{key} 超过长度上限")
    return text


def _strings(value, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PspError("PSP-E009", f"{name} 必须是字符串数组")
    out = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise PspError("PSP-E009", f"{name} 的每一项必须是非空字符串")
        if len(item.strip()) > store.MAX_TOPIC:
            raise PspError("PSP-E011", f"{name} 的某一项过长")
        out.append(item.strip())
    return out


def _open(params: dict, ctx: dict) -> store.Store:
    return store.Store(_workspace(params, ctx))


def _confine(workspace: Path, raw: str) -> Path:
    path = Path(str(raw).strip())
    if not str(raw).strip() or path.is_absolute() or ".." in path.parts:
        raise PspError("PSP-E005", "导出路径必须是工作目录内的相对路径")
    dest = (workspace / path).resolve()
    base = workspace.resolve()
    if dest != base and base not in dest.parents:
        raise PspError("PSP-E005", "导出路径越出工作目录")
    if dest.suffix.lower() not in {".json", ".md"}:
        raise PspError("PSP-E009", "导出文件只允许 .json 或 .md")
    dest.parent.mkdir(parents=True, exist_ok=True)
    return dest


def _user_file(raw: str, workspace: Path) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise PspError("PSP-E009", "path 不能为空")
    path = Path(raw.strip()).expanduser()
    if ".." in path.parts:
        raise PspError("PSP-E005", "拒绝目录穿越")
    if not path.is_absolute():
        path = workspace / path
    path = path.resolve()
    if not path.is_file():
        raise PspError("PSP-E010", "笔记文件不存在或不是普通文件")
    if path.stat().st_size > store.MAX_NOTE_BYTES:
        raise PspError("PSP-E011", "笔记超过体积上限")
    return path


def _diagnose(params: dict, ctx: dict) -> dict:
    topic = _topic(params)
    if "mastery" not in params:
        raise PspError("PSP-E009", "缺少必填参数 mastery")
    mastery = store.as_mastery(params.get("mastery"))
    learner = _learner(params)
    weak = store.weak_points_from(topic, mastery, params.get("signals") or [])
    payload = {
        "topic": topic,
        "mastery": mastery,
        "band": store.band_of(mastery),
        "dimensions": {
            "recall": round(min(1.0, mastery + 0.05), 4),
            "procedure": mastery,
            "transfer": round(max(0.0, mastery - 0.15), 4),
            "heuristic": True,
        },
        "weak_points": weak,
        "probes": store.probes_for(topic, weak),
        "known": _strings(params.get("known"), "known"),
        "goals": _strings(params.get("goals"), "goals"),
    }
    db = _open(params, ctx)
    try:
        diagnosis_id = db.save_diagnosis(learner, topic, mastery, payload)
        db.commit()
    finally:
        db.close()
    data = {"diagnosis_id": diagnosis_id, "learner_id": learner, **payload}
    return _ok(data, f"topic={topic} band={payload['band']} weak={len(weak)}",
               ["维度分数是由掌握度推出来的启发式，不是测量结果"])


def _plan(params: dict, ctx: dict) -> dict:
    learner = _learner(params)
    topic = _topic(params, required=False)
    diagnosis_id = str(params.get("diagnosis_id") or "").strip() or None
    focus: list[str] = []
    db = _open(params, ctx)
    try:
        if diagnosis_id:
            found = db.get_diagnosis(diagnosis_id)
            if found is None:
                raise PspError("PSP-E010", "找不到摸底记录")
            if found["learner_id"] != learner:
                raise PspError("PSP-E009", "diagnosis_id 不属于该 learner_id")
            topic = topic or found["topic"]
            focus = [item["skill"] for item in found.get("weak_points") or []
                     if item.get("skill") not in {found["topic"], "前置声明"}]
        if not topic:
            raise PspError("PSP-E009", "learn.plan 需要 topic 或 diagnosis_id")
        stages, source = store.build_stages(params.get("prerequisites"), focus)
        payload = {"stages": stages, "current_index": 0, "status": "active", "source": source}
        plan_id = db.save_plan(learner, topic, diagnosis_id, payload)
        db.commit()
    finally:
        db.close()
    return _ok(
        {"plan_id": plan_id, "learner_id": learner, "topic": topic, "diagnosis_id": diagnosis_id, **payload},
        f"topic={topic} stages={len(stages)} source={source}",
        [] if source == "prerequisites" else ["未提供前置依赖，使用了默认五阶段路径"],
    )


def _load_plan(db: store.Store, params: dict) -> dict:
    plan_id = str(params.get("plan_id") or "").strip()
    if not plan_id:
        raise PspError("PSP-E009", "缺少必填参数 plan_id")
    plan = db.get_plan(plan_id)
    if plan is None:
        raise PspError("PSP-E010", "找不到学习路径")
    learner = _learner(params)
    if plan["learner_id"] != learner:
        raise PspError("PSP-E009", "plan_id 不属于该 learner_id")
    return plan


def _teach_step(params: dict, ctx: dict) -> dict:
    action = str(params.get("action") or "current")
    if action not in {"current", "record", "advance"}:
        raise PspError("PSP-E009", "action 只能是 current、record 或 advance")
    db = _open(params, ctx)
    warnings: list[str] = []
    try:
        plan = _load_plan(db, params)
        stages = plan["stages"]
        if not stages:
            raise PspError("PSP-E010", "学习路径没有任何阶段")
        index = int(plan["current_index"])
        if index < 0 or index >= len(stages):
            raise PspError("PSP-E010", "当前阶段下标损坏")
        proposition = params.get("proposition")
        if proposition is not None and not isinstance(proposition, str):
            raise PspError("PSP-E009", "proposition 必须是字符串")
        proposition = (proposition or "").strip()
        if len(proposition) > store.MAX_TEXT:
            raise PspError("PSP-E011", "proposition 过长")
        if action == "record" and not proposition:
            raise PspError("PSP-E009", "record 需要 proposition")
        if proposition and action in {"record", "advance"}:
            stages[index]["proposition"] = proposition
            note = params.get("note")
            if note is not None and not isinstance(note, str):
                raise PspError("PSP-E009", "note 必须是字符串")
            if isinstance(note, str):
                stages[index]["note"] = note.strip()[:store.MAX_TEXT]
            topic_id = db.ensure_topic_node(plan["learner_id"], plan["topic"])
            node_id = db.add_node(plan["learner_id"], plan["topic"], "proposition", proposition, "teach")
            db.add_edge(plan["learner_id"], node_id, topic_id, "supports")
        if action == "advance":
            stages[index]["status"] = "done"
            if index + 1 < len(stages):
                plan["current_index"] = index + 1
                stages[plan["current_index"]]["status"] = "current"
            else:
                plan["status"] = "completed"
                warnings.append("学习路径已走完")
        if action in {"record", "advance"}:
            db.write_plan(plan)
            db.commit()
        current = stages[int(plan["current_index"])]
    finally:
        db.close()
    return _ok(
        {
            "plan_id": plan["plan_id"],
            "topic": plan["topic"],
            "status": plan["status"],
            "current_index": plan["current_index"],
            "current": current,
            "stages": stages,
        },
        f"action={action} index={plan['current_index']} status={plan['status']}",
        warnings,
    )


def _practice(params: dict, ctx: dict) -> dict:
    kind = str(params.get("kind") or "recall")
    if kind not in {"recall", "apply", "boundary"}:
        raise PspError("PSP-E009", "kind 只能是 recall、apply 或 boundary")
    learner = _learner(params)
    db = _open(params, ctx)
    warnings: list[str] = []
    try:
        plan = None
        plan_id = str(params.get("plan_id") or "").strip() or None
        topic = _topic(params, required=False)
        proposition = params.get("proposition") or ""
        if proposition and not isinstance(proposition, str):
            raise PspError("PSP-E009", "proposition 必须是字符串")
        proposition = str(proposition or "").strip()
        if plan_id:
            plan = _load_plan(db, params)
            topic = topic or plan["topic"]
            if not proposition:
                proposition = str(plan["stages"][int(plan["current_index"])].get("proposition") or "")
        if not topic:
            raise PspError("PSP-E009", "learn.practice 需要 topic 或 plan_id")
        prompt = params.get("prompt")
        if prompt is None:
            prompt = store.practice_prompt(kind, topic, proposition)
        elif not isinstance(prompt, str) or not prompt.strip():
            raise PspError("PSP-E009", "prompt 必须是非空字符串")
        else:
            prompt = prompt.strip()
        if len(prompt) > store.MAX_TEXT:
            raise PspError("PSP-E011", "prompt 过长")
        response = params.get("response")
        if response is not None and not isinstance(response, str):
            raise PspError("PSP-E009", "response 必须是字符串")
        response = None if response is None else response.strip()
        heuristic = False
        score = params.get("score")
        if score is None and response:
            score = store.coverage_score(response, proposition or prompt)
            heuristic = True
            warnings.append("score 来自回答与命题的字面重合度，不是对错判定")
        elif score is not None:
            score = store.as_mastery(score)
        before = db.mastery_of(learner, topic)
        after = before
        if score is None:
            warnings.append("未作答，掌握度未更新")
        else:
            before, after = db.blend_mastery(learner, topic, float(score))
            node_id = db.add_node(learner, topic, "exercise", prompt, "practice")
            topic_id = db.ensure_topic_node(learner, topic)
            db.add_edge(learner, node_id, topic_id, "derived")
        practice_id = db.save_practice(learner, topic, plan["plan_id"] if plan else None, {
            "kind": kind,
            "prompt": prompt,
            "response": response,
            "score": score,
            "heuristic": heuristic,
            "mastery_before": before,
            "mastery_after": after,
        })
        db.commit()
    finally:
        db.close()
    return _ok(
        {
            "practice_id": practice_id,
            "learner_id": learner,
            "topic": topic,
            "kind": kind,
            "prompt": prompt,
            "response": response,
            "score": score,
            "heuristic": heuristic,
            "mastery_before": before,
            "mastery_after": after,
        },
        f"topic={topic} kind={kind} score={score}",
        warnings,
    )


def _graph_query(params: dict, ctx: dict) -> dict:
    learner = _learner(params)
    topic = _topic(params, required=False)
    match = str(params.get("match") or "exact")
    if match not in {"exact", "contains"}:
        raise PspError("PSP-E009", "match 只能是 exact 或 contains")
    relation = params.get("relation")
    if relation is not None:
        if not isinstance(relation, str) or relation not in {"prerequisite", "supports", "elaborates", "derived"}:
            raise PspError("PSP-E009", "relation 不在允许的推理关系内")
    page = _as_int(params.get("page"), 1, "page", 1, 100000)
    page_size = _as_int(params.get("page_size"), 50, "page_size", 1, 500)
    fmt = str(params.get("format") or "json")
    if fmt not in {"json", "markdown"}:
        raise PspError("PSP-E009", "format 只能是 json 或 markdown")
    workspace = _workspace(params, ctx)
    db = store.Store(workspace)
    try:
        graph = db.query_graph(learner, topic=topic or None, relation=relation, match=match,
                               page=page, page_size=page_size)
        db.commit()
    finally:
        db.close()
    warnings: list[str] = []
    if graph["total"] == 0:
        warnings.append("知识图谱为空")
    markdown = _graph_markdown(graph) if fmt == "markdown" else ""
    export_name = ""
    if params.get("export_path"):
        dest = _confine(workspace, str(params.get("export_path")))
        if dest.suffix.lower() == ".md":
            dest.write_text(_graph_markdown(graph), encoding="utf-8")
        else:
            import json
            dest.write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
        export_name = dest.name
    data = {**graph, "learner_id": learner, "format": fmt, "export_name": export_name}
    if fmt == "markdown":
        data["markdown"] = markdown
    return _ok(data, f"nodes={len(graph['nodes'])} total={graph['total']}", warnings)


def _graph_markdown(graph: dict) -> str:
    lines = ["# 知识图谱", ""]
    if not graph["nodes"]:
        lines.append("当前没有命题。")
        return "\n".join(lines) + "\n"
    for node in graph["nodes"]:
        lines.append(f"- ({node['kind']}) {node['text']}")
    if graph["edges"]:
        lines += ["", "## 推理边", ""]
        for edge in graph["edges"]:
            lines.append(f"- {edge['src']} -{edge['relation']}-> {edge['dst']}")
    return "\n".join(lines) + "\n"


def _notes_import(params: dict, ctx: dict) -> dict:
    topic = _topic(params)
    learner = _learner(params)
    text = params.get("text")
    raw_path = params.get("path")
    has_text = text is not None
    has_path = bool(raw_path)
    if has_text == has_path:
        raise PspError("PSP-E009", "text 与 path 必须且只能提供一个")
    workspace = _workspace(params, ctx)
    artifacts = []
    if has_path:
        file = _user_file(str(raw_path), workspace)
        try:
            text = file.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise PspError("PSP-E010", "笔记不是 UTF-8 文本") from exc
        artifacts.append({"role": "input", "path": str(file)})
    if not isinstance(text, str):
        raise PspError("PSP-E009", "text 必须是字符串")
    nodes, edges, warnings = store.extract_notes(text, topic=topic, tick=lambda: guard(ctx))
    db = store.Store(workspace)
    try:
        imported = db.import_extracted(learner, topic, nodes, edges)
        db.commit()
    finally:
        db.close()
    return _ok(
        {"learner_id": learner, "topic": topic, "extracted": len(nodes), **imported},
        f"topic={topic} nodes={imported['nodes']} edges={imported['edges']}",
        warnings,
        artifacts,
    )


def _as_int(value, default: int, name: str, lo: int, hi: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise PspError("PSP-E009", f"{name} 必须是整数")
    if value < lo or value > hi:
        raise PspError("PSP-E009", f"{name} 超出范围")
    return value
