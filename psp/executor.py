# -*- coding: utf-8 -*-
"""执行器：把 registry、runtime、protocol、evidence 串成一次调用。

调用方只需要给一个 JSON 请求，拿回一个 JSON 响应；中间的路由、权限检查、
证据记录、异常转换都在这里完成。
"""
from __future__ import annotations

import time
from pathlib import Path

from .errors import PspError
from .evidence import Recorder
from .manifest import current_platform
from .protocol import Canceller, Request, fail, ok, parse_request
from .registry import Registry
from .runtime import Runtime


class Executor:
    def __init__(self, registry: Registry, *, canceller: Canceller | None = None):
        self.registry = registry
        self.canceller = canceller or Canceller()

    def execute(self, payload: dict) -> dict:
        try:
            request = parse_request(payload)
        except PspError as exc:
            # 请求本身不合法：没有可用的 request_id，用占位保持结构一致
            fake = Request(capability="", request_id=str((payload or {}).get("request_id") or ""))
            return fail(fake, exc)
        return self.execute_request(request)

    def execute_request(self, request: Request) -> dict:
        started = time.time()
        self.canceller.register(request.request_id)
        recorder = Recorder(capability=request.capability, params=dict(request.params))
        try:
            row = self.registry.resolve(request.capability)
            if row is None:
                raise PspError("PSP-E004", f"没有插件提供能力 {request.capability}",
                               detail={"hint": "psp list --capabilities 查看已安装能力"})
            plugin = self.registry.plugin(row["id"])
            if not plugin.supports_platform(current_platform()):
                raise PspError("PSP-E015", f"插件不支持当前平台 {current_platform()}",
                               detail={"platform": plugin.raw.get("platform")})

            if self.canceller.is_cancelled(request.request_id):
                raise PspError("PSP-E008", "请求在开始前被取消")

            runtime = Runtime(plugin, self.canceller)
            result = runtime.invoke(request.capability, request)
            result = result or {}

            recorder.engine = str(result.get("engine") or "")
            recorder.engine_version = str(result.get("engine_version") or "")
            for item in result.get("artifacts") or []:
                path = str((item or {}).get("path") or "")
                if path:
                    recorder.add_artifact(Path(path), role=str((item or {}).get("role") or "input"))
            for note in result.get("warnings") or []:
                recorder.note(str(note))
            return ok(
                request,
                result.get("data"),
                evidence=recorder.as_dict(output_summary=str(result.get("output_summary") or "")),
                warnings=list(result.get("warnings") or []),
                started=started,
            )
        except PspError as exc:
            return fail(request, exc, started=started)
        except Exception as exc:  # noqa: BLE001 - 兜底，绝不把栈泄露给调用方
            return fail(request, PspError("PSP-E999", f"{type(exc).__name__}: {exc}"), started=started)
        finally:
            self.canceller.release(request.request_id)

    def cancel(self, request_id: str) -> dict:
        found = self.canceller.cancel(request_id)
        return {"request_id": request_id, "cancel_requested": found}
