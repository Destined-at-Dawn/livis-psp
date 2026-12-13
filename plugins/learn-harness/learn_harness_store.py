# -*- coding: utf-8 -*-
"""学习教练的本地状态：SQLite 中的摸底、路径、练习与知识图谱。

存储布局和评分规则都是为本插件写的。掌握度更新是指数滑动平均，
练习分数缺省时只用字面重合度，调用方必须把它当成启发式而不是成绩。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path

from psp.errors import PspError

MAX_TOPIC = 200
MAX_TEXT = 4000
MAX_NOTE_BYTES = 1_000_000
MAX_EXTRACT = 500
MAX_PREREQ = 200
WEAK_LINE = 0.6
EMA_ALPHA = 0.35

SCHEMA = """
CREATE TABLE IF NOT EXISTS diagnoses (
    id TEXT PRIMARY KEY,
    learner_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    mastery REAL NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    learner_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    diagnosis_id TEXT,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS practices (
    id TEXT PRIMARY KEY,
    learner_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    plan_id TEXT,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mastery (
    learner_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    value REAL NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (learner_id, topic)
);
CREATE TABLE IF NOT EXISTS nodes (
    id TEXT PRIMARY KEY,
    learner_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edges (
    id TEXT PRIMARY KEY,
    learner_id TEXT NOT NULL,
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    relation TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (learner_id, src, dst, relation)
);
"""

DEFAULT_STAGES = (
    ("align", "概念对齐", "用一句话写出这个主题要解决的问题，并标出它不解决什么"),
    ("foundation", "前置补齐", "只补摸底里低于阈值的子技能，不扩大范围"),
    ("core", "核心命题", "写下一条可以拿例子检验的命题"),
    ("drill", "练习巩固", "用一道练习更新掌握度"),
    ("capture", "入图沉淀", "把命题和它依赖的前提写入知识图谱"),
)

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.+?)\s*$")
WIKI_RE = re.compile(r"\[\[([^\[\]]{1,80})\]\]")
THEREFORE_RE = re.compile(r"^(.{2,500}?)(?:因此|所以)(.{2,500})$")
THEREFORE_EN_RE = re.compile(r"^(.{2,500}?)\s+therefore\s+(.{2,500})$", re.IGNORECASE)


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def topic_node_id(learner_id: str, topic: str) -> str:
    digest = hashlib.sha256(f"{learner_id}\n{topic}".encode("utf-8")).hexdigest()[:16]
    return f"topic_{digest}"


def band_of(mastery: float) -> str:
    if mastery < 0.35:
        return "novice"
    if mastery < 0.60:
        return "developing"
    if mastery < 0.85:
        return "proficient"
    return "advanced"


def as_mastery(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PspError("PSP-E009", "mastery 必须是 0 到 1 的数值，或 0 到 100 的百分数")
    number = float(value)
    if 1 < number <= 100:
        number = number / 100.0
    if number < 0 or number > 1:
        raise PspError("PSP-E009", "mastery 超出范围")
    return round(number, 4)


def coverage_score(response: str, reference: str) -> float:
    """字面二元组重合度。这不是对错判定。"""

    def grams(text: str) -> set[str]:
        compact = re.sub(r"\s+", "", text.lower())
        if len(compact) < 2:
            return set(compact)
        return {compact[i:i + 2] for i in range(len(compact) - 1)}

    left, right = grams(response), grams(reference)
    if not left or not right:
        return 0.0
    return round(len(left & right) / len(left | right), 4)


def _topological_stages(items: list) -> list[dict]:
    if len(items) > MAX_PREREQ:
        raise PspError("PSP-E011", f"前置依赖超过 {MAX_PREREQ} 条")
    nodes: dict[str, dict] = {}
    order: list[str] = []
    for raw in items:
        if isinstance(raw, str):
            title = raw.strip()
            if not title:
                raise PspError("PSP-E009", "前置依赖不能是空字符串")
            node_id = _slug(title)
            depends: list[str] = []
        elif isinstance(raw, dict):
            node_id = str(raw.get("id") or "").strip()
            title = str(raw.get("title") or node_id).strip()
            depends = [str(x).strip() for x in (raw.get("depends_on") or []) if str(x).strip()]
            if not node_id:
                raise PspError("PSP-E009", "前置依赖对象必须包含 id")
        else:
            raise PspError("PSP-E009", "prerequisites 的每一项必须是字符串或对象")
        if node_id in nodes:
            raise PspError("PSP-E009", f"前置依赖 id 重复：{node_id}")
        if len(title) > MAX_TOPIC:
            raise PspError("PSP-E011", "前置依赖标题过长")
        nodes[node_id] = {"id": node_id, "title": title, "depends_on": depends}
        order.append(node_id)
    for node in nodes.values():
        for dep in node["depends_on"]:
            if dep not in nodes:
                raise PspError("PSP-E009", f"前置依赖引用了不存在的 id：{dep}")
            if dep == node["id"]:
                raise PspError("PSP-E009", f"前置依赖出现自环：{dep}")

    remaining = set(order)
    stages: list[dict] = []
    index = 0
    while remaining:
        ready = [node_id for node_id in order if node_id in remaining
                 and all(dep not in remaining for dep in nodes[node_id]["depends_on"])]
        if not ready:
            raise PspError("PSP-E009", "前置依赖存在循环，无法排成学习阶段")
        stages.append({
            "index": index,
            "id": f"stage-{index + 1}",
            "title": f"阶段 {index + 1}",
            "objective": "完成本阶段列出的前置，再进入下一阶段",
            "nodes": [nodes[node_id] for node_id in ready],
            "status": "current" if index == 0 else "pending",
            "proposition": "",
            "note": "",
        })
        remaining.difference_update(ready)
        index += 1
    return stages


def _slug(title: str) -> str:
    digest = hashlib.sha256(title.encode("utf-8")).hexdigest()[:10]
    return f"pre_{digest}"


def default_stages(focus: list[str]) -> list[dict]:
    stages = []
    for index, (stage_id, title, objective) in enumerate(DEFAULT_STAGES):
        stage = {
            "index": index,
            "id": stage_id,
            "title": title,
            "objective": objective,
            "nodes": [],
            "status": "current" if index == 0 else "pending",
            "proposition": "",
            "note": "",
        }
        if stage_id == "foundation" and focus:
            stage["nodes"] = [{"id": _slug(item), "title": item, "depends_on": []} for item in focus[:12]]
            stage["objective"] = "补齐这些低于阈值的子技能：" + "、".join(focus[:12])
        stages.append(stage)
    return stages


def build_stages(prerequisites, focus: list[str]) -> tuple[list[dict], str]:
    if prerequisites:
        if not isinstance(prerequisites, list):
            raise PspError("PSP-E009", "prerequisites 必须是数组")
        return _topological_stages(prerequisites), "prerequisites"
    return default_stages(focus), "default"


def extract_notes(text: str, *, topic: str, tick=None) -> tuple[list[dict], list[dict], list[str]]:
    """从 Markdown 或纯文本抽出知识点。代码块整段跳过。"""
    if len(text.encode("utf-8")) > MAX_NOTE_BYTES:
        raise PspError("PSP-E011", f"笔记超过 {MAX_NOTE_BYTES} 字节")
    warnings: list[str] = []
    nodes: list[dict] = []
    edges: list[dict] = []
    heading_stack: list[tuple[int, str]] = []
    in_fence = False
    seen: set[str] = set()

    def add_node(kind: str, body: str, source_line: int) -> str | None:
        body = re.sub(r"\s+", " ", body).strip()
        body = WIKI_RE.sub(lambda m: m.group(1), body)
        if len(body) < 2 or len(body) > MAX_TEXT:
            return None
        key = f"{kind}:{body}"
        if key in seen:
            return None
        if len(nodes) >= MAX_EXTRACT:
            raise PspError("PSP-E011", f"笔记知识点超过 {MAX_EXTRACT} 条，请拆分后再导入")
        seen.add(key)
        node_id = new_id("note")
        nodes.append({
            "id": node_id,
            "kind": kind,
            "text": body,
            "topic": topic,
            "source": "notes",
            "line": source_line,
        })
        return node_id

    for line_no, raw in enumerate(text.splitlines(), start=1):
        if tick:
            tick()
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped:
            continue
        heading = HEADING_RE.match(stripped)
        bullet = BULLET_RE.match(line)
        if heading:
            level = len(heading.group(1))
            node_id = add_node("heading", heading.group(2), line_no)
            if node_id is None:
                continue
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            if heading_stack:
                edges.append({"src": node_id, "dst": heading_stack[-1][1], "relation": "elaborates"})
            heading_stack.append((level, node_id))
            parent = node_id
        elif bullet:
            parent = add_node("point", bullet.group(1), line_no)
        elif len(stripped) >= 8 and stripped[-1] in "。.!?！？":
            parent = add_node("point", stripped, line_no)
        else:
            parent = None
        if parent and heading_stack and (not heading or heading_stack[-1][1] != parent):
            # 条列挂到当前标题下；标题自身已在上面连到父标题。
            if bullet or (parent and not heading):
                edges.append({"src": parent, "dst": heading_stack[-1][1], "relation": "elaborates"})
        clause = bullet.group(1).strip() if bullet else stripped
        match = THEREFORE_RE.match(clause) or THEREFORE_EN_RE.match(clause)
        if match:
            premise_id = add_node("proposition", match.group(1), line_no)
            conclusion_id = add_node("proposition", match.group(2), line_no)
            if premise_id and conclusion_id:
                edges.append({"src": premise_id, "dst": conclusion_id, "relation": "derived"})
        if parent:
            for wiki in WIKI_RE.findall(bullet.group(1) if bullet else stripped):
                wiki_id = add_node("point", wiki, line_no)
                if wiki_id:
                    edges.append({"src": parent, "dst": wiki_id, "relation": "elaborates"})
    if not nodes:
        warnings.append("笔记里没有抽出知识点：需要标题、列表，或以句号结尾的句子")
    return nodes, edges, warnings


class Store:
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.path = workspace / "learn.sqlite3"
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def mastery_of(self, learner_id: str, topic: str) -> float | None:
        row = self.conn.execute(
            "SELECT value FROM mastery WHERE learner_id=? AND topic=?",
            (learner_id, topic),
        ).fetchone()
        return None if row is None else float(row["value"])

    def set_mastery(self, learner_id: str, topic: str, value: float) -> None:
        self.conn.execute(
            """INSERT INTO mastery (learner_id, topic, value, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(learner_id, topic) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
            (learner_id, topic, value, now()),
        )

    def blend_mastery(self, learner_id: str, topic: str, score: float) -> tuple[float | None, float]:
        previous = self.mastery_of(learner_id, topic)
        if previous is None:
            updated = round(score, 4)
        else:
            updated = round(previous * (1 - EMA_ALPHA) + score * EMA_ALPHA, 4)
        self.set_mastery(learner_id, topic, updated)
        return previous, updated

    def save_diagnosis(self, learner_id: str, topic: str, mastery: float, payload: dict) -> str:
        diagnosis_id = new_id("dx")
        self.conn.execute(
            "INSERT INTO diagnoses (id, learner_id, topic, mastery, payload, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (diagnosis_id, learner_id, topic, mastery, json.dumps(payload, ensure_ascii=False), now()),
        )
        self.set_mastery(learner_id, topic, mastery)
        self.ensure_topic_node(learner_id, topic)
        return diagnosis_id

    def get_diagnosis(self, diagnosis_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM diagnoses WHERE id=?", (diagnosis_id,)).fetchone()
        if row is None:
            return None
        payload = json.loads(row["payload"])
        payload["diagnosis_id"] = row["id"]
        payload["learner_id"] = row["learner_id"]
        payload["topic"] = row["topic"]
        payload["mastery"] = row["mastery"]
        return payload

    def save_plan(self, learner_id: str, topic: str, diagnosis_id: str | None, payload: dict) -> str:
        plan_id = new_id("plan")
        stamp = now()
        self.conn.execute(
            """INSERT INTO plans (id, learner_id, topic, diagnosis_id, payload, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (plan_id, learner_id, topic, diagnosis_id, json.dumps(payload, ensure_ascii=False), stamp, stamp),
        )
        self._link_prerequisites(learner_id, topic, payload.get("stages") or [])
        return plan_id

    def get_plan(self, plan_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
        if row is None:
            return None
        payload = json.loads(row["payload"])
        payload.update({
            "plan_id": row["id"],
            "learner_id": row["learner_id"],
            "topic": row["topic"],
            "diagnosis_id": row["diagnosis_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        })
        return payload

    def write_plan(self, plan: dict) -> None:
        self.conn.execute(
            "UPDATE plans SET payload=?, updated_at=? WHERE id=?",
            (json.dumps({k: plan[k] for k in ("stages", "current_index", "status", "source")}, ensure_ascii=False),
             now(), plan["plan_id"]),
        )

    def save_practice(self, learner_id: str, topic: str, plan_id: str | None, payload: dict) -> str:
        practice_id = new_id("prac")
        self.conn.execute(
            "INSERT INTO practices (id, learner_id, topic, plan_id, payload, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (practice_id, learner_id, topic, plan_id, json.dumps(payload, ensure_ascii=False), now()),
        )
        return practice_id

    def ensure_topic_node(self, learner_id: str, topic: str) -> str:
        node_id = topic_node_id(learner_id, topic)
        self.conn.execute(
            """INSERT INTO nodes (id, learner_id, topic, kind, text, source, created_at)
               VALUES (?, ?, ?, 'topic', ?, 'diagnose', ?)
               ON CONFLICT(id) DO NOTHING""",
            (node_id, learner_id, topic, topic, now()),
        )
        return node_id

    def add_node(self, learner_id: str, topic: str, kind: str, text: str, source: str,
                 node_id: str | None = None) -> str:
        text = text.strip()
        if not text:
            raise PspError("PSP-E009", "知识点文本不能为空")
        if len(text) > MAX_TEXT:
            raise PspError("PSP-E011", "知识点文本过长")
        existing = self.conn.execute(
            "SELECT id FROM nodes WHERE learner_id=? AND topic=? AND kind=? AND text=?",
            (learner_id, topic, kind, text),
        ).fetchone()
        if existing:
            return str(existing["id"])
        node_id = node_id or new_id("node")
        self.conn.execute(
            "INSERT INTO nodes (id, learner_id, topic, kind, text, source, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (node_id, learner_id, topic, kind, text, source, now()),
        )
        return node_id

    def add_edge(self, learner_id: str, src: str, dst: str, relation: str) -> str | None:
        if src == dst:
            return None
        edge_id = new_id("edge")
        try:
            self.conn.execute(
                "INSERT INTO edges (id, learner_id, src, dst, relation, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (edge_id, learner_id, src, dst, relation, now()),
            )
        except sqlite3.IntegrityError:
            row = self.conn.execute(
                "SELECT id FROM edges WHERE learner_id=? AND src=? AND dst=? AND relation=?",
                (learner_id, src, dst, relation),
            ).fetchone()
            return None if row is None else str(row["id"])
        return edge_id

    def _link_prerequisites(self, learner_id: str, topic: str, stages: list[dict]) -> None:
        topic_id = self.ensure_topic_node(learner_id, topic)
        index: dict[str, str] = {}
        for stage in stages:
            for node in stage.get("nodes") or []:
                node_id = self.add_node(learner_id, topic, "prerequisite", str(node.get("title") or node["id"]), "plan")
                index[str(node["id"])] = node_id
                self.add_edge(learner_id, node_id, topic_id, "prerequisite")
        for stage in stages:
            for node in stage.get("nodes") or []:
                src = index.get(str(node["id"]))
                if not src:
                    continue
                for dep in node.get("depends_on") or []:
                    dst = index.get(str(dep))
                    if dst:
                        self.add_edge(learner_id, dst, src, "prerequisite")

    def import_extracted(self, learner_id: str, topic: str, nodes: list[dict], edges: list[dict]) -> dict:
        topic_id = self.ensure_topic_node(learner_id, topic)
        id_map: dict[str, str] = {}
        for node in nodes:
            stored = self.add_node(learner_id, topic, node["kind"], node["text"], "notes", node_id=None)
            id_map[node["id"]] = stored
            self.add_edge(learner_id, stored, topic_id, "supports")
        kept = 0
        for edge in edges:
            src = id_map.get(edge["src"])
            dst = id_map.get(edge["dst"])
            if src and dst and self.add_edge(learner_id, src, dst, edge["relation"]):
                kept += 1
        return {"nodes": len(id_map), "edges": kept}

    def query_graph(self, learner_id: str, *, topic: str | None, relation: str | None,
                    match: str, page: int, page_size: int) -> dict:
        clauses = ["learner_id=?"]
        args: list = [learner_id]
        if topic:
            if match == "contains":
                escaped = (topic.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"))
                clauses.append("lower(topic) LIKE ? ESCAPE '\\'")
                args.append(f"%{escaped}%")
            else:
                clauses.append("topic=?")
                args.append(topic)
        where = " AND ".join(clauses)
        total = self.conn.execute(f"SELECT COUNT(*) AS n FROM nodes WHERE {where}", args).fetchone()["n"]
        offset = (page - 1) * page_size
        rows = self.conn.execute(
            f"SELECT id, topic, kind, text, source, created_at FROM nodes WHERE {where} ORDER BY created_at, id LIMIT ? OFFSET ?",
            [*args, page_size, offset],
        ).fetchall()
        node_ids = [row["id"] for row in rows]
        edge_rows = []
        if node_ids:
            placeholders = ",".join("?" for _ in node_ids)
            edge_sql = (
                f"SELECT id, src, dst, relation, created_at FROM edges "
                f"WHERE learner_id=? AND src IN ({placeholders}) AND dst IN ({placeholders})"
            )
            edge_args: list = [learner_id, *node_ids, *node_ids]
            if relation:
                edge_sql += " AND relation=?"
                edge_args.append(relation)
            edge_rows = self.conn.execute(edge_sql, edge_args).fetchall()
        return {
            "total": int(total),
            "page": page,
            "page_size": page_size,
            "nodes": [dict(row) for row in rows],
            "edges": [dict(row) for row in edge_rows],
        }


def probes_for(topic: str, weak_points: list[dict]) -> list[str]:
    items = [
        f"用一句话说明「{topic}」要解决的问题。",
        f"列出「{topic}」成立所需的两个前提。",
        f"举一个「{topic}」不适用的情形。",
    ]
    for point in weak_points:
        skill = str(point.get("skill") or "")
        if skill and skill != topic:
            items.append(f"针对薄弱点「{skill}」，写下一个最小例子。")
        if len(items) >= 6:
            break
    return items


def weak_points_from(topic: str, mastery: float, signals: list) -> list[dict]:
    if not isinstance(signals, list):
        raise PspError("PSP-E009", "signals 必须是数组")
    found: list[dict] = []
    for item in signals:
        if not isinstance(item, dict):
            raise PspError("PSP-E009", "signals 的每一项必须是对象")
        skill = str(item.get("skill") or "").strip()
        if not skill:
            raise PspError("PSP-E009", "signal.skill 不能为空")
        if len(skill) > MAX_TOPIC:
            raise PspError("PSP-E011", "signal.skill 过长")
        score = as_mastery(item.get("score"))
        if score < WEAK_LINE:
            found.append({
                "skill": skill,
                "score": score,
                "reason": f"子技能得分低于 {WEAK_LINE:.2f}",
            })
    if not signals and mastery < WEAK_LINE:
        found.append({
            "skill": topic,
            "score": mastery,
            "reason": "未提供子技能拆分，主题掌握度低于阈值",
        })
    if mastery < 0.35:
        found.append({
            "skill": "前置声明",
            "score": mastery,
            "reason": "掌握度处于新手带，建议先补前置再进入新命题",
        })
    return found


def practice_prompt(kind: str, topic: str, proposition: str) -> str:
    anchor = proposition or topic
    if kind == "apply":
        return f"给「{topic}」找一个最小例子，使下面这条命题成立：{anchor}"
    if kind == "boundary":
        return f"构造一个边界，使下面这条关于「{topic}」的命题不再成立：{anchor}"
    return f"用自己的话复述这条关于「{topic}」的命题，并圈出一个关键词：{anchor}"
