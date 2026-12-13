# -*- coding: utf-8 -*-
"""本地研究账本。来源只记录，不抓取。"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from psp.errors import PspError

GENERATOR = "org.linius.research-engine"
ENGINE = "ledger"
VERSION = "psp-research/1"
BRIEF_RE = re.compile(r"^rb_[0-9a-f]{12}$")
CONFIDENCE = {"high", "medium", "low", "unverified"}
STANCES = {"supports", "contradicts", "contextual"}
POLARITIES = {"affirm", "deny", "neutral"}
CREDENTIAL_KEY = re.compile(
    r"(?i)^(password|passwd|pwd|secret|token|api[-_]?key|access[-_]?key|private[-_]?key|"
    r"cookie|authorization|credential|session|refresh[-_]?token)$"
)
DENY_RE = re.compile(
    r"(?i)(\bnot\b|\bno\b|\bnever\b|\bfalse\b|不成立|并非|并没有|没有证据|未发现|没有提升|不足以)"
)

MAX_QUESTION = 2_000
MAX_CLAIM = 4_000
MAX_QUOTE = 2_000
MAX_SOURCE = 2_000
MAX_SUBQUESTIONS = 30
MAX_EVIDENCE = 400
MAX_TAGS = 12
MAX_STATE_BYTES = 2_000_000
DEFAULT_OVERLAP = 0.45
DEFAULT_TOLERANCE = 0.10


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def reject_credentials(value, *, where: str = "params") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if CREDENTIAL_KEY.match(str(key)):
                raise PspError("PSP-E009", f"{where} 含凭据字段，本插件不接受")
            reject_credentials(item, where=f"{where}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            reject_credentials(item, where=f"{where}[{index}]")


def call_tick(tick) -> None:
    if tick is not None:
        tick()


def as_str(value, label: str, *, required: bool = True, limit: int = 2_000) -> str:
    if value is None:
        if required:
            raise PspError("PSP-E009", f"缺少 {label}")
        return ""
    if not isinstance(value, str):
        raise PspError("PSP-E009", f"{label} 必须是字符串")
    text = value.strip()
    if required and not text:
        raise PspError("PSP-E009", f"{label} 不能为空")
    if len(text) > limit:
        raise PspError("PSP-E011", f"{label} 超过长度上限")
    return text


def as_number(value, label: str):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PspError("PSP-E009", f"{label} 必须是数值")
    number = float(value)
    if number != number or number in {float("inf"), float("-inf")}:
        raise PspError("PSP-E009", f"{label} 必须是有限数值")
    return number


def as_ratio(value, label: str, default: float) -> float:
    if value is None:
        return default
    number = as_number(value, label)
    if number < 0 or number > 1:
        raise PspError("PSP-E009", f"{label} 必须在 0 到 1 之间")
    return number


def new_brief_id() -> str:
    return "rb_" + uuid.uuid4().hex[:12]


def brief_folder(workspace: Path, brief_id: str) -> Path:
    if not isinstance(brief_id, str) or not BRIEF_RE.match(brief_id):
        raise PspError("PSP-E009", "brief_id 不合规")
    folder = (workspace / brief_id).resolve()
    base = workspace.resolve()
    if folder != base and base not in folder.parents:
        raise PspError("PSP-E005", "简报目录越出工作目录")
    return folder


def _read_json(path: Path) -> dict:
    if not path.is_file():
        raise PspError("PSP-E010", "找不到研究简报")
    if path.stat().st_size > MAX_STATE_BYTES:
        raise PspError("PSP-E011", "研究简报超过体积上限")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PspError("PSP-E010", "研究简报损坏") from exc
    if not isinstance(data, dict) or data.get("generator") != GENERATOR:
        raise PspError("PSP-E010", "研究简报不是本插件生成的")
    return data


def load_brief(workspace: Path, brief_id: str) -> tuple[Path, dict]:
    folder = brief_folder(workspace, brief_id)
    return folder, _read_json(folder / "brief.json")


def _dump(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _assert_owned(path: Path) -> None:
    if not path.exists():
        return
    if not path.is_file():
        raise PspError("PSP-E009", f"目标已存在且不是文件：{path.name}")
    try:
        old = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise PspError("PSP-E010", f"目标文件不是 UTF-8 文本：{path.name}") from exc
    if GENERATOR not in old:
        raise PspError("PSP-E009", f"目标文件已存在且不是本插件生成的：{path.name}")


def _string_list(value, label: str, *, limit: int) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PspError("PSP-E009", f"{label} 必须是数组")
    if len(value) > limit:
        raise PspError("PSP-E011", f"{label} 超过 {limit} 条")
    out = []
    seen = set()
    for item in value:
        if isinstance(item, dict):
            text = as_str(item.get("text"), f"{label} 的 text")
        else:
            text = as_str(item, label)
        key = text.casefold()
        if key in seen:
            raise PspError("PSP-E009", f"{label} 重复：{text}")
        seen.add(key)
        out.append(text)
    return out


def normalize_scope(scope) -> dict:
    if isinstance(scope, str):
        summary = as_str(scope, "scope")
        parsed = {"summary": summary, "in_scope": [], "out_of_scope": [], "time_range": "", "geography": ""}
    elif isinstance(scope, dict):
        parsed = {
            "summary": as_str(scope.get("summary"), "scope.summary", required=False, limit=2_000),
            "in_scope": _string_list(scope.get("in_scope"), "scope.in_scope", limit=MAX_SUBQUESTIONS),
            "out_of_scope": _string_list(scope.get("out_of_scope"), "scope.out_of_scope", limit=MAX_SUBQUESTIONS),
            "time_range": as_str(scope.get("time_range"), "scope.time_range", required=False, limit=200),
            "geography": as_str(scope.get("geography"), "scope.geography", required=False, limit=200),
        }
    else:
        raise PspError("PSP-E009", "scope 必须是字符串或对象")
    if not any(parsed[key] for key in ("summary", "in_scope", "out_of_scope", "time_range", "geography")):
        raise PspError("PSP-E009", "scope 不能为空")
    return parsed


def normalize_subquestions(value) -> list[dict]:
    texts = _string_list(value, "sub_questions", limit=MAX_SUBQUESTIONS)
    return [{"id": f"SQ-{index}", "text": text} for index, text in enumerate(texts, start=1)]


def classify_source(source: str) -> str:
    text = as_str(source, "source", limit=MAX_SOURCE)
    if ".." in Path(text).parts:
        raise PspError("PSP-E005", "拒绝目录穿越")
    lowered = text.lower()
    if lowered.startswith(("javascript:", "data:", "file:")):
        raise PspError("PSP-E009", "不接受该来源协议")
    if lowered.startswith(("http://", "https://")):
        host = text.split("://", 1)[1].split("/", 1)[0]
        if "@" in host:
            raise PspError("PSP-E009", "拒绝带有用户信息的 URL")
        return "url"
    return "path"


def _norm_claim(text: str) -> str:
    return re.sub(r"\s+", " ", text.casefold()).strip()


def tokens(text: str) -> set[str]:
    found = {word.casefold() for word in re.findall(r"[A-Za-z][A-Za-z0-9_-]{1,}", text)}
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        if len(run) == 2:
            found.add(run)
        found.update(run[i:i + 2] for i in range(len(run) - 1))
    return found


def jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def resolve_polarity(claim: str, explicit) -> str:
    if explicit is None:
        return "deny" if DENY_RE.search(claim) else "affirm"
    if not isinstance(explicit, str) or explicit not in POLARITIES:
        raise PspError("PSP-E009", "polarity 只能是 affirm、deny 或 neutral")
    return explicit


def create_brief(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    question = as_str(params.get("research_question"), "research_question", limit=MAX_QUESTION)
    scope = normalize_scope(params.get("scope"))
    sub_questions = normalize_subquestions(params.get("sub_questions"))
    title = as_str(params.get("title"), "title", required=False, limit=120) or question[:40]
    raw_id = params.get("brief_id")
    brief_id = new_brief_id() if raw_id in (None, "") else as_str(raw_id, "brief_id", limit=32)
    folder = brief_folder(workspace, brief_id)
    if (folder / "brief.json").exists():
        raise PspError("PSP-E009", "brief_id 已存在")
    folder.mkdir(parents=True, exist_ok=True)
    stamp = now()
    brief = {
        "generator": GENERATOR,
        "brief_id": brief_id,
        "title": title,
        "research_question": question,
        "scope": scope,
        "sub_questions": sub_questions,
        "evidence": [],
        "analysis": {"contradictions": [], "gaps": [], "coverage": []},
        "created_at": stamp,
        "updated_at": stamp,
    }
    _write_brief(folder, brief)
    warnings = ["来源 URL 只作为引用记录，本插件不抓取网页"]
    if not sub_questions:
        warnings.append("简报还没有子问题")
    return {
        "data": _public_brief(brief),
        "warnings": warnings,
        "summary": f"brief={brief_id} sub_questions={len(sub_questions)}",
    }


def _public_brief(brief: dict) -> dict:
    return {
        "brief_id": brief["brief_id"],
        "title": brief["title"],
        "research_question": brief["research_question"],
        "scope": brief["scope"],
        "sub_questions": brief["sub_questions"],
        "evidence_count": len(brief["evidence"]),
        "files": ["brief.json", "ledger.json", "ledger.md"],
    }


def _tags(value) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PspError("PSP-E009", "tags 必须是数组")
    if len(value) > MAX_TAGS:
        raise PspError("PSP-E011", f"tags 超过 {MAX_TAGS} 个")
    out = []
    seen = set()
    for item in value:
        text = as_str(item, "tag", limit=40)
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
    return out


def _id_list(value, label: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PspError("PSP-E009", f"{label} 必须是数组")
    if len(value) > 20:
        raise PspError("PSP-E011", f"{label} 过多")
    out = []
    for item in value:
        text = as_str(item, label, limit=40)
        if text not in out:
            out.append(text)
    return out


def add_evidence(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    folder, brief = load_brief(workspace, as_str(params.get("brief_id"), "brief_id", limit=32))
    if len(brief["evidence"]) >= MAX_EVIDENCE:
        raise PspError("PSP-E011", f"证据超过 {MAX_EVIDENCE} 条")
    claim = as_str(params.get("claim"), "claim", limit=MAX_CLAIM)
    source = as_str(params.get("source"), "source", limit=MAX_SOURCE)
    source_kind = classify_source(source)
    confidence = as_str(params.get("confidence"), "confidence", limit=20).lower()
    if confidence not in CONFIDENCE:
        raise PspError("PSP-E009", "confidence 只能是 high、medium、low 或 unverified")
    stance = as_str(params.get("stance") or "contextual", "stance", limit=20)
    if stance not in STANCES:
        raise PspError("PSP-E009", "stance 只能是 supports、contradicts 或 contextual")
    known = {item["id"] for item in brief["sub_questions"]}
    sub_questions = _id_list(params.get("sub_questions"), "sub_questions")
    unknown = [item for item in sub_questions if item not in known]
    if unknown:
        raise PspError("PSP-E009", "sub_questions 含有简报里不存在的 id")
    conflicts = _id_list(params.get("conflicts_with"), "conflicts_with")
    evidence_ids = {item["id"] for item in brief["evidence"]}
    missing = [item for item in conflicts if item not in evidence_ids]
    if missing:
        raise PspError("PSP-E009", "conflicts_with 指向不存在的证据")
    quote = as_str(params.get("quote"), "quote", required=False, limit=MAX_QUOTE)
    subject = as_str(params.get("subject"), "subject", required=False, limit=120)
    unit = as_str(params.get("unit"), "unit", required=False, limit=40)
    value = None
    if params.get("value") is not None:
        value = as_number(params.get("value"), "value")
    polarity = resolve_polarity(claim, params.get("polarity"))
    normalized = _norm_claim(claim)
    for item in brief["evidence"]:
        call_tick(tick)
        if item["normalized_claim"] == normalized and item["source"] == source:
            return {
                "data": {
                    "brief_id": brief["brief_id"],
                    "duplicate": True,
                    "evidence_id": item["id"],
                    "evidence_count": len(brief["evidence"]),
                },
                "warnings": ["相同主张和来源已在账本中，未重复写入"],
                "summary": f"duplicate={item['id']}",
            }
    evidence = {
        "id": f"E-{len(brief['evidence']) + 1}",
        "claim": claim,
        "normalized_claim": normalized,
        "source": source,
        "source_kind": source_kind,
        "confidence": confidence,
        "tags": _tags(params.get("tags")),
        "sub_questions": sub_questions,
        "stance": stance,
        "polarity": polarity,
        "subject": subject,
        "value": value,
        "unit": unit,
        "quote": quote,
        "conflicts_with": conflicts,
        "recorded_at": now(),
    }
    brief["evidence"].append(evidence)
    brief["updated_at"] = evidence["recorded_at"]
    _write_brief(folder, brief)
    public = dict(evidence)
    public.pop("normalized_claim", None)
    public["duplicate"] = False
    public["evidence_count"] = len(brief["evidence"])
    return {
        "data": public,
        "warnings": ["来源只写入账本，未访问网络"],
        "summary": f"evidence={evidence['id']} confidence={confidence}",
    }


def _related(left: dict, right: dict, overlap: float) -> bool:
    if left["subject"] and right["subject"] and left["subject"].casefold() == right["subject"].casefold():
        return True
    return jaccard(tokens(left["claim"]), tokens(right["claim"])) >= overlap


def _rel_diff(left: float, right: float) -> float:
    return abs(left - right) / max(abs(left), abs(right), 1e-9)


def analyze(brief: dict, *, overlap: float, tolerance: float, tick=None) -> dict:
    evidence = brief["evidence"]
    contradictions = []
    seen = set()

    def add_pair(left, right, reasons: list[str]) -> None:
        key = tuple(sorted((left["id"], right["id"])))
        if key in seen or not reasons:
            return
        seen.add(key)
        strong = {left["confidence"], right["confidence"]} <= {"high", "medium"}
        serious = strong and any(item in reasons for item in ("polarity", "numeric", "explicit"))
        contradictions.append({
            "id": f"C-{len(contradictions) + 1}",
            "evidence_ids": [key[0], key[1]],
            "sources": [left["source"], right["source"]],
            "reasons": reasons,
            "severity": "high" if serious else "medium",
            "detail": " / ".join(reasons),
        })

    for index, left in enumerate(evidence):
        call_tick(tick)
        for right in evidence[index + 1:]:
            reasons = []
            if right["id"] in left["conflicts_with"] or left["id"] in right["conflicts_with"]:
                reasons.append("explicit")
            related = _related(left, right, overlap)
            if related and {left["polarity"], right["polarity"]} == {"affirm", "deny"}:
                reasons.append("polarity")
            if related and {left["stance"], right["stance"]} == {"supports", "contradicts"}:
                reasons.append("stance")
            if (
                related
                and left["value"] is not None
                and right["value"] is not None
                and left["unit"].casefold() == right["unit"].casefold()
                and _rel_diff(left["value"], right["value"]) > tolerance
            ):
                reasons.append("numeric")
            add_pair(left, right, reasons)

    by_sq: dict[str, list] = {}
    unassigned = 0
    for item in evidence:
        if not item["sub_questions"]:
            unassigned += 1
        for sq in item["sub_questions"]:
            by_sq.setdefault(sq, []).append(item)
    gaps = []
    coverage = []
    for sub in brief["sub_questions"]:
        rows = by_sq.get(sub["id"], [])
        sources = {row["source"] for row in rows}
        strong = sum(1 for row in rows if row["confidence"] in {"high", "medium"})
        coverage.append({
            "sub_question_id": sub["id"],
            "text": sub["text"],
            "evidence": len(rows),
            "sources": len(sources),
            "strong": strong,
        })
        if not rows:
            gaps.append({"sub_question_id": sub["id"], "kind": "uncovered", "detail": "没有证据"})
            continue
        if strong == 0:
            gaps.append({"sub_question_id": sub["id"], "kind": "weak_only", "detail": "只有 low 或 unverified"})
        if len(sources) < 2:
            gaps.append({"sub_question_id": sub["id"], "kind": "single_source", "detail": "只有一个来源"})
    if unassigned:
        gaps.append({"sub_question_id": "", "kind": "unassigned", "detail": f"{unassigned} 条证据没有挂到子问题"})
    blob = "\n".join(item["claim"] + "\n" + "\n".join(item["tags"]) for item in evidence).casefold()
    for item in brief["scope"]["in_scope"]:
        if item.casefold() not in blob:
            gaps.append({"sub_question_id": "", "kind": "scope_unaddressed", "detail": item})
    for row in contradictions:
        if row["severity"] != "high":
            gaps.append({
                "sub_question_id": "",
                "kind": "unresolved_conflict",
                "detail": row["id"],
            })
    return {"contradictions": contradictions, "gaps": gaps, "coverage": coverage}


def detect_contradictions(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    folder, brief = load_brief(workspace, as_str(params.get("brief_id"), "brief_id", limit=32))
    overlap = as_ratio(params.get("overlap"), "overlap", DEFAULT_OVERLAP)
    tolerance = as_ratio(params.get("value_tolerance"), "value_tolerance", DEFAULT_TOLERANCE)
    analysis = analyze(brief, overlap=overlap, tolerance=tolerance, tick=tick)
    brief["analysis"] = analysis
    brief["updated_at"] = now()
    _write_brief(folder, brief)
    return {
        "data": {
            "brief_id": brief["brief_id"],
            "contradictions": analysis["contradictions"],
            "gaps": analysis["gaps"],
            "coverage": analysis["coverage"],
        },
        "warnings": ["冲突检测使用主体、极性和数值规则，不是模型判断"],
        "summary": (
            f"contradictions={len(analysis['contradictions'])} gaps={len(analysis['gaps'])}"
        ),
    }


def _md(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").strip()


def _cite(item: dict) -> str:
    if item["source_kind"] == "url":
        href = item["source"].replace(" ", "%20").replace(")", "%29")
        return f"[{item['id']}]({href})"
    return f"`{item['id']}`"


def render_ledger(brief: dict) -> str:
    lines = [
        f"<!-- generator: {GENERATOR} -->",
        "",
        f"# 证据账本 / Evidence ledger",
        "",
        f"- brief: `{brief['brief_id']}`",
        f"- question: {_md(brief['research_question'])}",
        "",
        "| ID | Confidence | Stance | Polarity | Source | Claim | Tags |",
        "|---|---|---|---|---|---|---|",
    ]
    for item in brief["evidence"]:
        tags = ", ".join(item["tags"])
        lines.append(
            "| {id} | {confidence} | {stance} | {polarity} | {source} | {claim} | {tags} |".format(
                id=item["id"],
                confidence=item["confidence"],
                stance=item["stance"],
                polarity=item["polarity"],
                source=_md(item["source"]),
                claim=_md(item["claim"]),
                tags=_md(tags),
            )
        )
    if not brief["evidence"]:
        lines.append("| | | | | | | |")
    lines.append("")
    return "\n".join(lines)


def render_report(brief: dict, analysis: dict) -> str:
    by_id = {item["id"]: item for item in brief["evidence"]}
    lines = [
        f"<!-- generator: {GENERATOR} -->",
        "",
        f"# {_md(brief['title'])}",
        "",
        f"> {_md(brief['research_question'])}",
        "",
        "## 范围 / Scope",
        "",
        brief["scope"]["summary"] or "（见收录与排除）",
        "",
    ]
    if brief["scope"]["in_scope"]:
        lines.append("收录 / In scope:")
        lines.extend(f"- {_md(item)}" for item in brief["scope"]["in_scope"])
        lines.append("")
    if brief["scope"]["out_of_scope"]:
        lines.append("排除 / Out of scope:")
        lines.extend(f"- {_md(item)}" for item in brief["scope"]["out_of_scope"])
        lines.append("")
    lines.append("## 子问题 / Sub-questions")
    lines.append("")
    if brief["sub_questions"]:
        lines.extend(f"- {item['id']}: {_md(item['text'])}" for item in brief["sub_questions"])
    else:
        lines.append("- （无）")
    lines.extend(["", "## 发现 / Findings", ""])
    grouped: dict[str, list] = {item["id"]: [] for item in brief["sub_questions"]}
    loose = []
    for item in brief["evidence"]:
        if not item["sub_questions"]:
            loose.append(item)
        for sq in item["sub_questions"]:
            grouped.setdefault(sq, []).append(item)
    for sub in brief["sub_questions"]:
        lines.append(f"### {sub['id']} {_md(sub['text'])}")
        lines.append("")
        rows = grouped.get(sub["id"], [])
        if not rows:
            lines.append("尚无证据。")
            lines.append("")
            continue
        for item in rows:
            lines.append(f"- {_md(item['claim'])} {_cite(item)}")
        lines.append("")
    if loose:
        lines.append("### 未归入子问题")
        lines.append("")
        lines.extend(f"- {_md(item['claim'])} {_cite(item)}" for item in loose)
        lines.append("")
    lines.extend(["## 矛盾 / Contradictions", ""])
    if analysis["contradictions"]:
        for row in analysis["contradictions"]:
            lines.append(
                f"- {row['id']} ({row['severity']}): {', '.join(row['evidence_ids'])} — {row['detail']}"
            )
    else:
        lines.append("- 未发现规则可判定的矛盾。")
    lines.extend(["", "## 证据缺口 / Gaps", ""])
    if analysis["gaps"]:
        for gap in analysis["gaps"]:
            label = gap["sub_question_id"] or "-"
            lines.append(f"- {label} {gap['kind']}: {_md(gap['detail'])}")
    else:
        lines.append("- 未发现规则可判定的缺口。")
    lines.extend(["", "## 来源 / Sources", ""])
    lines.append("| ID | Confidence | Source | Claim |")
    lines.append("|---|---|---|---|")
    for item in brief["evidence"]:
        lines.append(
            f"| {item['id']} | {item['confidence']} | {_md(item['source'])} | {_md(item['claim'])} |"
        )
    lines.append("")
    return "\n".join(lines)


def knowledge_summary(brief: dict, analysis: dict) -> dict:
    findings = []
    for sub in brief["sub_questions"]:
        rows = [item for item in brief["evidence"] if sub["id"] in item["sub_questions"]]
        findings.append({
            "sub_question_id": sub["id"],
            "text": sub["text"],
            "summary": " ".join(item["claim"] for item in rows),
            "citations": [item["id"] for item in rows],
        })
    return {
        "kind": "linius.knowledge.research-report",
        "generator": GENERATOR,
        "schema": "psp.research.report/1",
        "brief_id": brief["brief_id"],
        "title": brief["title"],
        "question": brief["research_question"],
        "scope": brief["scope"],
        "sub_questions": brief["sub_questions"],
        "findings": findings,
        "citations": [
            {
                "id": item["id"],
                "source": item["source"],
                "source_kind": item["source_kind"],
                "confidence": item["confidence"],
                "claim": item["claim"],
                "tags": item["tags"],
            }
            for item in brief["evidence"]
        ],
        "contradictions": analysis["contradictions"],
        "gaps": analysis["gaps"],
        "generated_at": now(),
    }


def export_report(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    folder, brief = load_brief(workspace, as_str(params.get("brief_id"), "brief_id", limit=32))
    analysis = analyze(brief, overlap=DEFAULT_OVERLAP, tolerance=DEFAULT_TOLERANCE, tick=tick)
    brief["analysis"] = analysis
    brief["updated_at"] = now()
    report_md = render_report(brief, analysis)
    summary = knowledge_summary(brief, analysis)
    targets = [folder / "report.md", folder / "report.json", folder / "brief.json", folder / "ledger.json", folder / "ledger.md"]
    for path in targets:
        _assert_owned(path)
    _write_brief(folder, brief)
    (folder / "report.md").write_text(report_md, encoding="utf-8")
    _dump(folder / "report.json", summary)
    return {
        "data": {
            "brief_id": brief["brief_id"],
            "files": ["report.md", "report.json"],
            "markdown": report_md,
            "summary": summary,
            "contradictions": len(analysis["contradictions"]),
            "gaps": len(analysis["gaps"]),
        },
        "warnings": ["报告中的 URL 是引用链接，插件没有访问它们"],
        "summary": f"report={brief['brief_id']} citations={len(brief['evidence'])}",
    }


def _write_brief(folder: Path, brief: dict) -> None:
    ledger = {
        "generator": GENERATOR,
        "brief_id": brief["brief_id"],
        "updated_at": brief["updated_at"],
        "evidence": brief["evidence"],
    }
    for path in (folder / "brief.json", folder / "ledger.json", folder / "ledger.md"):
        _assert_owned(path)
    _dump(folder / "brief.json", brief)
    _dump(folder / "ledger.json", ledger)
    (folder / "ledger.md").write_text(render_ledger(brief), encoding="utf-8")
