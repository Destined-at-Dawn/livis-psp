# -*- coding: utf-8 -*-
"""引擎路由。

内置引擎（dex / axml）用 Python 实现，随插件一起交付，永远可用。
外部引擎（jadx / apktool）只在 PATH 上探测到才算可用；探测不到时
该能力返回 unsupported，绝不返回编造的结果。

这把"某个上游项目停止维护"与"插件接口"解耦：换引擎不改协议。
"""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass

CAPABILITY_ENGINES: dict[str, list[str]] = {
    "apk.inspect": ["axml", "dex"],
    "apk.search": ["dex"],
    "apk.search.combined": ["dex"],
    "apk.references": ["dex"],
    "apk.class.decompile": ["jadx"],
    "apk.smali.inspect": ["apktool"],
    "apk.log.triage": ["builtin"],
    "apk.report": ["axml", "dex"],
}

EXTERNAL = {
    "jadx": {"executable": "jadx", "version_args": ["--version"], "provides": ["apk.class.decompile"]},
    "apktool": {"executable": "apktool", "version_args": ["--version"], "provides": ["apk.smali.inspect"]},
}


@dataclass
class EngineStatus:
    name: str
    kind: str          # builtin | external
    available: bool
    version: str = ""
    reason: str = ""

    def as_dict(self) -> dict:
        return {"engine": self.name, "kind": self.kind, "available": self.available,
                "version": self.version, "reason": self.reason}


def _version(executable: str, args: list[str]) -> str:
    try:
        result = subprocess.run(
            [executable, *args],
            capture_output=True, timeout=12, shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if __import__("os").name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    text = (result.stdout or result.stderr).decode("utf-8", "replace").strip()
    return text.splitlines()[0][:100] if text else ""


def probe() -> dict[str, EngineStatus]:
    status: dict[str, EngineStatus] = {
        "builtin": EngineStatus("builtin", "builtin", True, "psp-apk-inspector"),
        "dex": EngineStatus("dex", "builtin", True, "psp-dex/1"),
        "axml": EngineStatus("axml", "builtin", True, "psp-axml/1"),
    }
    for name, meta in EXTERNAL.items():
        path = shutil.which(meta["executable"])
        if path:
            status[name] = EngineStatus(name, "external", True, _version(path, meta["version_args"]))
        else:
            status[name] = EngineStatus(
                name, "external", False,
                reason=f"未在 PATH 找到 {meta['executable']}；该能力需另行安装，插件不代为下载",
            )
    return status


def engines_for(capability: str, status: dict[str, EngineStatus] | None = None) -> tuple[list[str], list[str]]:
    """返回 (可用引擎, 不可用原因)。"""
    status = status or probe()
    wanted = CAPABILITY_ENGINES.get(capability, [])
    usable, reasons = [], []
    for name in wanted:
        item = status.get(name)
        if item and item.available:
            usable.append(name)
        else:
            reasons.append(item.reason if item else f"{name} 未登记")
    return usable, reasons


def supported_capabilities(status: dict[str, EngineStatus] | None = None) -> dict[str, dict]:
    status = status or probe()
    out = {}
    for capability in CAPABILITY_ENGINES:
        usable, reasons = engines_for(capability, status)
        out[capability] = {"supported": bool(usable), "engines": usable, "reasons": reasons}
    return out
