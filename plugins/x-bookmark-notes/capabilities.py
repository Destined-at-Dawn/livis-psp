# -*- coding: utf-8 -*-
"""把本地导出的 X 收藏整理成可增量同步的 Markdown 笔记。"""
from __future__ import annotations

import hashlib
import time
from datetime import datetime, timezone
from pathlib import Path

from psp.errors import PspError

import xbookmark_lib as lib


ENGINE = "notebook"
VERSION = "psp-xbookmark/1"


def handle(capability: str, params: dict, ctx: dict) -> dict:
    if not isinstance(params, dict):
        raise PspError("PSP-E009", "params 必须是对象")
    lib.reject_credentials(params)
    guard(ctx)
    routes = {
        "xbookmarks.ingest": _ingest,
        "xbookmarks.classify": _classify,
        "xbookmarks.note.render": _render,
        "xbookmarks.digest": _digest,
    }
    fn = routes.get(capability)
    if fn is None:
        raise PspError("PSP-E015", f"插件未实现能力：{capability}")
    return fn(params, ctx or {})


def guard(ctx) -> None:
    if not isinstance(ctx, dict):
        raise PspError("PSP-E009", "ctx 必须是对象")
    cancelled = ctx.get("cancelled")
    if callable(cancelled) and cancelled():
        raise PspError("PSP-E008", "请求已取消")
    deadline = ctx.get("deadline")
    if isinstance(deadline, (int, float)) and not isinstance(deadline, bool):
        if time.time() > float(deadline):
            raise PspError("PSP-E007", "已超过请求截止时间")


def _workspace(params: dict, ctx: dict) -> Path:
    root = Path(ctx.get("root") or ".").resolve()
    default = root / "var" / "x-bookmark-notes"
    raw = str(params.get("workspace") or "").strip()
    if not raw:
        default.mkdir(parents=True, exist_ok=True)
        return default
    path = Path(raw).expanduser()
    if ".." in path.parts:
        raise PspError("PSP-E005", "拒绝目录穿越")
    if not path.is_absolute():
        path = default / path
    path = path.resolve()
    if path == Path(path.anchor):
        raise PspError("PSP-E005", "拒绝把文件系统根目录当作工作目录")
    if path.exists() and not path.is_dir():
        raise PspError("PSP-E009", "workspace 必须是目录")
    if not path.exists():
        if not path.parent.is_dir():
            raise PspError("PSP-E009", "workspace 的父目录不存在")
        path.mkdir()
    return path


def _notes_dir(params: dict, ctx: dict) -> Path:
    workspace = _workspace(params, ctx)
    raw = str(params.get("notes_dir") or "").strip()
    if not raw:
        dest = workspace / "notes"
        dest.mkdir(parents=True, exist_ok=True)
        return dest
    path = Path(raw).expanduser()
    if ".." in path.parts:
        raise PspError("PSP-E005", "拒绝目录穿越")
    if not path.is_absolute():
        path = workspace / path
    path = path.resolve()
    if path == Path(path.anchor):
        raise PspError("PSP-E005", "拒绝把文件系统根目录当作笔记目录")
    if path.exists() and not path.is_dir():
        raise PspError("PSP-E009", "notes_dir 必须是目录")
    if not path.exists():
        if not path.parent.is_dir():
            raise PspError("PSP-E009", "notes_dir 的父目录不存在")
        path.mkdir()
    return path


def _done(data: dict, summary: str, warnings: list[str] | None = None, artifacts: list | None = None) -> dict:
    payload = {
        "data": data,
        "engine": ENGINE,
        "engine_version": VERSION,
        "warnings": list(warnings or []),
        "output_summary": summary,
    }
    if artifacts:
        payload["artifacts"] = artifacts
    return payload


def _read_source(params: dict, workspace: Path) -> tuple[str, list]:
    text = params.get("text")
    raw_path = params.get("path")
    items = params.get("items")
    provided = sum(value is not None for value in (text, raw_path, items))
    if provided != 1:
        raise PspError("PSP-E009", "text、path、items 必须且只能提供一个")
    if items is not None:
        if not isinstance(items, list):
            raise PspError("PSP-E009", "items 必须是数组")
        return "", []
    artifacts = []
    if raw_path is not None:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise PspError("PSP-E009", "path 不能为空")
        path = Path(raw_path.strip()).expanduser()
        if ".." in path.parts:
            raise PspError("PSP-E005", "拒绝目录穿越")
        if not path.is_absolute():
            path = workspace / path
        path = path.resolve()
        if not path.is_file():
            raise PspError("PSP-E010", "导入文件不存在或不是普通文件")
        if path.stat().st_size > lib.MAX_FILE_BYTES:
            raise PspError("PSP-E011", "导入文件超过体积上限")
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise PspError("PSP-E010", "导入文件不是 UTF-8 文本") from exc
        artifacts.append({"role": "input", "path": str(path)})
    if not isinstance(text, str) or not text.strip():
        raise PspError("PSP-E009", "导入内容不能为空")
    return text, artifacts


def _ingest(params: dict, ctx: dict) -> dict:
    fmt = str(params.get("format") or "auto")
    workspace = _workspace(params, ctx)
    warnings = ["本插件只读取调用方已经导出的本地文件，不连接 X"]
    text, artifacts = _read_source(params, workspace)
    if params.get("items") is not None:
        raw_items = params["items"]
        chosen = "items"
    else:
        raw_items, chosen = lib.parse_payload(text, fmt)
    if not raw_items:
        warnings.append("没有解析到收藏")
    records = []
    for item in raw_items:
        guard(ctx)
        records.append(lib.record_from_item(item, chosen))
    weak = sum(1 for record in records if record["weak_identity"])
    if weak:
        warnings.append(f"{weak} 条没有稳定的状态 id，使用了正文哈希作为临时身份")
    db = lib.Store(workspace)
    try:
        result = db.upsert_many(records, tick=lambda: guard(ctx))
        db.commit()
    finally:
        db.close()
    data = {key: result[key] for key in ("inserted", "updated", "skipped", "weak_identity")}
    data["count"] = len(records)
    data["format"] = chosen
    return _done(data, f"inserted={data['inserted']} updated={data['updated']} skipped={data['skipped']}", warnings, artifacts)


def _id_list(params: dict) -> list[str] | None:
    raw = params.get("tweet_ids")
    if raw is None:
        return None
    if not isinstance(raw, list) or any(not isinstance(item, str) or not item.strip() for item in raw):
        raise PspError("PSP-E009", "tweet_ids 必须是非空字符串数组")
    return [item.strip() for item in raw]


def _classify(params: dict, ctx: dict) -> dict:
    workspace = _workspace(params, ctx)
    db = lib.Store(workspace)
    try:
        rules = params.get("rules")
        if rules is None:
            rules = db.load_rules()
        else:
            rules = lib.normalize_rules(rules)
            if params.get("save_rules"):
                db.save_rules(rules)
        wanted = _id_list(params)
        rows = db.list_ids(wanted)
        if wanted is not None and len(rows) != len(set(wanted)):
            raise PspError("PSP-E010", "有 tweet_id 不在本地索引中")
        classified = []
        for record in rows:
            guard(ctx)
            updated = lib.apply_rules(record, rules)
            db.save_classified(updated)
            classified.append({
                "tweet_id": updated["tweet_id"],
                "category": updated["category"],
                "tags": updated["tags"],
                "kinds": updated["kinds"],
            })
        db.commit()
    finally:
        db.close()
    return _done(
        {"count": len(classified), "items": classified},
        f"classified={len(classified)}",
        ["分类使用本地关键词和形态规则，不调用模型"],
    )


def _write_note(folder: Path, record: dict, force: bool) -> str:
    content = lib.render_markdown(record)
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    dest = folder / f"{record['tweet_id']}.md"
    if dest.exists():
        old = dest.read_text(encoding="utf-8")
        if f"generator: {lib.GENERATOR}" not in old:
            raise PspError("PSP-E009", f"目标笔记已存在且不是本插件生成的：{dest.name}")
        if old == content and not force:
            return "skipped"
        dest.write_text(content, encoding="utf-8")
        return "updated"
    dest.write_text(content, encoding="utf-8")
    return "written"


def _render(params: dict, ctx: dict) -> dict:
    notes = _notes_dir(params, ctx)
    workspace = _workspace(params, ctx)
    force = bool(params.get("force"))
    db = lib.Store(workspace)
    try:
        wanted = _id_list(params)
        rows = db.list_ids(wanted)
        if wanted is not None and not rows:
            raise PspError("PSP-E010", "没有可渲染的收藏")
        if wanted is not None and len(rows) != len(set(wanted)):
            raise PspError("PSP-E010", "有 tweet_id 不在本地索引中")
        counts = {"written": 0, "updated": 0, "skipped": 0}
        names = []
        for record in rows:
            guard(ctx)
            state = _write_note(notes, record, force)
            counts[state] += 1
            if state != "skipped":
                content = lib.render_markdown(record)
                db.mark_rendered(record["tweet_id"], hashlib.sha256(content.encode("utf-8")).hexdigest())
            names.append(f"{record['tweet_id']}.md")
        db.commit()
    finally:
        db.close()
    return _done(
        {"notes_name": notes.name, **counts, "files": names},
        f"written={counts['written']} updated={counts['updated']} skipped={counts['skipped']}",
        ["笔记只写入 notes_dir，不下载媒体文件"],
    )


def _digest(params: dict, ctx: dict) -> dict:
    period = str(params.get("period") or "day")
    anchor = str(params.get("anchor") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    category = str(params.get("category") or "").strip()
    start, end, stamp = lib.window_for(period, anchor)
    notes = _notes_dir(params, ctx)
    workspace = _workspace(params, ctx)
    db = lib.Store(workspace)
    try:
        rows = db.in_window(start, end, category)
        missing_time = 0
        for record in db.list_ids():
            if not record["created_ts"]:
                missing_time += 1
        counts = db.category_counts()
        db.commit()
    finally:
        db.close()
    lines = [f"# X 收藏汇总 {stamp}", "", f"- 窗口：{period}", f"- 条目：{len(rows)}", ""]
    if category:
        lines.append(f"- 主题：{category}")
        lines.append("")
    if not rows:
        lines.append("本窗口没有收藏。")
    else:
        for record in rows:
            lines.append(f"- [{record['category'] or 'unsorted'}] {record['author']}: {record['body'][:80]}")
    lines += ["", "本汇总由本地索引生成，不代表已经同步线上收藏。", ""]
    digest_text = "\n".join(lines)
    folder = notes / "digests"
    folder.mkdir(exist_ok=True)
    digest_path = folder / f"{stamp}.md"
    digest_state = "skipped" if digest_path.is_file() and digest_path.read_text(encoding="utf-8") == digest_text else "written"
    digest_path.write_text(digest_text, encoding="utf-8")
    moc_lines = ["# 收藏索引", "", "## 分类", ""]
    if counts:
        for name, count in sorted(counts.items()):
            moc_lines.append(f"- {name}：{count}")
    else:
        moc_lines.append("- （无）")
    moc_lines += ["", "## 汇总", ""]
    for path in sorted(folder.glob("*.md")):
        moc_lines.append(f"- [[{path.stem}]]")
    moc_lines.append("")
    moc_text = "\n".join(moc_lines)
    moc_path = notes / "moc.md"
    moc_state = "skipped" if moc_path.is_file() and moc_path.read_text(encoding="utf-8") == moc_text else "written"
    moc_path.write_text(moc_text, encoding="utf-8")
    warnings = []
    if not rows:
        warnings.append("本窗口没有收藏")
    if missing_time:
        warnings.append(f"{missing_time} 条收藏没有可解析的时间，未进入窗口")
    return _done(
        {
            "stamp": stamp,
            "period": period,
            "count": len(rows),
            "digest_name": digest_path.name,
            "digest_state": digest_state,
            "moc_state": moc_state,
            "categories": counts,
        },
        f"period={period} stamp={stamp} count={len(rows)}",
        warnings,
    )
