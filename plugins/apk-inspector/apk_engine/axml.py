# -*- coding: utf-8 -*-
"""二进制 AndroidManifest.xml（AXML）解析。

只读 chunk 结构，不依赖 aapt：字符串池 + 元素流足够取出包名、版本、
权限与四大组件。属性值优先取 rawValue（字符串池索引），取不到时退回
typedValue 的整数值，避免把资源引用当成字符串输出。
"""
from __future__ import annotations

import struct

from psp.errors import PspError

RES_XML_TYPE = 0x0003
RES_STRING_POOL_TYPE = 0x0001
RES_XML_START_ELEMENT = 0x0102
RES_XML_END_ELEMENT = 0x0103
UTF8_FLAG = 0x100
NO_ENTRY = 0xFFFFFFFF

TYPE_STRING = 0x03
TYPE_INT_DEC = 0x10
TYPE_INT_HEX = 0x11
TYPE_INT_BOOLEAN = 0x12

COMPONENTS = {"activity", "activity-alias", "service", "receiver", "provider"}


def _u16(data: bytes, off: int) -> int:
    if off + 2 > len(data):
        raise PspError("PSP-E010", "AXML 读取越界")
    return struct.unpack_from("<H", data, off)[0]


def _u32(data: bytes, off: int) -> int:
    if off + 4 > len(data):
        raise PspError("PSP-E010", "AXML 读取越界")
    return struct.unpack_from("<I", data, off)[0]


def _string_pool(data: bytes, start: int) -> list[str]:
    """解析 ResStringPool。UTF-8 与 UTF-16 两种编码都要处理。"""
    header_size = _u16(data, start + 2)
    count = _u32(data, start + 8)
    flags = _u32(data, start + 16)
    strings_start = _u32(data, start + 20)
    if count > 200_000:
        raise PspError("PSP-E011", f"字符串池条目过多（{count}），按资源上限拒绝")
    base = start + strings_start
    out: list[str] = []
    for i in range(count):
        off = _u32(data, start + header_size + i * 4)
        pos = base + off
        if pos >= len(data):
            out.append("")
            continue
        try:
            if flags & UTF8_FLAG:
                pos += 1 if data[pos] < 0x80 else 2          # utf16 长度
                n = data[pos]
                pos += 1 if n < 0x80 else 2                   # utf8 长度
                end = data.find(b"\x00", pos)
                raw = data[pos:end if end > 0 else len(data)]
                out.append(raw.decode("utf-8", "replace"))
            else:
                length = _u16(data, pos)
                pos += 2
                if length & 0x8000:
                    length = ((length & 0x7FFF) << 16) | _u16(data, pos)
                    pos += 2
                out.append(data[pos:pos + length * 2].decode("utf-16-le", "replace"))
        except (IndexError, struct.error):
            out.append("")
    return out


def _attr_value(data: bytes, raw_idx: int, type_: int, value: int, strings: list[str]):
    if raw_idx != NO_ENTRY and raw_idx < len(strings):
        return strings[raw_idx]
    if type_ == TYPE_STRING and value < len(strings):
        return strings[value]
    if type_ == TYPE_INT_BOOLEAN:
        return bool(value)
    if type_ in (TYPE_INT_DEC, TYPE_INT_HEX):
        return value
    return None


def parse(data: bytes) -> dict:
    if len(data) < 8 or _u16(data, 0) != RES_XML_TYPE:
        raise PspError("PSP-E010", "不是二进制 AndroidManifest.xml（AXML）")
    total = min(_u32(data, 4), len(data))
    pos = _u16(data, 2)
    strings: list[str] = []
    elements: list[dict] = []
    stack: list[dict] = []

    while pos + 8 <= total:
        chunk_type = _u16(data, pos)
        header_size = _u16(data, pos + 2)
        size = _u32(data, pos + 4)
        if size == 0 or pos + size > total:
            break

        if chunk_type == RES_STRING_POOL_TYPE and not strings:
            strings = _string_pool(data, pos)
        elif chunk_type == RES_XML_START_ELEMENT:
            name_idx = _u32(data, pos + 20)
            attr_start = _u16(data, pos + 24)
            attr_size = _u16(data, pos + 26) or 20
            attr_count = _u16(data, pos + 28)
            name = strings[name_idx] if name_idx < len(strings) else ""
            attrs: dict[str, object] = {}
            # attributeStart 是相对 ResXMLTree_attrExt 起点（chunk 起点 + 16）的偏移，
            # 不是相对 chunk 起点，也不是相对 headerSize。
            attrs_base = pos + 16 + attr_start
            for i in range(min(attr_count, 500)):
                base = attrs_base + i * attr_size
                if base + 20 > len(data):
                    break
                attr_ns = _u32(data, base)
                attr_name_idx = _u32(data, base + 4)
                raw_idx = _u32(data, base + 8)
                type_ = data[base + 15]
                value = _u32(data, base + 16)
                key = strings[attr_name_idx] if attr_name_idx < len(strings) else ""
                if not key:
                    continue
                if attr_ns != NO_ENTRY and attr_ns < len(strings) and attr_ns:
                    key = f"{key}"
                attrs[key] = _attr_value(data, raw_idx, type_, value, strings)
            node = {"name": name, "attrs": attrs, "children": []}
            if stack:
                stack[-1]["children"].append(node)
            else:
                elements.append(node)
            stack.append(node)
        elif chunk_type == RES_XML_END_ELEMENT:
            if stack:
                stack.pop()

        pos += size

    return _summarize(elements)


def _summarize(elements: list[dict]) -> dict:
    manifest = next((e for e in elements if e["name"] == "manifest"), None)
    if manifest is None:
        raise PspError("PSP-E010", "AXML 里找不到 <manifest> 元素")

    out: dict = {
        "package": str(manifest["attrs"].get("package") or ""),
        "versionName": manifest["attrs"].get("versionName"),
        "versionCode": manifest["attrs"].get("versionCode"),
        "permissions": [],
        "components": {"activity": [], "activity-alias": [], "service": [], "receiver": [], "provider": []},
        "application": {},
        "sdk": {},
        "features": [],
    }

    def walk(node: dict) -> None:
        name = node["name"]
        attrs = node["attrs"]
        if name == "uses-permission" or name == "uses-permission-sdk-23":
            value = attrs.get("name")
            if isinstance(value, str) and value not in out["permissions"]:
                out["permissions"].append(value)
        elif name in COMPONENTS:
            value = attrs.get("name")
            if isinstance(value, str) and value not in out["components"][name]:
                out["components"][name].append(value)
        elif name == "uses-sdk":
            out["sdk"] = {k: attrs.get(k) for k in ("minSdkVersion", "targetSdkVersion", "maxSdkVersion") if k in attrs}
        elif name == "uses-feature":
            value = attrs.get("name")
            if isinstance(value, str):
                out["features"].append(value)
        elif name == "application":
            out["application"] = {k: v for k, v in attrs.items() if k in
                                  {"name", "label", "icon", "debuggable", "allowBackup", "extractNativeLibs"}}
        for child in node["children"]:
            walk(child)

    walk(manifest)
    return out
