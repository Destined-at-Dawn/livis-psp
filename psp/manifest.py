# -*- coding: utf-8 -*-
"""插件清单（plugin.json）的解析与校验。

校验不依赖 jsonschema 库：本包要能在只有标准库的机器上跑，
所以这里实现所需的子集（类型、必填、枚举、格式、嵌套对象、数组项）。
schema/psp-plugin.schema.json 是给外部工具和编辑器用的同一份规则的镜像。
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .errors import PspError

SUPPORTED_API = {"psp/v1"}
MANIFEST_NAME = "plugin.json"

ID_RE = re.compile(r"^[a-z][a-z0-9]*(\.[a-z][a-z0-9-]*){1,}$")
VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z.-]+)?$")
CAP_RE = re.compile(r"^[a-z][a-z0-9]*(\.[a-z][a-z0-9-]*){1,}$")
RUNTIME_TYPES = {"python", "external-cli", "mcp", "rest", "native"}
PLATFORMS = {"windows", "macos", "linux", "android"}
PROVENANCE_MODES = {"api", "source-reuse", "reimplemented", "reference-only"}
PERMISSION_KEYS = {"filesystem", "network", "process", "device"}


@dataclass
class Plugin:
    root: Path
    raw: dict
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return str(self.raw.get("id", ""))

    @property
    def version(self) -> str:
        return str(self.raw.get("version", ""))

    @property
    def capabilities(self) -> list[dict]:
        return list(self.raw.get("capabilities") or [])

    @property
    def runtime(self) -> dict:
        return dict(self.raw.get("runtime") or {})

    @property
    def permissions(self) -> dict:
        return dict(self.raw.get("permissions") or {})

    def capability(self, name: str) -> dict | None:
        for item in self.capabilities:
            if item.get("name") == name:
                return item
        return None

    def supports_platform(self, platform: str | None = None) -> bool:
        target = platform or current_platform()
        return target in (self.raw.get("platform") or [])

    def engines(self) -> list[str]:
        out: list[str] = []
        for cap in self.capabilities:
            for engine in cap.get("engines") or []:
                if engine not in out:
                    out.append(engine)
        return out

    def provenance_for(self, engine: str) -> dict | None:
        for row in self.raw.get("provenance") or []:
            if row.get("engine") == engine:
                return row
        return None

    def summary(self) -> dict:
        return {
            "id": self.id,
            "version": self.version,
            "name": self.raw.get("name"),
            "apiVersion": self.raw.get("apiVersion"),
            "runtime": self.runtime.get("type"),
            "capabilities": [c.get("name") for c in self.capabilities],
            "platform": self.raw.get("platform"),
            "engineMissing": self.missing_engines(),
        }

    def missing_engines(self) -> list[str]:
        """声明为可选且当前探测不到的引擎。只是提示，不阻止装载。"""
        out = []
        for dep in self.raw.get("dependencies") or []:
            if dep.get("kind") == "binary" and not probe_binary(dep):
                out.append(str(dep.get("name")))
        return out


def current_platform() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def probe_binary(dep: dict) -> bool:
    """依赖探测：只看 PATH 上有没有可执行文件，不执行它。"""
    import shutil

    name = str(dep.get("executable") or dep.get("name") or "").strip()
    if not name:
        return False
    return shutil.which(name) is not None


def _req(cond: bool, errors: list[str], message: str) -> None:
    if not cond:
        errors.append(message)


def validate(raw: dict, *, strict: bool = True) -> tuple[list[str], list[str]]:
    """返回 (errors, warnings)。strict=False 时把错误降级为警告，用于审计旧插件。"""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(raw, dict):
        return ["plugin.json 顶层必须是对象"], warnings

    api = raw.get("apiVersion")
    _req(api in SUPPORTED_API, errors, f"apiVersion 必须是 {sorted(SUPPORTED_API)} 之一，实际 {api!r}")

    pid = raw.get("id")
    _req(isinstance(pid, str) and bool(ID_RE.match(pid or "")),
         errors, f"id 必须是反向域名式（如 org.example.plugin），实际 {pid!r}")

    ver = raw.get("version")
    _req(isinstance(ver, str) and bool(VERSION_RE.match(ver or "")),
         errors, f"version 必须是语义化版本 X.Y.Z，实际 {ver!r}")

    _req(bool(str(raw.get("name") or "").strip()), errors, "name 不能为空")
    _req(bool(str(raw.get("description") or "").strip()), errors, "description 不能为空")

    author = raw.get("author") or {}
    _req(isinstance(author, dict) and bool(str(author.get("name") or "").strip()),
         errors, "author.name 不能为空")

    source = raw.get("source") or {}
    _req(isinstance(source, dict) and bool(str(source.get("license") or "").strip()),
         errors, "source.license 不能为空；无许可证不得默认可复制")
    if source and source.get("license") in {"NOASSERTION", "", None}:
        warnings.append("source.license 未确认：按【无授权不得复制】处理，仅允许 API 调用或独立实现")

    runtime = raw.get("runtime") or {}
    _req(runtime.get("type") in RUNTIME_TYPES,
         errors, f"runtime.type 必须是 {sorted(RUNTIME_TYPES)} 之一，实际 {runtime.get('type')!r}")
    if runtime.get("type") == "external-cli":
        _req(bool(runtime.get("command")), errors, "external-cli 必须声明 runtime.command")
        argv = runtime.get("argv")
        _req(isinstance(argv, list) and all(isinstance(x, str) for x in (argv or [])),
             errors, "runtime.argv 必须是字符串数组；禁止传入 shell 字符串")

    platforms = raw.get("platform")
    _req(isinstance(platforms, list) and bool(platforms), errors, "platform 至少要声明一个平台")
    for item in platforms or []:
        if item not in PLATFORMS:
            errors.append(f"platform 含未知值 {item!r}")

    caps = raw.get("capabilities")
    _req(isinstance(caps, list) and bool(caps), errors, "capabilities 不能为空")
    seen: set[str] = set()
    for cap in caps or []:
        name = str((cap or {}).get("name") or "")
        if not CAP_RE.match(name):
            errors.append(f"capability 名不合规：{name!r}")
        if name in seen:
            errors.append(f"capability 重名：{name}")
        seen.add(name)
        if not isinstance(cap.get("inputSchema"), dict):
            errors.append(f"{name} 缺少 inputSchema")
        if not isinstance(cap.get("outputSchema"), dict):
            errors.append(f"{name} 缺少 outputSchema")
        engines = cap.get("engines")
        if not isinstance(engines, list) or not engines:
            errors.append(f"{name} 必须声明 engines（用哪个后端实现）")

    perms = raw.get("permissions")
    _req(isinstance(perms, dict), errors, "permissions 必须是对象（最小化声明，可为空对象）")
    for key in (perms or {}):
        if key not in PERMISSION_KEYS:
            errors.append(f"permissions 含未知键 {key!r}；未知权限一律拒绝")

    # 能力与权限一致性：需要联网的能力必须在 permissions.network 里显式声明
    network_caps = [c["name"] for c in caps or [] if (c.get("requires") or {}).get("network")]
    if network_caps and not (perms or {}).get("network"):
        errors.append(f"能力 {network_caps} 声明需要联网，但 permissions.network 未开启")
    process_caps = [c["name"] for c in caps or [] if (c.get("requires") or {}).get("process")]
    if process_caps and not (perms or {}).get("process"):
        errors.append(f"能力 {process_caps} 需要子进程，但 permissions.process 未声明")

    prov = raw.get("provenance")
    _req(isinstance(prov, list) and bool(prov), errors, "provenance 不能为空：每个外部来源都要留痕")
    for row in prov or []:
        mode = (row or {}).get("mode")
        if mode not in PROVENANCE_MODES:
            errors.append(f"provenance.mode 必须是 {sorted(PROVENANCE_MODES)} 之一，实际 {mode!r}")
        if mode in {"source-reuse", "api"} and not (row or {}).get("repo"):
            errors.append("provenance 声明复用源码或 API，必须给出 repo")
        if mode == "source-reuse" and not (row or {}).get("commit"):
            errors.append("provenance 复用源码时必须锁定 upstream commit")

    sec = raw.get("security") or {}
    if sec.get("defaultReadOnly") is not True:
        warnings.append("security.defaultReadOnly 建议为 true：默认只读，写操作单独确认")

    if strict and errors:
        return errors, warnings
    if not strict and errors:
        warnings.extend(f"[降级] {e}" for e in errors)
        errors = []
    return errors, warnings


def load(root: Path, *, strict: bool = True) -> Plugin:
    root = Path(root)
    path = root / MANIFEST_NAME
    if not path.is_file():
        raise PspError("PSP-E001", f"{root} 下没有 {MANIFEST_NAME}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise PspError("PSP-E001", f"{MANIFEST_NAME} 不是合法 JSON：{exc}") from exc
    errors, warnings = validate(raw, strict=strict)
    if errors:
        raise PspError("PSP-E001", "插件清单校验失败", detail=errors[:8])
    return Plugin(root=root, raw=raw, errors=errors, warnings=warnings)


def api_major(api: str) -> int:
    match = re.match(r"psp/v(\d+)$", api or "")
    return int(match.group(1)) if match else 0


def check_compat(plugin: Plugin, host_api: str = "psp/v1") -> None:
    """装载前检查宿主与插件的 API 主版本是否一致。"""
    mine, theirs = api_major(host_api), api_major(str(plugin.raw.get("apiVersion")))
    if theirs != mine:
        raise PspError(
            "PSP-E003",
            f"插件 API 主版本 {theirs} 与宿主 {mine} 不一致，拒绝装载",
            detail={"plugin": plugin.raw.get("apiVersion"), "host": host_api},
        )
