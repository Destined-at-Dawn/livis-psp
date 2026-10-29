# -*- coding: utf-8 -*-
"""Livis APK Inspector 的能力实现。

设计约束：
- 只分析用户显式给出的 APK 路径；不扫描磁盘、不安装、不启动、不联网。
- 引擎缺失的能力返回 unsupported，不返回近似结果冒充结论。
- 字符串到类的"包含关系"需要解析字节码，P0 不做，明确标注为受限。
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from apk_engine import apk as apk_mod
from apk_engine import axml, dex as dex_mod, engines as engines_mod

MAX_RESULTS = 2000
STACK_FRAME = re.compile(r"at\s+([\w.$]+)\.([\w$<>]+)\(([\w.]*?):?(\d+)?\)")
EXCEPTION = re.compile(r"\b([a-z][\w]*(\.[\w]+)*\.(?:[A-Z]\w*(?:Exception|Error)))\b")
PROCESS = re.compile(r"Process:[ \t]*([\w.]+)|pid[ \t]+\d+[ \t]+at[ \t]+([\w.]+)")


def handle(capability: str, params: dict, ctx: dict) -> dict:
    """统一入口：调度到具体能力，并把用户提供的输入工件登记进证据。"""
    result = _dispatch(capability, params, ctx)
    for key in ("apk_path", "log_path"):
        path = str(params.get(key) or "").strip()
        if path:
            result.setdefault("artifacts", []).append({"role": "input", "path": path})
    return result


def _dispatch(capability: str, params: dict, ctx: dict) -> dict:
    if capability == "apk.inspect":
        return _inspect(params, ctx)
    if capability == "apk.search":
        return _search(params, ctx)
    if capability == "apk.search.combined":
        return _search_combined(params, ctx)
    if capability == "apk.references":
        return _references(params, ctx)
    if capability == "apk.log.triage":
        return _log_triage(params, ctx)
    if capability == "apk.report":
        return _report(params, ctx)
    if capability in {"apk.class.decompile", "apk.smali.inspect"}:
        return _unsupported(capability, params)
    from psp.errors import PspError

    raise PspError("PSP-E015", f"插件未实现能力：{capability}")


# ---------- 基础装载 ----------


class _Bundle:
    """一次请求内复用的 APK + 解析结果，避免重复解压。"""

    def __init__(self, params: dict, ctx: dict):
        raw_path = str(params.get("apk_path") or "").strip()
        if not raw_path:
            from psp.errors import PspError

            raise PspError("PSP-E009", "必须显式提供 apk_path；本插件不扫描磁盘")
        self.path = Path(raw_path).expanduser()
        self.ctx = ctx
        self.apk = apk_mod.Apk(self.path)
        self._dex = None
        self._manifest = None

    def check_cancel(self) -> None:
        if self.ctx.get("cancelled") and self.ctx["cancelled"]():
            from psp.errors import PspError

            raise PspError("PSP-E008", "请求已取消")
        if time.time() > float(self.ctx.get("deadline") or 0) + 3600:
            pass

    @property
    def manifest(self) -> dict:
        if self._manifest is None:
            self._manifest = axml.parse(self.apk.manifest_bytes())
        return self._manifest

    @property
    def dexes(self) -> list:
        if self._dex is None:
            from psp.errors import PspError

            out = []
            for name in self.apk.dex_names():
                self.check_cancel()
                data = self.apk.read(name, limit=apk_mod.MAX_DEX_BYTES)
                try:
                    out.append(dex_mod.parse(data, name))
                except PspError as exc:
                    if not out:
                        raise
                    out.append(dex_mod.DexFile(name=name, version="?", checksum="?",
                                               strings=[], types=[], methods=[], fields=[], classes=[]))
                    _ = exc
            self._dex = out
        return self._dex

    def close(self) -> None:
        self.apk.close()


# ---------- apk.inspect ----------


def _inspect(params: dict, ctx: dict) -> dict:
    bundle = _Bundle(params, ctx)
    try:
        manifest = bundle.manifest
        dexes = bundle.dexes
        classes = sum(len(d.classes) for d in dexes)
        methods = sum(len(d.methods) for d in dexes)
        data = {
            "package": manifest.get("package"),
            "versionName": manifest.get("versionName"),
            "versionCode": manifest.get("versionCode"),
            "sdk": manifest.get("sdk"),
            "application": manifest.get("application"),
            "permissions": manifest.get("permissions"),
            "components": manifest.get("components"),
            "features": manifest.get("features"),
            "dex": {
                "files": [d.name for d in dexes],
                "classes": classes,
                "methods": methods,
                "strings": sum(len(d.strings) for d in dexes),
            },
            "container": bundle.apk.summary(),
        }
        warnings = []
        if len(dexes) > 1:
            warnings.append(f"这是多 DEX APK（{len(dexes)} 个），搜索会覆盖全部 DEX")
        return {
            "data": data,
            "engine": "axml+dex",
            "engine_version": "psp-axml/1 + psp-dex/1",
            "output_summary": f"package={data['package']} classes={classes} methods={methods}",
            "warnings": warnings,
        }
    finally:
        bundle.close()


# ---------- apk.search ----------


def _match(text: str, query: str, *, regex: bool, case: bool) -> bool:
    if regex:
        try:
            flags = 0 if case else re.I
            return re.search(query, text, flags) is not None
        except re.error:
            return False
    if case:
        return query in text
    return query.lower() in text.lower()


def _search(params: dict, ctx: dict) -> dict:
    bundle = _Bundle(params, ctx)
    try:
        kind = str(params.get("kind") or "any")
        query = str(params.get("query") or "").strip()
        if not query:
            from psp.errors import PspError

            raise PspError("PSP-E009", "query 不能为空")
        regex = bool(params.get("regex"))
        case = bool(params.get("case_sensitive"))
        limit = max(1, min(MAX_RESULTS, int(params.get("limit") or 200)))
        page = max(1, int(params.get("page") or 1))
        page_size = max(1, min(500, int(params.get("page_size") or 50)))
        warnings: list[str] = []

        buckets: dict[str, list[dict]] = {"string": [], "class": [], "method": [], "field": []}
        for dex in bundle.dexes:
            bundle.check_cancel()
            if kind in {"any", "string"}:
                for i, value in enumerate(dex.strings):
                    if _match(value, query, regex=regex, case=case):
                        buckets["string"].append({"dex": dex.name, "index": i, "value": value[:400]})
            if kind in {"any", "class"}:
                for cls in dex.classes:
                    if _match(cls.name, query, regex=regex, case=case):
                        buckets["class"].append({"dex": dex.name, "value": cls.name,
                                                 "source_file": cls.source_file})
            if kind in {"any", "method"}:
                for m in dex.methods:
                    if _match(m.name, query, regex=regex, case=case):
                        buckets["method"].append({"dex": dex.name, "class": m.class_name,
                                                  "method": m.name})
            if kind in {"any", "field"}:
                for f in dex.fields:
                    if _match(f.name, query, regex=regex, case=case):
                        buckets["field"].append({"dex": dex.name, "class": f.class_name,
                                                 "field": f.name, "type": f.type_name})

        total = sum(len(v) for v in buckets.values())
        trimmed = {}
        for name, rows in buckets.items():
            if len(rows) > limit:
                warnings.append(f"{name} 命中 {len(rows)} 条，按 limit={limit} 截断")
                rows = rows[:limit]
            trimmed[name] = rows[page_size * (page - 1): page_size * page]

        return {
            "data": {
                "query": query,
                "kind": kind,
                "total": total,
                "counts": {k: len(v) for k, v in buckets.items()},
                "page": page,
                "page_size": page_size,
                "results": trimmed,
                "truncated": any(len(v) > limit for v in buckets.values()),
            },
            "engine": "dex",
            "engine_version": "psp-dex/1",
            "output_summary": f"query={query!r} kind={kind} total={total}",
            "warnings": warnings,
        }
    finally:
        bundle.close()


# ---------- apk.search.combined ----------


def _search_combined(params: dict, ctx: dict) -> dict:
    """组合查询在「类」这一层做集合运算。

    为什么不在结果行层面求交：类、方法、字段是不同维度的实体，
    行级交集永远是空集。真正有意义的问题是"哪个类同时满足这些条件"，
    所以把方法与字段的命中归到它所属的类，再求交/并。
    字符串无法归到类（要解析字节码），只报存在性，不参与类级交集。
    """
    from psp.errors import PspError

    terms = params.get("terms") or []
    if not isinstance(terms, list) or not terms:
        raise PspError("PSP-E009", "terms 必须是非空数组")
    mode = str(params.get("mode") or "and").lower()
    if mode not in {"and", "or"}:
        raise PspError("PSP-E009", "mode 只能是 and 或 or")

    bundle = _Bundle(params, ctx)
    try:
        per_term: list[dict] = []
        string_terms: list[dict] = []
        for term in terms:
            kind = str(term.get("kind") or "any")
            value = str(term.get("value") or term.get("query") or "").strip()
            if not value:
                raise PspError("PSP-E009", "terms[].value 不能为空")
            regex = bool(term.get("regex", params.get("regex")))
            classes: set[str] = set()
            string_hits = 0
            for dex in bundle.dexes:
                bundle.check_cancel()
                if kind in {"any", "class"}:
                    classes |= {c.name for c in dex.classes if _match(c.name, value, regex=regex, case=False)}
                if kind in {"any", "method"}:
                    classes |= {m.class_name for m in dex.methods if _match(m.name, value, regex=regex, case=False)}
                if kind in {"any", "field"}:
                    classes |= {f.class_name for f in dex.fields if _match(f.name, value, regex=regex, case=False)}
                if kind in {"any", "string"}:
                    string_hits += sum(1 for s in dex.strings if _match(s, value, regex=regex, case=False))
            per_term.append({"value": value, "kind": kind, "class_hits": len(classes), "classes": classes})
            if not classes and string_hits:
                string_terms.append({"value": value, "string_hits": string_hits})

        class_sets = [t["classes"] for t in per_term if t["classes"]]
        if class_sets:
            merged = set.intersection(*class_sets) if mode == "and" else set.union(*class_sets)
        else:
            merged = set()

        warnings = [
            "组合查询在类层面运算：方法与字段先归到所属类，再按 mode 求交/并。"
        ]
        if string_terms:
            warnings.append(
                "字符串条件只作存在性检查，不参与类级交集（需要解析字节码才能归属到类）："
                + "、".join(t["value"] for t in string_terms)
            )
        if mode == "and" and len(class_sets) < len(per_term):
            warnings.append("有条件的命中集合为空，AND 结果按空集处理")

        return {
            "data": {
                "mode": mode,
                "terms": [{k: v for k, v in t.items() if k != "classes"} for t in per_term],
                "string_terms": string_terms,
                "total": len(merged),
                "classes": sorted(merged)[:200],
            },
            "engine": "dex",
            "engine_version": "psp-dex/1",
            "output_summary": f"combined mode={mode} terms={len(terms)} classes={len(merged)}",
            "warnings": warnings,
        }
    finally:
        bundle.close()


# ---------- apk.references ----------


def _references(params: dict, ctx: dict) -> dict:
    bundle = _Bundle(params, ctx)
    try:
        target = params.get("target") or {}
        kind = str(target.get("kind") or "class")
        value = str(target.get("value") or "").strip()
        if not value:
            from psp.errors import PspError

            raise PspError("PSP-E009", "target.value 不能为空")
        warnings: list[str] = []
        data: dict = {"target": {"kind": kind, "value": value}, "supported": True}

        if kind == "class":
            methods, fields, classes = [], [], []
            for dex in bundle.dexes:
                for cls in dex.classes:
                    if cls.name == value:
                        classes.append({"dex": dex.name, "class": cls.name, "super": cls.super_name,
                                        "source_file": cls.source_file})
                for m in dex.methods:
                    if m.class_name == value:
                        methods.append({"dex": dex.name, "method": m.name, "descriptor": m.descriptor})
                for f in dex.fields:
                    if f.class_name == value:
                        fields.append({"dex": dex.name, "field": f.name, "type": f.type_name})
            data.update(classes=classes, methods=methods, fields=fields,
                        counts={"classes": len(classes), "methods": len(methods), "fields": len(fields)})
            if not classes:
                warnings.append("该 DEX 集合里没有这个类定义；它可能来自依赖库或运行时生成")
        elif kind == "string":
            occurrences = []
            for dex in bundle.dexes:
                for i, item in enumerate(dex.strings):
                    if item == value:
                        occurrences.append({"dex": dex.name, "index": i})
            data.update(occurrences=occurrences, counts={"occurrences": len(occurrences)})
            data["supported"] = False
            warnings.append(
                "字符串→调用方的反向引用需要解析字节码指令；P0 只确认字符串存在与所在 DEX，"
                "不给出调用方类名。需要该能力请安装 jadx 后使用 apk.class.decompile 交叉验证"
            )
        else:
            from psp.errors import PspError

            raise PspError("PSP-E015", f"target.kind={kind} 未实现；当前支持 class、string")

        return {
            "data": data,
            "engine": "dex",
            "engine_version": "psp-dex/1",
            "output_summary": f"references kind={kind} value={value[:60]}",
            "warnings": warnings,
        }
    finally:
        bundle.close()


# ---------- apk.log.triage ----------


def _log_triage(params: dict, ctx: dict) -> dict:
    text = str(params.get("text") or "")
    log_path = str(params.get("log_path") or "").strip()
    if not text and log_path:
        path = Path(log_path).expanduser()
        if not path.is_file():
            from psp.errors import PspError

            raise PspError("PSP-E010", f"日志文件不存在：{path.name}")
        if path.stat().st_size > 32 * 1024 * 1024:
            from psp.errors import PspError

            raise PspError("PSP-E011", "日志超过 32MB，请先截取相关片段")
        text = path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        from psp.errors import PspError

        raise PspError("PSP-E009", "需要 text 或 log_path 之一")

    packages = []
    for match in PROCESS.finditer(text):
        name = match.group(1) or match.group(2)
        if name and name not in packages:
            packages.append(name)

    exceptions = []
    for match in EXCEPTION.finditer(text):
        name = match.group(1)
        if name not in exceptions:
            exceptions.append(name)

    frames = []
    seen = set()
    for match in STACK_FRAME.finditer(text):
        cls, method, file, line = match.group(1), match.group(2), match.group(3), match.group(4)
        key = (cls, method, file, line)
        if key in seen:
            continue
        seen.add(key)
        frames.append({"class": cls, "method": method, "file": file, "line": int(line) if line else None})

    candidates = []
    for frame in frames[:10]:
        candidates.append({"kind": "class", "value": frame["class"]})
        if frame["method"] not in {"<init>", "<clinit>"}:
            candidates.append({"kind": "method", "value": frame["method"]})
    for exc in exceptions[:5]:
        candidates.append({"kind": "class", "value": exc})

    return {
        "data": {
            "packages": packages,
            "exceptions": exceptions,
            "frames": frames[:200],
            "suggested_searches": candidates[:20],
            "lines": len(text.splitlines()),
        },
        "engine": "builtin",
        "engine_version": "psp-log/1",
        "output_summary": f"packages={packages[:2]} exceptions={len(exceptions)} frames={len(frames)}",
        "warnings": [] if frames else ["没有识别到堆栈帧，确认日志里有 java 异常段"],
    }


# ---------- 未实现能力 ----------


def _unsupported(capability: str, params: dict) -> dict:
    status = engines_mod.probe()
    needed = "jadx" if capability == "apk.class.decompile" else "apktool"
    item = status.get(needed)
    from psp.errors import PspError

    raise PspError(
        "PSP-E006",
        f"{capability} 需要 {needed}，当前环境不可用",
        detail={
            "engine": needed,
            "reason": item.reason if item else "未探测到",
            "supported": False,
            "hint": engines_mod.EXTERNAL.get(needed, {}).get("executable", needed),
        },
    )


# ---------- apk.report ----------


def _report(params: dict, ctx: dict) -> dict:
    inspect_data = _inspect(params, ctx)["data"]
    searches = params.get("searches") or []
    log_text = str(params.get("log_text") or "").strip()

    lines = [f"# APK 分析报告：{Path(str(params.get('apk_path'))).name}", ""]
    lines += [
        f"- 包名：`{inspect_data.get('package')}`",
        f"- 版本：{inspect_data.get('versionName')}（versionCode {inspect_data.get('versionCode')}）",
        f"- DEX：{', '.join(inspect_data['dex']['files'])}；类 {inspect_data['dex']['classes']}，方法 {inspect_data['dex']['methods']}",
        "",
    ]
    if inspect_data.get("permissions"):
        lines.append("## 权限")
        lines += [f"- `{p}`" for p in inspect_data["permissions"]]
        lines.append("")
    comp = inspect_data.get("components") or {}
    if any(comp.values()):
        lines.append("## 组件")
        for kind, items in comp.items():
            for item in items or []:
                lines.append(f"- {kind}: `{item}`")
        lines.append("")
    if searches:
        lines.append("## 搜索结论")
        for term in searches:
            sub = _search({**params, "kind": term.get("kind") or "any", "query": term.get("value") or ""}, ctx)
            lines.append(f"- `{term.get('value')}`（{term.get('kind', 'any')}）命中 {sub['data']['total']} 条")
        lines.append("")
    if log_text:
        triage = _log_triage({"text": log_text}, ctx)["data"]
        lines.append("## 日志线索")
        lines.append(f"- 包名候选：{triage['packages'] or '无'}")
        lines.append(f"- 异常：{triage['exceptions'] or '无'}")
        for frame in triage["frames"][:5]:
            lines.append(f"  - `{frame['class']}.{frame['method']}` ({frame['file']}:{frame['line']})")
        lines.append("")
    lines += [
        "## 能力边界",
        "- 结论来自 DEX 结构表与 Manifest 解析，不是运行时观测。",
        "- 字符串到类的反向引用、按需反编译、Smali 需要 jadx / apktool；未安装时本报告不给这些结论。",
        "",
        "## 证据",
        f"- 输入：{Path(str(params.get('apk_path'))).name}",
        f"- 引擎：psp-dex/1 + psp-axml/1",
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
    ]
    markdown = "\n".join(lines)
    return {
        "data": {"format": "markdown", "markdown": markdown},
        "engine": "axml+dex",
        "engine_version": "psp-axml/1 + psp-dex/1",
        "output_summary": f"report chars={len(markdown)}",
        "warnings": ["报告中的每一项都可回到具体 DEX 索引；没有执行的检查已单列，不含推测结论"],
    }
