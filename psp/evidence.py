# -*- coding: utf-8 -*-
"""证据记录与脱敏。

每次执行留一份可复核的记录：来源、引擎与版本、脱敏后的参数、输入工件哈希、
输出摘要。目的是让别人能复现结论，同时不把路径、密钥、用户名带出去。
"""
from __future__ import annotations

import hashlib
import os
import platform
import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

SECRET_KEYS = re.compile(
    r"(?i)^(password|passwd|pwd|secret|token|api[-_]?key|access[-_]?key|private[-_]?key|"
    r"cookie|authorization|credential|session|refresh[-_]?token)$"
)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
WIN_HOME_RE = re.compile(r"(?i)([A-Z]:\\Users\\)([^\\/\s\"']+)")
POSIX_HOME_RE = re.compile(r"(/home/|/Users/)([^/\s\"']+)")
LONG_HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def scrub(value, home: str | None = None):
    """递归脱敏：密钥类键名整值替换，路径与邮箱做遮蔽，长十六进制串留前 8 位。"""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if SECRET_KEYS.match(str(key)):
                out[key] = "***"
            else:
                out[key] = scrub(item, home)
        return out
    if isinstance(value, (list, tuple)):
        return [scrub(item, home) for item in value]
    if isinstance(value, str):
        return scrub_text(value, home)
    return value


def scrub_text(text: str, home: str | None = None) -> str:
    home = home or os.path.expanduser("~")
    text = WIN_HOME_RE.sub(lambda m: f"{m.group(1)}<user>", text)
    text = POSIX_HOME_RE.sub(lambda m: f"{m.group(1)}<user>", text)
    if home and home not in {"~", ""}:
        text = text.replace(home, "~")
        text = text.replace(home.replace("\\", "/"), "~")
    text = EMAIL_RE.sub("<email>", text)
    text = LONG_HEX_RE.sub(lambda m: m.group(0)[:8] + "…", text)
    temp_root = os.environ.get("TMPDIR") or tempfile.gettempdir()
    if temp_root and temp_root not in {"/", ""}:
        text = text.replace(temp_root, "<tmp>")
        text = text.replace(temp_root.replace("\\", "/"), "<tmp>")
    return text


def environment() -> dict:
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "machine": platform.machine(),
    }


@dataclass
class Recorder:
    """一次请求的证据收集器。"""

    capability: str
    params: dict
    engine: str = ""
    engine_version: str = ""
    artifacts: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    _events: list[dict] = field(default_factory=list)

    def add_artifact(self, path: Path, *, role: str = "input") -> dict:
        path = Path(path)
        row = {"role": role, "name": path.name, "sha256": "", "bytes": 0}
        if path.is_file():
            row["sha256"] = sha256_file(path)
            row["bytes"] = path.stat().st_size
        self.artifacts.append(row)
        return row

    def event(self, name: str, **fields) -> None:
        self._events.append({"at": round(time.time() - self.started_at, 3), "event": name,
                             **scrub(fields)})

    def note(self, text: str) -> None:
        self.notes.append(scrub_text(text))

    def as_dict(self, *, output_summary: str = "") -> dict:
        return {
            "capability": self.capability,
            "engine": self.engine,
            "engine_version": self.engine_version,
            "params": scrub(self.params),
            "artifacts": self.artifacts,
            "output_summary": scrub_text(output_summary),
            "notes": self.notes,
            "events": self._events,
            "env": environment(),
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }


def repro_command(argv: list[str]) -> str:
    """把 argv 还原成可直接粘贴的命令行（只做最小转义，不经 shell 执行）。"""
    def quote(token: str) -> str:
        return f'"{token}"' if (" " in token or "\t" in token) else token

    return " ".join(quote(token) for token in argv)
