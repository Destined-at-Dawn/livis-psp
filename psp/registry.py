# -*- coding: utf-8 -*-
"""插件注册表：安装、启停、健康检查、能力发现、卸载。

存储是一个 JSON 文件，原子写（临时文件 + replace）。卸载不删除插件目录，
而是移动到 .removed-<id>-<时间戳>，避免用户数据与排障线索一起消失。
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path

from .errors import PspError
from .manifest import Plugin, check_compat, load

REGISTRY_FILE = "registry.json"
SCHEMA = 1


def default_home() -> Path:
    env = os.environ.get("PSP_HOME", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return Path.home() / ".psp"


class Registry:
    def __init__(self, home: Path | None = None):
        self.home = Path(home) if home else default_home()
        self.home.mkdir(parents=True, exist_ok=True)
        self.path = self.home / REGISTRY_FILE
        self.plugins_dir = self.home / "plugins"
        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._data = self._load()

    # ---------- 持久化 ----------

    def _load(self) -> dict:
        if not self.path.is_file():
            return {"schema": SCHEMA, "packages": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise PspError("PSP-E012", f"注册表损坏：{exc}") from exc
        if data.get("schema") != SCHEMA:
            raise PspError("PSP-E012", f"注册表版本不支持：{data.get('schema')}")
        data.setdefault("packages", {})
        return data

    def _save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    # ---------- 安装 ----------

    def install(self, source: Path, *, host_api: str = "psp/v1", copy: bool = True) -> dict:
        source = Path(source).resolve()
        plugin = load(source)
        check_compat(plugin, host_api)

        with self._lock:
            existing = self._data["packages"].get(plugin.id)
            if existing and existing.get("version") == plugin.version and existing.get("enabled"):
                return {"id": plugin.id, "version": plugin.version, "action": "already",
                        "path": existing.get("path"), "capabilities": existing.get("capabilities", [])}

            target = source
            if copy:
                target = self.plugins_dir / plugin.id
                if target.exists():
                    # 升级：旧版本目录改名保留，不覆盖
                    backup = self.plugins_dir / f".previous-{plugin.id}-{time.strftime('%Y%m%d-%H%M%S')}"
                    target.replace(backup)
                shutil.copytree(source, target)
                plugin = load(target)

            row = {
                "id": plugin.id,
                "version": plugin.version,
                "apiVersion": plugin.raw.get("apiVersion"),
                "name": plugin.raw.get("name"),
                "path": str(target),
                "enabled": True,
                "runtime": plugin.runtime.get("type"),
                "capabilities": [c.get("name") for c in plugin.capabilities],
                "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "platform": plugin.raw.get("platform"),
                "source": plugin.raw.get("source"),
            }
            action = "upgraded" if existing else "installed"
            self._data["packages"][plugin.id] = row
            self._save()
            return {"id": plugin.id, "version": plugin.version, "action": action,
                    "path": str(target), "capabilities": row["capabilities"],
                    "warnings": plugin.warnings}

    # ---------- 查询 ----------

    def rows(self, *, enabled_only: bool = False) -> list[dict]:
        with self._lock:
            items = list(self._data["packages"].values())
        if enabled_only:
            items = [row for row in items if row.get("enabled")]
        return sorted(items, key=lambda r: str(r.get("id")))

    def get(self, plugin_id: str) -> dict | None:
        with self._lock:
            return self._data["packages"].get(plugin_id)

    def plugin(self, plugin_id: str) -> Plugin:
        row = self.get(plugin_id)
        if not row:
            raise PspError("PSP-E004", f"未安装插件：{plugin_id}")
        path = Path(row["path"])
        if not (path / "plugin.json").is_file():
            raise PspError("PSP-E004", f"插件目录缺失：{path}")
        return load(path)

    def capabilities(self, *, enabled_only: bool = True) -> list[dict]:
        """能力发现：把所有已启用插件的能力摊平成一张表，供路由器选择。"""
        out = []
        for row in self.rows(enabled_only=enabled_only):
            try:
                plugin = self.plugin(row["id"])
            except PspError:
                continue
            for cap in plugin.capabilities:
                out.append({
                    "capability": cap.get("name"),
                    "plugin": plugin.id,
                    "version": plugin.version,
                    "summary": cap.get("summary", ""),
                    "engines": cap.get("engines") or [],
                    "requires": cap.get("requires") or {},
                    "enabled": bool(row.get("enabled")),
                })
        return sorted(out, key=lambda r: str(r["capability"]))

    def resolve(self, capability: str) -> dict | None:
        """按能力名找到插件，供 execute 使用。"""
        for row in self.rows(enabled_only=True):
            if capability in (row.get("capabilities") or []):
                return row
        return None

    # ---------- 状态变更 ----------

    def set_enabled(self, plugin_id: str, enabled: bool) -> dict:
        with self._lock:
            row = self._data["packages"].get(plugin_id)
            if not row:
                raise PspError("PSP-E004", f"未安装插件：{plugin_id}")
            row["enabled"] = bool(enabled)
            self._save()
            return {"id": plugin_id, "enabled": bool(enabled)}

    def uninstall(self, plugin_id: str) -> dict:
        """移除登记并保留目录（改名），确保核心任务数据与排障线索不丢。"""
        with self._lock:
            row = self._data["packages"].get(plugin_id)
            if not row:
                raise PspError("PSP-E004", f"未安装插件：{plugin_id}")
            path = Path(row["path"])
            moved = ""
            if path.is_dir() and self.plugins_dir in path.parents:
                target = self.plugins_dir / f".removed-{plugin_id}-{time.strftime('%Y%m%d-%H%M%S')}"
                try:
                    path.replace(target)
                    moved = str(target)
                except OSError:
                    moved = ""
            del self._data["packages"][plugin_id]
            self._save()
            return {"id": plugin_id, "removed": True, "kept_at": moved}

    # ---------- 健康 ----------

    def health(self, plugin_id: str, runtime_factory=None) -> dict:
        row = self.get(plugin_id)
        if not row:
            raise PspError("PSP-E004", f"未安装插件：{plugin_id}")
        plugin = self.plugin(plugin_id)
        if runtime_factory is not None:
            report = runtime_factory(plugin).health()
        else:
            from .runtime import Runtime

            report = Runtime(plugin).health()
        report["enabled"] = bool(row.get("enabled"))
        report["platform_ok"] = plugin.supports_platform()
        report["missing_engines"] = plugin.missing_engines()
        report["ok"] = bool(report.get("ok")) and report["platform_ok"]
        with self._lock:
            row["last_health"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "ok": report["ok"]}
            self._save()
        return report
