# -*- coding: utf-8 -*-
"""HIMC 科学迭代。

psp/v1 能力名必须是点号分段，不能用下划线：

- iter.init-baseline         init_baseline
- iter.propose-hypothesis    propose_hypothesis
- iter.record-measurement    record_measurement
- iter.check-convergence     check_convergence
"""
from __future__ import annotations

import time
from pathlib import Path

from psp.errors import PspError

import iter_lib as himc

ENGINE = himc.ENGINE
VERSION = himc.VERSION


def handle(capability: str, params: dict, ctx: dict) -> dict:
    if not isinstance(params, dict):
        raise PspError("PSP-E009", "params 必须是对象")
    himc.reject_credentials(params)
    guard(ctx)
    routes = {
        "iter.init-baseline": himc.init_baseline,
        "iter.propose-hypothesis": himc.propose_hypothesis,
        "iter.record-measurement": himc.record_measurement,
        "iter.check-convergence": himc.check_convergence,
    }
    fn = routes.get(capability)
    if fn is None:
        raise PspError("PSP-E015", f"插件未实现能力：{capability}")
    result = fn(_workspace(params, ctx), params, _tick(ctx))
    return _done(result["data"], result["summary"], result.get("warnings"))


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


def _tick(ctx: dict):
    def inner() -> None:
        guard(ctx)
    return inner


def _workspace(params: dict, ctx: dict) -> Path:
    root = Path(ctx.get("root") or ".").resolve()
    default = root / "var" / "iter-engine"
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


def _done(data: dict, summary: str, warnings: list[str] | None = None) -> dict:
    return {
        "data": data,
        "engine": ENGINE,
        "engine_version": VERSION,
        "warnings": list(warnings or []),
        "output_summary": summary,
    }
