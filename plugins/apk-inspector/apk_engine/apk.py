# -*- coding: utf-8 -*-
"""APK 容器读取与安全校验。

不安装、不执行、不联网。打开 zip 之前先检查：
路径穿越、绝对路径、展开总量、单文件大小、条目数。
超限直接拒绝，不做"尽力而为"。
"""
from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path

from psp.errors import PspError

MAX_ENTRIES = 60_000
MAX_TOTAL_UNCOMPRESSED = 512 * 1024 * 1024
MAX_SINGLE_UNCOMPRESSED = 128 * 1024 * 1024
MAX_DEX_BYTES = 64 * 1024 * 1024


@dataclass
class Entry:
    name: str
    size: int
    compressed: int


class Apk:
    """只读 APK。所有访问都过 _safe_name()，拒绝目录穿越。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        if not self.path.is_file():
            raise PspError("PSP-E010", f"文件不存在：{self.path.name}")
        if self.path.stat().st_size == 0:
            raise PspError("PSP-E010", "文件为空")
        if not zipfile.is_zipfile(self.path):
            raise PspError("PSP-E010", "不是有效的 ZIP/APK（文件头不符）")
        self._zip = zipfile.ZipFile(self.path)
        self.entries: list[Entry] = []
        self._validate()

    # ---------- 校验 ----------

    def _validate(self) -> None:
        infos = self._zip.infolist()
        if len(infos) > MAX_ENTRIES:
            raise PspError("PSP-E011", f"APK 条目过多（{len(infos)} > {MAX_ENTRIES}）")
        total = 0
        for info in infos:
            self._safe_name(info.filename)
            if info.file_size > MAX_SINGLE_UNCOMPRESSED:
                raise PspError("PSP-E011", f"单文件展开超过 128MB：{info.filename}")
            total += info.file_size
            self.entries.append(Entry(info.filename, info.file_size, info.compress_size))
        if total > MAX_TOTAL_UNCOMPRESSED:
            raise PspError("PSP-E011", f"展开总量超过 512MB（{total} 字节），疑似压缩炸弹")
        names = {e.name for e in self.entries}
        if "AndroidManifest.xml" not in names:
            raise PspError("PSP-E010", "APK 缺少 AndroidManifest.xml")
        if not any(n.startswith("classes") and n.endswith(".dex") for n in names):
            raise PspError("PSP-E010", "APK 里没有 classes*.dex")

    @staticmethod
    def _safe_name(name: str) -> str:
        if not name or name.startswith("/") or "\\" in name:
            raise PspError("PSP-E010", f"APK 含非法路径条目：{name!r}")
        parts = name.split("/")
        if any(part == ".." for part in parts):
            raise PspError("PSP-E010", f"APK 含路径穿越条目：{name!r}")
        if len(name) > 512:
            raise PspError("PSP-E010", "APK 条目名过长")
        return name

    # ---------- 读取 ----------

    def read(self, name: str, limit: int = MAX_SINGLE_UNCOMPRESSED) -> bytes:
        self._safe_name(name)
        try:
            info = self._zip.getinfo(name)
        except KeyError:
            raise PspError("PSP-E010", f"APK 内没有 {name}") from None
        if info.file_size > limit:
            raise PspError("PSP-E011", f"{name} 超过读取上限")
        with self._zip.open(info) as handle:
            return handle.read(limit + 1)[:limit]

    def has(self, name: str) -> bool:
        try:
            self._zip.getinfo(name)
            return True
        except KeyError:
            return False

    def dex_names(self) -> list[str]:
        names = [e.name for e in self.entries if e.name.startswith("classes") and e.name.endswith(".dex")]
        return sorted(names, key=lambda n: (len(n), n))

    def manifest_bytes(self) -> bytes:
        return self.read("AndroidManifest.xml")

    def summary(self) -> dict:
        return {
            "file": self.path.name,
            "bytes": self.path.stat().st_size,
            "entries": len(self.entries),
            "dex": self.dex_names(),
            "uncompressed_total": sum(e.size for e in self.entries),
        }

    def close(self) -> None:
        self._zip.close()

    def __enter__(self) -> "Apk":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
