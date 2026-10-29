# -*- coding: utf-8 -*-
"""Runtime Adapter：把插件声明的 runtime 落成可执行的调用路径。

两类：
- python      进程内加载插件目录下的模块并调用 handle()，异常统一转 PSP-E999
- external-cli 子进程执行，argv 数组直传、shell=False、超时、输出限量

不实现 mcp/rest/native：宿主尚未验证这些形态，按规范应显式拒绝而不是假装支持。
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .errors import PspError
from .manifest import Plugin
from .protocol import Canceller, Request

STDERR_LIMIT = 4000
STDOUT_LIMIT = 4 * 1024 * 1024
UNSUPPORTED_RUNTIMES = {"mcp", "rest", "native"}


def _no_window_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def _posix_limits() -> dict:
    """POSIX 下限制子进程可用的 CPU 与地址空间；Windows 没有等价能力，按平台降级。"""
    if os.name == "nt":
        return {}

    def apply() -> None:  # pragma: no cover - 仅在 POSIX 生效
        try:
            import resource

            resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
            resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
            resource.setrlimit(resource.RLIMIT_FSIZE, (256 << 20, 256 << 20))
        except (ImportError, ValueError, OSError):
            pass

    return {"preexec_fn": apply}


def run_external(argv: list[str], *, timeout: float, cwd: Path | None = None,
                 env_allow: dict | None = None) -> dict:
    """执行外部命令，返回 {stdout, stderr, code, duration_ms}。

    argv 必须是列表；这里不做任何字符串拼接，避免命令注入。
    """
    if not isinstance(argv, list) or not all(isinstance(x, str) for x in argv):
        raise PspError("PSP-E009", "argv 必须是字符串数组")
    if not argv:
        raise PspError("PSP-E009", "argv 不能为空")
    if not shutil.which(argv[0]):
        raise PspError("PSP-E006", f"找不到可执行文件：{argv[0]}",
                       detail={"executable": argv[0]})

    env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "TEMP": os.environ.get("TEMP", ""),
        "TMP": os.environ.get("TMP", ""),
        "LANG": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
    }
    env.update(env_allow or {})
    env = {k: v for k, v in env.items() if v}

    started = time.time()
    try:
        completed = subprocess.run(
            argv,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            shell=False,
            **_no_window_kwargs(),
            **_posix_limits(),
        )
    except subprocess.TimeoutExpired as exc:
        raise PspError("PSP-E007", f"外部进程超时（{timeout:.1f}s）：{argv[0]}",
                       detail={"executable": argv[0]}) from exc
    except OSError as exc:
        raise PspError("PSP-E006", f"无法启动外部进程：{exc}") from exc

    stdout = completed.stdout[:STDOUT_LIMIT]
    stderr = completed.stderr[:STDERR_LIMIT]
    return {
        "stdout": stdout.decode("utf-8", "replace"),
        "stderr": stderr.decode("utf-8", "replace"),
        "code": completed.returncode,
        "duration_ms": int((time.time() - started) * 1000),
    }


def external_version(argv: list[str], *, timeout: float = 10) -> str:
    """取外部工具版本，取不到就返回空串（不编造）。"""
    for flag in ("--version", "-version", "-v"):
        try:
            result = run_external([*argv, flag], timeout=timeout)
        except PspError:
            return ""
        text = (result["stdout"] or result["stderr"]).strip().splitlines()
        if text:
            return text[0][:120]
    return ""


class Runtime:
    """插件运行时的统一入口。"""

    def __init__(self, plugin: Plugin, canceller: Canceller | None = None):
        self.plugin = plugin
        self.canceller = canceller or Canceller()
        self._module = None

    # ---------- 公共入口 ----------

    def invoke(self, name: str, request: Request):
        kind = str(self.plugin.runtime.get("type") or "")
        if kind == "python":
            return self._invoke_python(name, request)
        if kind == "external-cli":
            return self._invoke_external(name, request)
        if kind in UNSUPPORTED_RUNTIMES:
            raise PspError("PSP-E015", f"runtime={kind} 尚未在宿主实现，按未支持处理",
                           detail={"runtime": kind})
        raise PspError("PSP-E003", f"未知 runtime：{kind!r}")

    def health(self) -> dict:
        kind = str(self.plugin.runtime.get("type") or "")
        report = {"id": self.plugin.id, "runtime": kind, "ok": True, "detail": {}}
        if kind == "python":
            try:
                module = self._load_module()
                report["detail"]["module"] = getattr(module, "__name__", "")
            except PspError as exc:
                report.update(ok=False, detail=exc.as_dict())
        elif kind == "external-cli":
            command = str(self.plugin.runtime.get("command") or "")
            found = shutil.which(command) if command else None
            report["detail"] = {"command": command, "found": bool(found),
                                "version": external_version([command]) if found else ""}
            report["ok"] = bool(found)
        return report

    # ---------- python ----------

    def _load_module(self):
        if self._module is not None:
            return self._module
        entry = str(self.plugin.runtime.get("entry") or "capabilities.py")
        path = (self.plugin.root / entry).resolve()
        root = self.plugin.root.resolve()
        if root not in path.parents and path != root:
            raise PspError("PSP-E001", f"runtime.entry 越出插件目录：{entry}")
        if not path.is_file():
            raise PspError("PSP-E014", f"找不到插件入口：{entry}", detail={"entry": entry})
        spec = importlib.util.spec_from_file_location(f"psp_plugin_{self.plugin.id.replace('.', '_')}", path)
        if spec is None or spec.loader is None:
            raise PspError("PSP-E014", f"无法加载插件入口：{entry}")
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(root))
        try:
            spec.loader.exec_module(module)
        finally:
            # 插件目录只在装载期可导入，避免长期污染 sys.path
            try:
                sys.path.remove(str(root))
            except ValueError:
                pass
        if not hasattr(module, "handle"):
            raise PspError("PSP-E014", "插件入口必须提供 handle(capability, params, ctx)")
        self._module = module
        return module

    def _invoke_python(self, name: str, request: Request):
        module = self._load_module()
        ctx = {
            "plugin": self.plugin,
            "root": self.plugin.root,
            "request": request,
            "cancelled": lambda: self.canceller.is_cancelled(request.request_id),
            "deadline": request.deadline,
        }
        try:
            return module.handle(name, dict(request.params), ctx)
        except PspError:
            raise
        except TimeoutError as exc:
            raise PspError("PSP-E007", f"能力执行超时：{name}") from exc
        except Exception as exc:  # noqa: BLE001 - 插件异常必须转成协议错误
            raise PspError("PSP-E999", f"插件内部错误：{type(exc).__name__}: {exc}",
                           detail={"capability": name}) from exc

    # ---------- external-cli ----------

    def _invoke_external(self, name: str, request: Request):
        runtime = self.plugin.runtime
        command = [str(runtime.get("command") or "")]
        base_argv = [str(x) for x in (runtime.get("argv") or [])]
        argv = command + base_argv + ["--capability", name, "--json"]
        timeout = request.timeout_ms / 1000.0
        cwd = (self.plugin.root / str(runtime.get("cwd") or ".")).resolve()
        if self.plugin.root.resolve() not in cwd.parents and cwd != self.plugin.root.resolve():
            raise PspError("PSP-E001", "runtime.cwd 越出插件目录")

        payload = json.dumps({"capability": name, "params": request.params,
                              "request_id": request.request_id}, ensure_ascii=False)
        started = time.time()
        result = run_external(argv, timeout=timeout, cwd=cwd)
        if result["code"] != 0:
            raise PspError("PSP-E999", f"外部进程退出码 {result['code']}",
                           detail={"stderr": result["stderr"][-800:]})
        text = result["stdout"].strip()
        try:
            data = json.loads(text) if text else {}
        except ValueError as exc:
            raise PspError("PSP-E999", f"外部进程输出不是 JSON：{exc}",
                           detail={"stdout_head": text[:200]}) from exc
        return {
            "data": data.get("data", data),
            "evidence": {"engine_argv": argv, "stderr": result["stderr"][-800:]},
            "warnings": [],
            "_payload_len": len(payload),
            "_duration_ms": int((time.time() - started) * 1000),
        }
