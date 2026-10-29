# -*- coding: utf-8 -*-
"""DEX 解析（纯标准库）。

只读结构表，不执行任何字节码：
  header → string_ids → type_ids → proto_ids → method_ids / field_ids → class_defs

这已经足够回答"APK 里有没有某个字符串 / 类 / 方法"，而且不需要 JVM、
不需要 jadx、不需要联网。所有偏移都做边界检查，畸形文件抛 PspError 而不是崩溃。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

from psp.errors import PspError

DEX_MAGIC = b"dex\n"
HEADER_SIZE = 0x70


def uleb128(data: bytes, offset: int) -> tuple[int, int]:
    result = 0
    shift = 0
    pos = offset
    while True:
        if pos >= len(data):
            raise PspError("PSP-E010", "DEX 中 uleb128 越界")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 35:
            raise PspError("PSP-E010", "DEX 中 uleb128 过长")


def decode_mutf8(raw: bytes) -> str:
    """MUTF-8：NUL 用 C0 80 表示，代理对单独编码。做最小必要转换。"""
    if b"\xc0\x80" in raw:
        raw = raw.replace(b"\xc0\x80", b"\x00")
    try:
        return raw.decode("utf-8", "surrogatepass")
    except UnicodeDecodeError:
        return raw.decode("utf-8", "replace")


def descriptor_to_class(descriptor: str) -> str:
    """Lcom/example/Foo; → com.example.Foo；[Lcom/x/Y; → com.x.Y[]。"""
    text = descriptor
    dims = ""
    while text.startswith("["):
        dims += "[]"
        text = text[1:]
    if text.startswith("L") and text.endswith(";"):
        text = text[1:-1].replace("/", ".")
    return text + dims


@dataclass
class MethodRef:
    index: int
    class_name: str
    name: str
    proto: str
    descriptor: str


@dataclass
class FieldRef:
    index: int
    class_name: str
    name: str
    type_name: str


@dataclass
class ClassDef:
    index: int
    name: str
    descriptor: str
    super_name: str
    source_file: str
    access_flags: int


@dataclass
class DexFile:
    name: str
    version: str
    checksum: str
    strings: list[str] = field(default_factory=list)
    types: list[str] = field(default_factory=list)
    methods: list[MethodRef] = field(default_factory=list)
    fields: list[FieldRef] = field(default_factory=list)
    classes: list[ClassDef] = field(default_factory=list)

    def methods_of(self, class_name: str) -> list[MethodRef]:
        return [m for m in self.methods if m.class_name == class_name]

    def methods_by_name(self, name: str) -> list[MethodRef]:
        return [m for m in self.methods if m.name == name]

    def class_names(self) -> list[str]:
        return [c.name for c in self.classes]


class DexParser:
    def __init__(self, data: bytes, name: str = "classes.dex"):
        self.data = data
        self.name = name
        self._check_magic()

    def _check_magic(self) -> None:
        if len(self.data) < HEADER_SIZE:
            raise PspError("PSP-E010", f"{self.name} 短于 DEX 头部长度")
        if not self.data.startswith(DEX_MAGIC):
            raise PspError("PSP-E010", f"{self.name} 不是 DEX（magic 不符）")
        endian = self._u4(0x28)
        if endian != 0x12345678:
            raise PspError("PSP-E010", f"{self.name} 端序标记异常：{endian:#x}")

    def _u4(self, offset: int) -> int:
        if offset + 4 > len(self.data):
            raise PspError("PSP-E010", f"{self.name} 读取越界（u4 @ {offset:#x}）")
        return struct.unpack_from("<I", self.data, offset)[0]

    def _u2(self, offset: int) -> int:
        if offset + 2 > len(self.data):
            raise PspError("PSP-E010", f"{self.name} 读取越界（u2 @ {offset:#x}）")
        return struct.unpack_from("<H", self.data, offset)[0]

    def parse(self) -> DexFile:
        version = self.data[4:7].decode("ascii", "replace")
        checksum = self.data[8:12].hex()
        dex = DexFile(name=self.name, version=version, checksum=checksum)

        dex.strings = self._strings()
        dex.types = self._types(dex.strings)
        dex.fields = self._fields(dex.types, dex.strings)
        dex.methods = self._methods(dex.types, dex.strings)
        dex.classes = self._classes(dex.types, dex.strings)
        return dex

    # ---------- 各表 ----------

    def _strings(self) -> list[str]:
        size, off = self._u4(0x38), self._u4(0x3C)
        if size and off + size * 4 > len(self.data):
            raise PspError("PSP-E010", f"{self.name} string_ids 越界")
        out = []
        for i in range(size):
            str_off = self._u4(off + i * 4)
            if str_off >= len(self.data):
                out.append("")
                continue
            _, pos = uleb128(self.data, str_off)
            end = self.data.find(b"\x00", pos)
            if end < 0:
                end = len(self.data)
            out.append(decode_mutf8(self.data[pos:end]))
        return out

    def _types(self, strings: list[str]) -> list[str]:
        size, off = self._u4(0x40), self._u4(0x44)
        if size and off + size * 4 > len(self.data):
            raise PspError("PSP-E010", f"{self.name} type_ids 越界")
        out = []
        for i in range(size):
            idx = self._u4(off + i * 4)
            out.append(strings[idx] if idx < len(strings) else "")
        return out

    def _fields(self, types: list[str], strings: list[str]) -> list[FieldRef]:
        size, off = self._u4(0x50), self._u4(0x54)
        if size and off + size * 8 > len(self.data):
            raise PspError("PSP-E010", f"{self.name} field_ids 越界")
        out = []
        for i in range(size):
            base = off + i * 8
            class_idx = self._u2(base)
            type_idx = self._u2(base + 2)
            name_idx = self._u4(base + 4)
            out.append(FieldRef(
                index=i,
                class_name=descriptor_to_class(types[class_idx]) if class_idx < len(types) else "",
                name=strings[name_idx] if name_idx < len(strings) else "",
                type_name=types[type_idx] if type_idx < len(types) else "",
            ))
        return out

    def _methods(self, types: list[str], strings: list[str]) -> list[MethodRef]:
        size, off = self._u4(0x58), self._u4(0x5C)
        if size and off + size * 8 > len(self.data):
            raise PspError("PSP-E010", f"{self.name} method_ids 越界")
        proto_size, proto_off = self._u4(0x48), self._u4(0x4C)
        out = []
        for i in range(size):
            base = off + i * 8
            class_idx = self._u2(base)
            proto_idx = self._u2(base + 2)
            name_idx = self._u4(base + 4)
            proto = self._proto(types, proto_idx, proto_size, proto_off)
            out.append(MethodRef(
                index=i,
                class_name=descriptor_to_class(types[class_idx]) if class_idx < len(types) else "",
                name=strings[name_idx] if name_idx < len(strings) else "",
                proto=proto[0],
                descriptor=proto[1],
            ))
        return out

    def _proto(self, types: list[str], proto_idx: int, size: int, off: int) -> tuple[str, str]:
        if proto_idx >= size:
            return "", ""
        base = off + proto_idx * 12
        shorty_idx = self._u4(base)
        return_idx = self._u4(base + 4)
        ret = types[return_idx] if return_idx < len(types) else "?"
        return (
            f"({shorty_idx}){ret}",
            f"() -> {descriptor_to_class(ret)}",
        )

    def _classes(self, types: list[str], strings: list[str]) -> list[ClassDef]:
        size, off = self._u4(0x60), self._u4(0x64)
        if size and off + size * 32 > len(self.data):
            raise PspError("PSP-E010", f"{self.name} class_defs 越界")
        out = []
        for i in range(size):
            base = off + i * 32
            class_idx = self._u4(base)
            access_flags = self._u4(base + 4)
            super_idx = self._u4(base + 8)
            source_idx = self._u4(base + 20)
            descriptor = types[class_idx] if class_idx < len(types) else ""
            out.append(ClassDef(
                index=i,
                name=descriptor_to_class(descriptor),
                descriptor=descriptor,
                super_name=descriptor_to_class(types[super_idx]) if super_idx < len(types) and super_idx != 0xFFFFFFFF else "",
                source_file=strings[source_idx] if source_idx < len(strings) and source_idx != 0xFFFFFFFF else "",
                access_flags=access_flags,
            ))
        return out


def parse(data: bytes, name: str = "classes.dex") -> DexFile:
    return DexParser(data, name).parse()
