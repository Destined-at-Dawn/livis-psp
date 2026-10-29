# -*- coding: utf-8 -*-
"""合成测试夹具：手工构造合法的 DEX、二进制 AndroidManifest 与 APK。

为什么自己造而不下载现成 APK：
- 许可证干净，可随仓库分发；
- 内容完全可控，每条断言都能对应到具体字符串/类；
- 可以稳定覆盖多 DEX、中文/英文字符串、资源名等分支。

构造的 DEX 只包含结构表（无字节码），够解析器读取，不能被 ART 执行——
测试目标是解析正确性，不是运行。
"""
from __future__ import annotations

import hashlib
import struct
import zipfile
import zlib
from pathlib import Path

# ---------- DEX ----------

NO_INDEX = 0xFFFFFFFF


def _uleb(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _pad4(data: bytearray) -> None:
    while len(data) % 4:
        data.append(0)


def build_dex(classes: list[dict], extra_strings: list[str] | None = None) -> bytes:
    """classes: [{name, super, methods:[[name, ret]], fields:[[name, type]]}]，名称为描述符形式。"""
    strings: list[str] = []

    def sid(text: str) -> int:
        if text not in strings:
            strings.append(text)
        return strings.index(text)

    for text in extra_strings or []:
        sid(text)

    for cls in classes:
        sid(cls["name"])
        sid(cls.get("super") or "Ljava/lang/Object;")
        for name, ret in cls.get("methods") or []:
            sid(name)
            sid(ret)
        for name, typ in cls.get("fields") or []:
            sid(name)
            sid(typ)

    # type_ids：所有描述符，按字符串索引升序（DEX 规范要求）
    type_pool = sorted({s for s in strings if s.startswith(("L", "[")) and s.endswith(";") or s in {"V", "I", "Z"}},
                       key=lambda s: sid(s))
    type_pool = [t for t in type_pool if t not in strings or True]
    tid = {t: i for i, t in enumerate(type_pool)}

    # proto_ids：每个方法一个 (return_type)
    protos: list[str] = []
    for cls in classes:
        for _, ret in cls.get("methods") or []:
            if ret not in protos:
                protos.append(ret)

    fields: list[tuple[int, int, int]] = []
    for cls in classes:
        for name, typ in cls.get("fields") or []:
            fields.append((tid[cls["name"]], tid.get(typ, 0), sid(name)))
    fields.sort()

    methods: list[tuple[int, int, int]] = []
    for cls in classes:
        for name, ret in cls.get("methods") or []:
            methods.append((tid[cls["name"]], protos.index(ret), sid(name)))
    methods.sort()

    class_defs = [(tid[cls["name"]], tid.get(cls.get("super") or "Ljava/lang/Object;", 0)) for cls in classes]

    header_size = 0x70
    off_string_ids = header_size
    off_type_ids = off_string_ids + 4 * len(strings)
    off_proto_ids = off_type_ids + 4 * len(type_pool)
    off_field_ids = off_proto_ids + 12 * len(protos)
    off_method_ids = off_field_ids + 8 * len(fields)
    off_class_defs = off_method_ids + 8 * len(methods)
    off_data = off_class_defs + 32 * len(class_defs)

    data = bytearray()
    string_offsets: list[int] = []
    for text in strings:
        string_offsets.append(off_data + len(data))
        encoded = text.encode("utf-8")
        data += _uleb(len(text))
        data += encoded
        data.append(0)
    _pad4(data)

    total = off_data + len(data)
    out = bytearray(total)
    out[0:8] = b"dex\n035\x00"
    struct.pack_into("<I", out, 0x20, total)
    struct.pack_into("<I", out, 0x24, header_size)
    struct.pack_into("<I", out, 0x28, 0x12345678)
    struct.pack_into("<I", out, 0x38, len(strings))
    struct.pack_into("<I", out, 0x3C, off_string_ids)
    struct.pack_into("<I", out, 0x40, len(type_pool))
    struct.pack_into("<I", out, 0x44, off_type_ids)
    struct.pack_into("<I", out, 0x48, len(protos))
    struct.pack_into("<I", out, 0x4C, off_proto_ids)
    struct.pack_into("<I", out, 0x50, len(fields))
    struct.pack_into("<I", out, 0x54, off_field_ids)
    struct.pack_into("<I", out, 0x58, len(methods))
    struct.pack_into("<I", out, 0x5C, off_method_ids)
    struct.pack_into("<I", out, 0x60, len(class_defs))
    struct.pack_into("<I", out, 0x64, off_class_defs)
    struct.pack_into("<I", out, 0x68, len(data))
    struct.pack_into("<I", out, 0x6C, off_data)

    for i, off in enumerate(string_offsets):
        struct.pack_into("<I", out, off_string_ids + i * 4, off)
    for i, desc in enumerate(type_pool):
        struct.pack_into("<I", out, off_type_ids + i * 4, sid(desc))
    for i, ret in enumerate(protos):
        base = off_proto_ids + i * 12
        struct.pack_into("<I", out, base, sid(ret))
        struct.pack_into("<I", out, base + 4, tid[ret])
        struct.pack_into("<I", out, base + 8, 0)
    for i, (cls_idx, type_idx, name_idx) in enumerate(fields):
        base = off_field_ids + i * 8
        struct.pack_into("<HHI", out, base, cls_idx, type_idx, name_idx)
    for i, (cls_idx, proto_idx, name_idx) in enumerate(methods):
        base = off_method_ids + i * 8
        struct.pack_into("<HHI", out, base, cls_idx, proto_idx, name_idx)
    for i, (cls_idx, super_idx) in enumerate(class_defs):
        base = off_class_defs + i * 32
        struct.pack_into("<I", out, base, cls_idx)
        struct.pack_into("<I", out, base + 4, 1)
        struct.pack_into("<I", out, base + 8, super_idx)
        for slot in (12, 16, 20, 24, 28):
            struct.pack_into("<I", out, base + slot, NO_INDEX if slot == 16 else 0)

    out[off_data:off_data + len(data)] = data

    # 先算 signature（覆盖 32 字节之后），再算 checksum（覆盖 12 字节之后）
    signature = hashlib.sha1(bytes(out[32:])).digest()
    out[12:32] = signature
    checksum = zlib.adler32(bytes(out[12:])) & 0xFFFFFFFF
    struct.pack_into("<I", out, 8, checksum)
    return bytes(out)


# ---------- AXML ----------

RES_XML_TYPE = 0x0003
RES_STRING_POOL_TYPE = 0x0001
RES_XML_START_ELEMENT = 0x0102
RES_XML_END_ELEMENT = 0x0103
NO_ENTRY = 0xFFFFFFFF


def _chunk(kind: int, header_size: int, body: bytes) -> bytes:
    return struct.pack("<HHI", kind, header_size, 8 + len(body)) + body


def _string_pool(items: list[str]) -> bytes:
    count = len(items)
    header_size = 0x1C
    offsets_start = header_size
    strings_start = header_size + 4 * count
    blobs = bytearray()
    offsets = []
    for text in items:
        # ResStringPool 的偏移量是相对 stringsStart 的，不是相对 chunk 起点
        offsets.append(len(blobs))
        encoded = text.encode("utf-16-le")
        blobs += struct.pack("<H", len(text)) + encoded + b"\x00\x00"
        while len(blobs) % 4:
            blobs += b"\x00"
    body = struct.pack("<IIIII", count, 0, 0, strings_start, 0)
    for off in offsets:
        body += struct.pack("<I", off)
    body += bytes(blobs)
    return _chunk(RES_STRING_POOL_TYPE, header_size, body)


class _Pool:
    def __init__(self) -> None:
        self.items: list[str] = []

    def idx(self, text: str) -> int:
        if text not in self.items:
            self.items.append(text)
        return self.items.index(text)


def _start_element(pool: _Pool, name: str, attrs: list[tuple[str, object, int]]) -> bytes:
    """attrs: [(name, value, dataType)]，dataType 0x03=字符串 0x10=十进制整数。"""
    header_size = 0x24
    body = bytearray()
    body += struct.pack("<II", 0, NO_ENTRY)              # lineNumber, comment
    body += struct.pack("<I", NO_ENTRY)                   # ns
    body += struct.pack("<I", pool.idx(name))             # name
    body += struct.pack("<HHHHHH", 20, 20, len(attrs), 0, 0, 0)
    for attr_name, value, dtype in attrs:
        if dtype == 0x03:
            raw = pool.idx(str(value))
            data = raw
        else:
            raw = NO_ENTRY
            data = int(value)
        body += struct.pack("<III", NO_ENTRY, pool.idx(attr_name), raw)
        body += struct.pack("<HBBI", 8, 0, dtype, data)
    return _chunk(RES_XML_START_ELEMENT, header_size, bytes(body))


def _end_element(pool: _Pool, name: str) -> bytes:
    body = struct.pack("<III", 0, NO_ENTRY, NO_ENTRY) + struct.pack("<I", pool.idx(name))
    return _chunk(RES_XML_END_ELEMENT, 0x10, body)


def build_axml(package: str, *, version_name: str = "1.0.0", version_code: int = 1,
               permissions: list[str] | None = None, activities: list[str] | None = None,
               services: list[str] | None = None, min_sdk: int = 24, target_sdk: int = 34) -> bytes:
    pool = _Pool()
    parts: list[bytes] = []
    parts.append(_start_element(pool, "manifest", [
        ("package", package, 0x03),
        ("versionName", version_name, 0x03),
        ("versionCode", version_code, 0x10),
    ]))
    parts.append(_start_element(pool, "uses-sdk", [
        ("minSdkVersion", min_sdk, 0x10),
        ("targetSdkVersion", target_sdk, 0x10),
    ]))
    parts.append(_end_element(pool, "uses-sdk"))
    for perm in permissions or []:
        parts.append(_start_element(pool, "uses-permission", [("name", perm, 0x03)]))
        parts.append(_end_element(pool, "uses-permission"))
    parts.append(_start_element(pool, "application", [
        ("label", "测试应用", 0x03),
        ("name", f"{package}.App", 0x03),
    ]))
    for activity in activities or []:
        parts.append(_start_element(pool, "activity", [("name", activity, 0x03)]))
        parts.append(_end_element(pool, "activity"))
    for service in services or []:
        parts.append(_start_element(pool, "service", [("name", service, 0x03)]))
        parts.append(_end_element(pool, "service"))
    parts.append(_end_element(pool, "application"))
    parts.append(_end_element(pool, "manifest"))

    body = _string_pool(pool.items) + b"".join(parts)
    return _chunk(RES_XML_TYPE, 8, body)


# ---------- APK ----------


def build_apk(path: Path, *, package: str = "com.example.demo", dexes: dict[str, bytes] | None = None,
              extra: dict[str, bytes] | None = None, manifest: bytes | None = None, **axml_kw) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest = manifest if manifest is not None else build_axml(package, **axml_kw)
    dexes = dexes or {"classes.dex": build_dex([{"name": "Lcom/example/demo/MainActivity;",
                                                 "super": "Ljava/lang/Object;",
                                                 "methods": [["onCreate", "V"]]}],
                                               extra_strings=["hello world", "登录失败"])}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("AndroidManifest.xml", manifest)
        for name, data in dexes.items():
            archive.writestr(name, data)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return path


def sample_classes() -> list[dict]:
    return [
        {
            "name": "Lcom/example/demo/LoginActivity;",
            "super": "Landroid/app/Activity;",
            "methods": [["onCreate", "V"], ["doLogin", "Z"], ["parseToken", "Ljava/lang/String;"]],
            "fields": [["retryCount", "I"], ["sessionKey", "Ljava/lang/String;"]],
        },
        {
            "name": "Lcom/example/demo/net/ApiClient;",
            "super": "Ljava/lang/Object;",
            "methods": [["post", "V"], ["buildUrl", "Ljava/lang/String;"]],
            "fields": [["baseUrl", "Ljava/lang/String;"]],
        },
    ]


def sample_apk(path: Path, *, multi_dex: bool = False) -> Path:
    """标准测试样本：两个类、中英文字符串、若干权限与组件。"""
    dex1 = build_dex(
        sample_classes(),
        extra_strings=[
            "登录失败，请检查网络", "网络连接超时", "username", "password",
            "api/v2/login", "Authorization", "Bearer ", "R.string.app_name",
            "Caused by: java.lang.NullPointerException",
        ],
    )
    dexes = {"classes.dex": dex1}
    if multi_dex:
        dexes["classes2.dex"] = build_dex(
            [{"name": "Lcom/example/demo/feature/PayFragment;", "super": "Landroid/app/Fragment;",
              "methods": [["onPay", "V"]], "fields": [["orderId", "Ljava/lang/String;"]]}],
            extra_strings=["支付失败", "payment_gateway"],
        )
    return build_apk(
        path,
        package="com.example.demo",
        dexes=dexes,
        permissions=["android.permission.INTERNET", "android.permission.READ_PHONE_STATE"],
        activities=["com.example.demo.LoginActivity", "com.example.demo.MainActivity"],
        services=["com.example.demo.SyncService"],
        version_name="2.3.1",
        version_code=20301,
        extra={"res/layout/activity_login.xml": b"<LinearLayout/>"},
    )
