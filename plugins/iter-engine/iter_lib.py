# -*- coding: utf-8 -*-
"""HIMC 迭代：假设、测量、审计、结论。不执行实验本身。"""
from __future__ import annotations

import copy
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from psp.errors import PspError

GENERATOR = "org.linius.iter-engine"
ENGINE = "himc"
VERSION = "psp-iter/1"
ID_RE = re.compile(r"^it_[0-9a-f]{12}$")
HYP_RE = re.compile(r"^H-\d+$")
CREDENTIAL_KEY = re.compile(
    r"(?i)^(password|passwd|pwd|secret|token|api[-_]?key|access[-_]?key|private[-_]?key|"
    r"cookie|authorization|credential|session|refresh[-_]?token)$"
)
LIKELIHOOD = {"low", "medium", "high"}
DEVIL_QUESTIONS = (
    "什么观测会在一轮内证伪这条假设？ / What single observation would falsify this within one round?",
    "哪个混杂因素能在机制不成立时仍推动主指标？ / Which confound could move the primary metric without the claimed mechanism?",
    "仍能检验该主张的最小改动是什么？ / What is the smallest change that would still test the claim?",
    "哪条护栏最可能回退，为什么？ / Which guardrail is most likely to regress, and why?",
    "如果失败，这条负结果教会我们什么？ / If this fails, what does the negative result teach?",
)
SOFT_WINDOW = 3
SOFT_DELTA = 0.05
WALL_REJECTS = 3
EPS = 1e-9
MAX_STATE_BYTES = 2_000_000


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


def as_number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PspError("PSP-E009", f"{label} 必须是数值")
    number = float(value)
    if number != number or number in {float("inf"), float("-inf")}:
        raise PspError("PSP-E009", f"{label} 必须是有限数值")
    return number


def as_int(value, label: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PspError("PSP-E009", f"{label} 必须是 {lo} 到 {hi} 的整数")
    if value < lo or value > hi:
        raise PspError("PSP-E009", f"{label} 超出范围")
    return value


def new_id() -> str:
    return "it_" + uuid.uuid4().hex[:12]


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


def _read_state(path: Path) -> dict:
    if not path.is_file():
        raise PspError("PSP-E010", "找不到迭代状态")
    if path.stat().st_size > MAX_STATE_BYTES:
        raise PspError("PSP-E011", "迭代状态超过体积上限")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PspError("PSP-E010", "迭代状态损坏") from exc
    if not isinstance(data, dict) or data.get("generator") != GENERATOR:
        raise PspError("PSP-E010", "迭代状态不是本插件生成的")
    return data


def list_iterations(workspace: Path) -> list[Path]:
    found = []
    if not workspace.is_dir():
        return found
    for child in sorted(workspace.iterdir()):
        if child.is_dir() and ID_RE.match(child.name) and (child / "state.json").is_file():
            found.append(child)
    return found


def resolve_iteration(workspace: Path, raw_id) -> tuple[Path, dict]:
    if raw_id not in (None, ""):
        iteration_id = as_str(raw_id, "iteration_id", limit=32)
        if not ID_RE.match(iteration_id):
            raise PspError("PSP-E009", "iteration_id 不合规")
        folder = (workspace / iteration_id).resolve()
        base = workspace.resolve()
        if folder != base and base not in folder.parents:
            raise PspError("PSP-E005", "迭代目录越出工作目录")
        return folder, _read_state(folder / "state.json")
    found = list_iterations(workspace)
    if not found:
        raise PspError("PSP-E010", "还没有基线")
    if len(found) > 1:
        raise PspError("PSP-E009", "workspace 里有多个迭代，需要 iteration_id")
    folder = found[0]
    return folder, _read_state(folder / "state.json")


def _metric(raw, role: str, *, regression: bool = False, budget: bool = False) -> dict:
    if not isinstance(raw, dict):
        raise PspError("PSP-E009", f"metrics.{role} 必须是对象")
    direction = as_str(raw.get("direction"), f"metrics.{role}.direction", limit=8)
    if direction not in {"up", "down"}:
        raise PspError("PSP-E009", f"metrics.{role}.direction 只能是 up 或 down")
    metric = {
        "name": as_str(raw.get("name"), f"metrics.{role}.name", limit=80),
        "unit": as_str(raw.get("unit"), f"metrics.{role}.unit", required=False, limit=40),
        "direction": direction,
        "baseline": as_number(raw.get("baseline"), f"metrics.{role}.baseline"),
    }
    if role == "primary":
        floor = raw.get("noise_floor", 0.01)
        metric["noise_floor"] = as_number(floor, "metrics.primary.noise_floor")
        if metric["noise_floor"] < 0 or metric["noise_floor"] > 1:
            raise PspError("PSP-E009", "metrics.primary.noise_floor 必须在 0 到 1 之间")
    if regression:
        if "max_regression" not in raw or raw.get("max_regression") is None:
            raise PspError("PSP-E009", "metrics.guardrail.max_regression 不能为空")
        metric["max_regression"] = as_number(raw.get("max_regression"), "metrics.guardrail.max_regression")
        if metric["max_regression"] < 0:
            raise PspError("PSP-E009", "metrics.guardrail.max_regression 不能为负")
    if budget:
        if raw.get("budget") is None:
            raise PspError("PSP-E009", "metrics.cost.budget 不能为空")
        metric["budget"] = as_number(raw.get("budget"), "metrics.cost.budget")
    return metric


def parse_metrics(raw) -> dict:
    if not isinstance(raw, dict):
        raise PspError("PSP-E009", "metrics 必须是对象")
    metrics = {
        "primary": _metric(raw.get("primary"), "primary"),
        "guardrail": _metric(raw.get("guardrail"), "guardrail", regression=True),
        "cost": _metric(raw.get("cost"), "cost", budget=True),
    }
    names = [metrics[key]["name"].casefold() for key in ("primary", "guardrail", "cost")]
    if len(set(names)) < 3:
        raise PspError("PSP-E009", "三个指标的 name 必须不同")
    return metrics


def parse_premortem(value) -> list[dict]:
    if not isinstance(value, list) or not value:
        raise PspError("PSP-E009", "premortem 至少要有一条风险")
    if len(value) > 20:
        raise PspError("PSP-E011", "premortem 超过 20 条")
    rows = []
    for index, item in enumerate(value, start=1):
        if isinstance(item, str):
            risk = as_str(item, "premortem", limit=500)
            likelihood, impact, mitigation = "medium", "medium", ""
        elif isinstance(item, dict):
            risk = as_str(item.get("risk"), "premortem.risk", limit=500)
            likelihood = as_str(item.get("likelihood") or "medium", "premortem.likelihood", limit=8)
            impact = as_str(item.get("impact") or "medium", "premortem.impact", limit=8)
            mitigation = as_str(item.get("mitigation"), "premortem.mitigation", required=False, limit=500)
            if likelihood not in LIKELIHOOD or impact not in LIKELIHOOD:
                raise PspError("PSP-E009", "premortem 的 likelihood 和 impact 只能是 low、medium 或 high")
        else:
            raise PspError("PSP-E009", "premortem 的每一项必须是字符串或对象")
        rows.append({
            "id": f"R-{index}",
            "risk": risk,
            "likelihood": likelihood,
            "impact": impact,
            "mitigation": mitigation,
        })
    return rows


def _save(folder: Path, state: dict) -> None:
    path = folder / "state.json"
    _assert_owned(path)
    state["generator"] = GENERATOR
    _dump(path, state)


def _public(state: dict) -> dict:
    return {
        "iteration_id": state["iteration_id"],
        "title": state["title"],
        "goal": state["goal"],
        "falsify_if": state["falsify_if"],
        "status": state["status"],
        "metrics": state["metrics"],
        "initial_metrics": state["initial_metrics"],
        "premortem": state["premortem"],
        "structural_bound": state["structural_bound"],
        "hypothesis_count": len(state["hypotheses"]),
        "round_count": len(state["rounds"]),
        "negative_count": len(state["negative_hypotheses"]),
    }


def init_baseline(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    goal = as_str(params.get("goal"), "goal", limit=2_000)
    falsify_if = as_str(params.get("falsify_if"), "falsify_if", limit=2_000)
    metrics = parse_metrics(params.get("metrics"))
    premortem = parse_premortem(params.get("premortem"))
    title = as_str(params.get("title"), "title", required=False, limit=120) or goal[:40]
    raw_id = params.get("iteration_id")
    iteration_id = new_id() if raw_id in (None, "") else as_str(raw_id, "iteration_id", limit=32)
    if not ID_RE.match(iteration_id):
        raise PspError("PSP-E009", "iteration_id 不合规")
    folder = (workspace / iteration_id).resolve()
    base = workspace.resolve()
    if folder != base and base not in folder.parents:
        raise PspError("PSP-E005", "迭代目录越出工作目录")
    if (folder / "state.json").exists():
        raise PspError("PSP-E009", "iteration_id 已存在")
    bound = None
    if params.get("structural_bound") is not None:
        bound = as_number(params.get("structural_bound"), "structural_bound")
    folder.mkdir(parents=True, exist_ok=True)
    stamp = now()
    state = {
        "generator": GENERATOR,
        "iteration_id": iteration_id,
        "title": title,
        "goal": goal,
        "falsify_if": falsify_if,
        "status": "open",
        "stop_reasons": [],
        "metrics": metrics,
        "initial_metrics": copy.deepcopy(metrics),
        "premortem": premortem,
        "structural_bound": bound,
        "realized_risks": [],
        "hypotheses": [],
        "rounds": [],
        "negative_hypotheses": [],
        "created_at": stamp,
        "updated_at": stamp,
    }
    _save(folder, state)
    return {
        "data": _public(state),
        "warnings": ["基线已锁定。本插件不执行实验，只在审计通过后改写基线"],
        "summary": f"iteration={iteration_id} status=open",
    }


def _ensure_open(state: dict, action: str) -> None:
    if state["status"] != "open":
        raise PspError("PSP-E009", f"迭代状态是 {state['status']}，不能再{action}")


def _devil(extra) -> list[str]:
    rows = list(DEVIL_QUESTIONS)
    if extra is None:
        return rows
    if not isinstance(extra, list):
        raise PspError("PSP-E009", "devil_questions 必须是数组")
    if len(extra) > 8:
        raise PspError("PSP-E011", "devil_questions 超过 8 条")
    seen = set(rows)
    for item in extra:
        text = as_str(item, "devil_questions", limit=300)
        if text not in seen:
            rows.append(text)
            seen.add(text)
    return rows


def propose_hypothesis(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    folder, state = resolve_iteration(workspace, params.get("iteration_id"))
    _ensure_open(state, "添加假设")
    text = as_str(params.get("hypothesis"), "hypothesis", limit=2_000)
    impact = as_int(params.get("impact"), "impact", 1, 10)
    confidence = as_int(params.get("confidence"), "confidence", 1, 10)
    effort = as_int(params.get("effort"), "effort", 1, 10)
    prediction = as_number(params.get("prediction"), "prediction")
    if prediction <= 0:
        raise PspError("PSP-E009", "prediction 必须是朝目标方向的正改进量")
    ice = round(impact * confidence / effort, 2)
    default_exit = (
        f"若主指标未能朝着目标改善至少 {prediction:g}（并超过噪声带），"
        "或护栏、代价、隔离审计失败，则本假设不成立。"
    )
    falsify_if = as_str(params.get("falsify_if"), "falsify_if", required=False, limit=2_000) or default_exit
    hypothesis = {
        "id": f"H-{len(state['hypotheses']) + 1}",
        "hypothesis": text,
        "prediction": prediction,
        "impact": impact,
        "confidence": confidence,
        "effort": effort,
        "ice": ice,
        "falsify_if": falsify_if,
        "devil_questions": _devil(params.get("devil_questions")),
        "status": "proposed",
        "created_at": now(),
    }
    state["hypotheses"].append(hypothesis)
    state["updated_at"] = hypothesis["created_at"]
    _save(folder, state)
    return {
        "data": {
            "iteration_id": state["iteration_id"],
            "hypothesis": hypothesis,
        },
        "warnings": ["ICE 是 Impact × Confidence / Effort，不是实验结论"],
        "summary": f"hypothesis={hypothesis['id']} ice={ice}",
    }


def _improvement(direction: str, baseline: float, measured: float) -> float:
    delta = measured - baseline
    return delta if direction == "up" else -delta


def _relative(baseline: float, measured: float) -> float:
    return abs(measured - baseline) / max(abs(baseline), EPS)


def _worsening(direction: str, baseline: float, measured: float) -> float:
    delta = measured - baseline
    return -delta if direction == "up" else delta


def _find_hypothesis(state: dict, hypothesis_id: str) -> dict:
    if not HYP_RE.match(hypothesis_id):
        raise PspError("PSP-E009", "hypothesis_id 不合规")
    for item in state["hypotheses"]:
        if item["id"] == hypothesis_id:
            return item
    raise PspError("PSP-E010", "假设不在本迭代中")


def _confounds(value) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PspError("PSP-E009", "confounds 必须是数组")
    if len(value) > 20:
        raise PspError("PSP-E011", "confounds 过多")
    return [as_str(item, "confounds", limit=200) for item in value]


def audit_measurement(state: dict, measured: dict, *, isolated: bool, confounds: list[str]) -> list[dict]:
    primary = state["metrics"]["primary"]
    guardrail = state["metrics"]["guardrail"]
    cost = state["metrics"]["cost"]
    gain = _improvement(primary["direction"], primary["baseline"], measured["primary"])
    relative = _relative(primary["baseline"], measured["primary"])
    direction_ok = gain > EPS
    magnitude_ok = relative + EPS >= primary["noise_floor"] and gain > EPS
    worsen = _worsening(guardrail["direction"], guardrail["baseline"], measured["guardrail"])
    guardrail_ok = worsen <= guardrail["max_regression"] + EPS
    cost_ok = measured["cost"] <= cost["budget"] + EPS
    isolation_ok = isolated and not confounds
    return [
        {
            "point": "direction",
            "ok": direction_ok,
            "detail": f"preferred_delta={gain:.6g} direction={primary['direction']}",
        },
        {
            "point": "magnitude",
            "ok": magnitude_ok,
            "detail": f"relative={relative:.6g} noise_floor={primary['noise_floor']}",
        },
        {
            "point": "guardrail",
            "ok": guardrail_ok,
            "detail": f"worsening={worsen:.6g} max_regression={guardrail['max_regression']}",
        },
        {
            "point": "cost",
            "ok": cost_ok,
            "detail": f"cost={measured['cost']:.6g} budget={cost['budget']}",
        },
        {
            "point": "isolation",
            "ok": isolation_ok,
            "detail": "isolated" if isolation_ok else "存在混杂或未声明单变量",
        },
    ]


def render_negative(state: dict) -> str:
    lines = [
        f"<!-- generator: {GENERATOR} -->",
        "",
        "# 负假设账本 / Negative hypotheses",
        "",
        f"- iteration: `{state['iteration_id']}`",
        f"- goal: {state['goal']}",
        "",
    ]
    if not state["negative_hypotheses"]:
        lines.append("尚无被拒绝的假设。")
        lines.append("")
        return "\n".join(lines)
    for item in state["negative_hypotheses"]:
        lines.extend([
            f"## {item['hypothesis_id']}",
            "",
            f"- reason: {item['reason']}",
            f"- exit_criterion: {item['exit_criterion']}",
            f"- primary: {item['measured']['primary']}",
            f"- guardrail: {item['measured']['guardrail']}",
            f"- cost: {item['measured']['cost']}",
            "",
        ])
    return "\n".join(lines)


def _write_negative(folder: Path, state: dict) -> None:
    json_path = folder / "negative-hypotheses.json"
    md_path = folder / "negative-hypotheses.md"
    _assert_owned(json_path)
    _assert_owned(md_path)
    _dump(json_path, {
        "generator": GENERATOR,
        "iteration_id": state["iteration_id"],
        "negative_hypotheses": state["negative_hypotheses"],
    })
    md_path.write_text(render_negative(state), encoding="utf-8")


def record_measurement(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    folder, state = resolve_iteration(workspace, params.get("iteration_id"))
    _ensure_open(state, "记录测量")
    hypothesis_id = as_str(params.get("hypothesis_id"), "hypothesis_id", limit=20)
    hypothesis = _find_hypothesis(state, hypothesis_id)
    if hypothesis["status"] != "proposed":
        raise PspError("PSP-E009", "该假设已经有测量结论")
    measured = {
        "primary": as_number(params.get("primary"), "primary"),
        "guardrail": as_number(params.get("guardrail"), "guardrail"),
        "cost": as_number(params.get("cost"), "cost"),
    }
    if "isolated" in params and not isinstance(params.get("isolated"), bool):
        raise PspError("PSP-E009", "isolated 必须是布尔值")
    isolated = True if "isolated" not in params else bool(params.get("isolated"))
    confounds = _confounds(params.get("confounds"))
    note = as_str(params.get("note"), "note", required=False, limit=2_000)
    sample_size = None
    if params.get("sample_size") is not None:
        sample_size = as_int(params.get("sample_size"), "sample_size", 1, 1_000_000)
    audit = audit_measurement(state, measured, isolated=isolated, confounds=confounds)
    failed = [item for item in audit if not item["ok"]]
    accepted = not failed
    before = {
        "primary": state["metrics"]["primary"]["baseline"],
        "guardrail": state["metrics"]["guardrail"]["baseline"],
        "cost": state["metrics"]["cost"]["baseline"],
    }
    relative = _relative(before["primary"], measured["primary"])
    gain = _improvement(state["metrics"]["primary"]["direction"], before["primary"], measured["primary"])
    reason = "; ".join(f"{item['point']}: {item['detail']}" for item in failed)
    stamp = now()
    if accepted:
        for key in ("primary", "guardrail", "cost"):
            state["metrics"][key]["baseline"] = measured[key]
        hypothesis["status"] = "accepted"
        decision = "accept"
    else:
        hypothesis["status"] = "rejected"
        decision = "reject"
        state["negative_hypotheses"].append({
            "hypothesis_id": hypothesis["id"],
            "hypothesis": hypothesis["hypothesis"],
            "reason": reason,
            "failed_points": [item["point"] for item in failed],
            "exit_criterion": hypothesis["falsify_if"],
            "measured": measured,
            "recorded_at": stamp,
        })
        _write_negative(folder, state)
    state["rounds"].append({
        "index": len(state["rounds"]) + 1,
        "hypothesis_id": hypothesis["id"],
        "decision": decision,
        "before": before,
        "measured": measured,
        "delta_primary": gain,
        "relative_primary": relative,
        "audit": audit,
        "note": note,
        "sample_size": sample_size,
        "recorded_at": stamp,
    })
    state["updated_at"] = stamp
    _save(folder, state)
    warnings = ["五点审计未全部通过，基线保持不变" if not accepted else "五点审计通过，基线已更新"]
    if not accepted:
        warnings.append(reason)
    if sample_size == 1:
        warnings.append("sample_size 为 1，这不是重复实验")
    return {
        "data": {
            "iteration_id": state["iteration_id"],
            "hypothesis_id": hypothesis["id"],
            "decision": decision,
            "audit": audit,
            "failed_points": [item["point"] for item in failed],
            "reason": reason,
            "exit_criterion": hypothesis["falsify_if"],
            "baseline": {
                "primary": state["metrics"]["primary"]["baseline"],
                "guardrail": state["metrics"]["guardrail"]["baseline"],
                "cost": state["metrics"]["cost"]["baseline"],
            },
            "initial_baseline": {
                "primary": state["initial_metrics"]["primary"]["baseline"],
                "guardrail": state["initial_metrics"]["guardrail"]["baseline"],
                "cost": state["initial_metrics"]["cost"]["baseline"],
            },
        },
        "warnings": warnings,
        "summary": f"decision={decision} hypothesis={hypothesis['id']}",
    }


def _point_failed(round_row: dict, name: str) -> bool:
    return any(item["point"] == name and not item["ok"] for item in round_row["audit"])


def render_report(state: dict, flags: dict) -> str:
    lines = [
        f"<!-- generator: {GENERATOR} -->",
        "",
        f"# {state['title']}",
        "",
        "## 目标 / Goal",
        "",
        state["goal"],
        "",
        f"证伪条件 / Falsify if: {state['falsify_if']}",
        "",
        "## 指标 / Metric mix",
        "",
        "| Role | Name | Direction | Initial | Current |",
        "|---|---|---|---|---|",
    ]
    for role in ("primary", "guardrail", "cost"):
        current = state["metrics"][role]
        initial = state["initial_metrics"][role]
        lines.append(
            f"| {role} | {current['name']} | {current['direction']} | {initial['baseline']} | {current['baseline']} |"
        )
    lines.extend(["", "## 事前剖析 / Pre-mortem", ""])
    for risk in state["premortem"]:
        mark = "realized" if risk["id"] in state["realized_risks"] else "open"
        lines.append(f"- {risk['id']} ({mark}, {risk['likelihood']}/{risk['impact']}): {risk['risk']}")
    lines.extend(["", "## 假设 / Hypotheses", "", "| ID | ICE | Status | Prediction | Text |", "|---|---|---|---|---|"])
    for item in state["hypotheses"]:
        lines.append(
            f"| {item['id']} | {item['ice']} | {item['status']} | {item['prediction']} | {item['hypothesis']} |"
        )
    lines.extend(["", "## 轮次 / Rounds", ""])
    if state["rounds"]:
        for row in state["rounds"]:
            lines.append(
                f"- R{row['index']} {row['hypothesis_id']} {row['decision']} "
                f"Δ={row['delta_primary']:.6g} relative={row['relative_primary']:.6g}"
            )
    else:
        lines.append("- 还没有测量。")
    lines.extend(["", "## 负假设 / Negative hypotheses", ""])
    if state["negative_hypotheses"]:
        for item in state["negative_hypotheses"]:
            lines.append(f"- {item['hypothesis_id']}: {item['reason']}")
            lines.append(f"  - exit_criterion: {item['exit_criterion']}")
    else:
        lines.append("- 无。")
    lines.extend([
        "",
        "## 收敛 / Convergence",
        "",
        f"- status: {flags['status']}",
        f"- soft_convergence: {str(flags['soft_convergence']).lower()}",
        f"- guardrail_regression: {str(flags['guardrail_regression']).lower()}",
        f"- structural_wall: {str(flags['structural_wall']).lower()}",
        f"- reasons: {', '.join(flags['reasons']) or 'none'}",
        "",
    ])
    return "\n".join(lines)


def check_convergence(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    folder, state = resolve_iteration(workspace, params.get("iteration_id"))
    threshold = params.get("delta_threshold", SOFT_DELTA)
    threshold = as_number(threshold, "delta_threshold")
    if threshold <= 0 or threshold > 1:
        raise PspError("PSP-E009", "delta_threshold 必须在 (0, 1] 内")
    if "realized_risks" in params:
        raw = params.get("realized_risks")
        if not isinstance(raw, list):
            raise PspError("PSP-E009", "realized_risks 必须是数组")
        known = {item["id"] for item in state["premortem"]}
        risks = []
        for item in raw:
            text = as_str(item, "realized_risks", limit=20)
            if text not in known:
                raise PspError("PSP-E009", f"未知的事前风险：{text}")
            if text not in risks:
                risks.append(text)
        state["realized_risks"] = risks
    last = state["rounds"][-SOFT_WINDOW:]
    soft = len(last) == SOFT_WINDOW and all(row["relative_primary"] < threshold for row in last)
    guardrail = state["metrics"]["guardrail"]
    initial = state["initial_metrics"]["guardrail"]
    cumulative = _worsening(initial["direction"], initial["baseline"], guardrail["baseline"])
    guardrail_regression = cumulative > initial["max_regression"] + EPS
    if any(_point_failed(row, "guardrail") for row in state["rounds"]):
        guardrail_regression = True
    tail = 0
    for row in reversed(state["rounds"]):
        if row["decision"] != "reject":
            break
        tail += 1
    reasons = []
    if tail >= WALL_REJECTS:
        reasons.append("three_consecutive_rejections")
    bound = state["structural_bound"]
    if bound is not None:
        primary = state["metrics"]["primary"]
        hit = primary["baseline"] <= bound + EPS if primary["direction"] == "down" else primary["baseline"] >= bound - EPS
        if hit:
            reasons.append("structural_bound")
    if state["realized_risks"]:
        reasons.append("realized_risk")
    structural = bool(reasons)
    if soft:
        reasons.insert(0, "soft_convergence")
    if guardrail_regression:
        reasons.append("guardrail_regression")
    if structural or guardrail_regression:
        status = "blocked"
    elif soft:
        status = "converged"
    else:
        status = "open"
    flags = {
        "status": status,
        "soft_convergence": soft,
        "guardrail_regression": guardrail_regression,
        "structural_wall": structural,
        "reasons": reasons,
    }
    state["status"] = status
    state["stop_reasons"] = reasons
    state["updated_at"] = now()
    report = render_report(state, flags)
    summary = {
        "kind": "linius.knowledge.iteration-report",
        "generator": GENERATOR,
        "schema": "psp.iter.report/1",
        "iteration_id": state["iteration_id"],
        "goal": state["goal"],
        "falsify_if": state["falsify_if"],
        "status": status,
        "flags": flags,
        "metrics": state["metrics"],
        "initial_metrics": state["initial_metrics"],
        "hypotheses": [
            {"id": item["id"], "ice": item["ice"], "status": item["status"], "hypothesis": item["hypothesis"]}
            for item in state["hypotheses"]
        ],
        "negative_hypotheses": state["negative_hypotheses"],
        "rounds": len(state["rounds"]),
        "generated_at": state["updated_at"],
    }
    for path in (folder / "iteration-report.md", folder / "iteration-report.json", folder / "state.json"):
        _assert_owned(path)
    _save(folder, state)
    (folder / "iteration-report.md").write_text(report, encoding="utf-8")
    _dump(folder / "iteration-report.json", summary)
    return {
        "data": {
            "iteration_id": state["iteration_id"],
            "status": status,
            "soft_convergence": soft,
            "guardrail_regression": guardrail_regression,
            "structural_wall": structural,
            "reasons": reasons,
            "rounds": len(state["rounds"]),
            "files": ["iteration-report.md", "iteration-report.json"],
            "markdown": report,
            "summary": summary,
        },
        "warnings": ["收敛判断只看已记录的测量，不会补做实验"],
        "summary": f"status={status} rounds={len(state['rounds'])}",
    }
