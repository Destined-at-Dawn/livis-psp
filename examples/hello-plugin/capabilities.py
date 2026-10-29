# -*- coding: utf-8 -*-
"""最小插件实现：一个能力，无副作用。

约定：handle(capability, params, ctx) 返回
    {"data": ..., "engine": ..., "engine_version": ..., "warnings": [...]}
所有可预期失败抛 PspError，宿主会转成协议错误。
"""
from __future__ import annotations

from psp.errors import PspError

ENGINE = "builtin"
ENGINE_VERSION = "1"


def handle(capability: str, params: dict, ctx: dict) -> dict:
    if capability != "hello.greet":
        raise PspError("PSP-E015", f"未实现能力：{capability}")

    name = str(params.get("name") or "").strip() or "世界"
    if len(name) > 40:
        raise PspError("PSP-E009", "name 最长 40 个字符")

    return {
        "data": {"text": f"你好，{name}。"},
        "engine": ENGINE,
        "engine_version": ENGINE_VERSION,
        "warnings": [],
    }
