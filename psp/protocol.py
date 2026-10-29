# -*- coding: utf-8 -*-
"""统一工具协议：版本化 JSON 请求/响应。

请求
    {"request_id": "...", "capability": "apk.search", "params": {...},
     "timeout_ms": 30000, "context": {"caller": "agent", "page": 1}}

响应
    {"request_id": "...", "status": "ok|error|unsupported|timeout|cancelled",
     "data": ..., "evidence": {...}, "warnings": [...], "error": {"code","message"},
     "duration_ms": 123}

status 是粗粒度结果，error.code 才是可分支的稳定标识（见 errors.py）。
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field

from .errors import PspError, is_environmental

DEFAULT_TIMEOUT_MS = 30_000
MAX_TIMEOUT_MS = 600_000
MAX_RESPONSE_BYTES = 1_000_000
STATUSES = {"ok", "error", "unsupported", "timeout", "cancelled"}


@dataclass
class Request:
    capability: str
    params: dict = field(default_factory=dict)
    request_id: str = ""
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    context: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.request_id:
            self.request_id = uuid.uuid4().hex[:16]

    @property
    def deadline(self) -> float:
        return time.time() + self.timeout_ms / 1000.0

    def page(self) -> tuple[int, int]:
        """分页参数：page 从 1 开始，size 上限 500。"""
        page = int(self.params.get("page") or 1)
        size = int(self.params.get("page_size") or 50)
        return max(1, page), max(1, min(500, size))


def parse_request(payload: dict) -> Request:
    if not isinstance(payload, dict):
        raise PspError("PSP-E009", "请求必须是 JSON 对象")
    capability = str(payload.get("capability") or "").strip()
    if not capability:
        raise PspError("PSP-E009", "缺少 capability")
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        raise PspError("PSP-E009", "params 必须是对象")
    raw_timeout = payload.get("timeout_ms")
    if raw_timeout is None:
        timeout = DEFAULT_TIMEOUT_MS
    else:
        try:
            timeout = int(raw_timeout)
        except (TypeError, ValueError):
            raise PspError("PSP-E009", "timeout_ms 必须是整数") from None
    # 显式传 0 或负数视为非法，不静默改成默认值——调用方要能发现自己的错
    if timeout <= 0 or timeout > MAX_TIMEOUT_MS:
        raise PspError("PSP-E009", f"timeout_ms 必须在 1..{MAX_TIMEOUT_MS} 之间")
    context = payload.get("context") or {}
    if not isinstance(context, dict):
        raise PspError("PSP-E009", "context 必须是对象")
    return Request(
        capability=capability,
        params=params,
        request_id=str(payload.get("request_id") or ""),
        timeout_ms=timeout,
        context=context,
    )


class Canceller:
    """取消登记表。取消是协作式的：能力实现自己轮询 is_cancelled()。"""

    def __init__(self) -> None:
        self._flags: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def register(self, request_id: str) -> threading.Event:
        with self._lock:
            event = self._flags.setdefault(request_id, threading.Event())
            return event

    def cancel(self, request_id: str) -> bool:
        with self._lock:
            event = self._flags.get(request_id)
        if event is None:
            return False
        event.set()
        return True

    def is_cancelled(self, request_id: str) -> bool:
        with self._lock:
            event = self._flags.get(request_id)
        return bool(event and event.is_set())

    def release(self, request_id: str) -> None:
        with self._lock:
            self._flags.pop(request_id, None)


def truncate(data, budget: int = MAX_RESPONSE_BYTES) -> tuple[object, list[str]]:
    """按序列化体积截断，优先砍最长的列表，并留下明确提示。"""
    warnings: list[str] = []
    for _ in range(8):
        raw = json.dumps(data, ensure_ascii=False, default=str)
        if len(raw.encode("utf-8")) <= budget:
            return data, warnings

        def cut(node, key_path="data"):
            if isinstance(node, list) and len(node) > 1:
                keep = max(1, len(node) // 2)
                warnings.append(f"{key_path} 输出过大，已截断 {len(node)} → {keep} 条")
                return node[:keep]
            if isinstance(node, dict):
                longest = max(node, key=lambda k: len(json.dumps(node[k], ensure_ascii=False, default=str)), default=None)
                if longest is not None and isinstance(node[longest], (list, dict)):
                    node = dict(node)
                    node[longest] = cut(node[longest], f"{key_path}.{longest}")
                    return node
            return node

        data = cut(data)
    raw = json.dumps(data, ensure_ascii=False, default=str)
    if len(raw.encode("utf-8")) > budget:
        warnings.append("输出仍超出上限，已整体替换为摘要")
        return {"truncated": True, "preview": raw[:2000]}, warnings
    return data, warnings


def ok(request: Request, data, *, evidence: dict | None = None, warnings: list[str] | None = None,
       started: float | None = None) -> dict:
    payload, cut_warnings = truncate(data)
    return {
        "request_id": request.request_id,
        "status": "ok",
        "data": payload,
        "evidence": evidence or {},
        "warnings": list(warnings or []) + cut_warnings,
        "error": None,
        "duration_ms": _elapsed(started),
    }


def fail(request: Request, exc: PspError, *, started: float | None = None,
         warnings: list[str] | None = None) -> dict:
    status = {
        "PSP-E007": "timeout",
        "PSP-E008": "cancelled",
    }.get(exc.code)
    if status is None:
        status = "unsupported" if is_environmental(exc.code) else "error"
    return {
        "request_id": request.request_id,
        "status": status,
        "data": None,
        "evidence": {},
        "warnings": list(warnings or []),
        "error": exc.as_dict(),
        "duration_ms": _elapsed(started),
    }


def _elapsed(started: float | None) -> int:
    if started is None:
        return 0
    return int((time.time() - started) * 1000)


def dumps(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=False)
