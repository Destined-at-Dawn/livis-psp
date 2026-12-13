# -*- coding: utf-8 -*-
"""本地 X 收藏索引、规则分类与 Markdown 笔记。不访问网络，不接受凭据。"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from psp.errors import PspError

MAX_FILE_BYTES = 2_000_000
MAX_ITEMS = 5000
MAX_TEXT = 8000
GENERATOR = "org.linius.x-bookmark-notes"
STATUS_RE = re.compile(
    r"https?://(?:www\.)?(?:x|twitter|mobile\.twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d+)",
    re.IGNORECASE,
)
CODE_RE = re.compile(r"```|(?:^|\s)(?:def |class |fn |func |import |SELECT |const |let )", re.IGNORECASE)
TUTORIAL_RE = re.compile(r"教程|一步步|手把手|how to|step[- ]by[- ]step|入门", re.IGNORECASE)
THREAD_RE = re.compile(r"🧵|^\s*\d+/|thread|线程", re.IGNORECASE)
LINK_RE = re.compile(r"https?://", re.IGNORECASE)
CREDENTIAL_KEY = re.compile(r"token|cookie|password|secret|authorization|credential", re.IGNORECASE)

SCHEMA = """
CREATE TABLE IF NOT EXISTS bookmarks (
    tweet_id TEXT PRIMARY KEY,
    url TEXT,
    author TEXT,
    body TEXT,
    created_at TEXT,
    created_ts TEXT,
    media_json TEXT,
    tags_json TEXT,
    category TEXT,
    kinds_json TEXT,
    source_format TEXT,
    content_hash TEXT,
    render_hash TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS saved_rules (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def reject_credentials(params: dict) -> None:
    for key in params:
        if CREDENTIAL_KEY.search(str(key)):
            raise PspError("PSP-E009", "本插件不接受账号凭据，也不访问 X 的网络接口")


def parse_time(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    patterns = (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%a %b %d %H:%M:%S %z %Y",
    )
    for pattern in patterns:
        try:
            if pattern.endswith("Z"):
                parsed = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            else:
                parsed = datetime.strptime(text, pattern)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            continue
    return ""


def canonical_url(user: str, tweet_id: str) -> str:
    return f"https://x.com/{user}/status/{tweet_id}"


def yaml_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _tags(value) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        parts = re.split(r"[,，]", value)
    elif isinstance(value, list):
        parts = value
    else:
        raise PspError("PSP-E009", "tags 必须是字符串或数组")
    out = []
    for part in parts:
        text = str(part).strip()
        if text and text not in out:
            out.append(text[:40])
        if len(out) >= 20:
            break
    return out


def _media(value) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        rows = [value]
    elif isinstance(value, list):
        rows = value
    else:
        return []
    out = []
    for item in rows:
        if isinstance(item, dict):
            item = item.get("url") or item.get("src") or ""
        text = str(item).strip()
        if text and "\n" not in text:
            out.append(text[:500])
        if len(out) >= 20:
            break
    return out


def _author(item: dict) -> str:
    user = item.get("user") if isinstance(item, dict) else None
    if user is None:
        user = item.get("author")
    if isinstance(user, dict):
        return str(user.get("screen_name") or user.get("username") or user.get("name") or "").strip()[:40]
    if isinstance(user, str) and user.strip():
        return user.strip()[:40]
    for key in ("screen_name", "username"):
        if item.get(key):
            return str(item.get(key)).strip()[:40]
    return ""


def record_from_item(item: dict, source_format: str) -> dict:
    if not isinstance(item, dict):
        raise PspError("PSP-E009", "每条收藏必须是对象")
    url = str(item.get("url") or item.get("tweet_url") or item.get("link") or "").strip()
    match = STATUS_RE.search(url)
    tweet_id = str(item.get("tweet_id") or item.get("id") or item.get("rest_id") or item.get("id_str") or "").strip()
    author = _author(item)
    if match:
        author = author or match.group(1)
        tweet_id = tweet_id or match.group(2)
        url = canonical_url(match.group(1), match.group(2))
    elif tweet_id.isdigit() and author:
        url = url or canonical_url(author, tweet_id)
    text = str(item.get("text") or item.get("full_text") or item.get("content") or "").strip()
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT]
    if not tweet_id:
        if not text and not url:
            raise PspError("PSP-E009", "收藏缺少 tweet_id、URL 和正文，无法去重")
        tweet_id = "local_" + hashlib.sha256(f"{author}\n{text}\n{url}".encode("utf-8")).hexdigest()[:16]
    if not re.fullmatch(r"[A-Za-z0-9_]{1,40}", tweet_id):
        raise PspError("PSP-E009", "tweet_id 含有不能作为文件名的字符")
    created_raw = str(item.get("created_at") or item.get("createdAt") or item.get("time") or "")
    kinds = []
    if item.get("conversation_id") and str(item.get("conversation_id")) not in {tweet_id, ""}:
        kinds.append("thread")
    return {
        "tweet_id": tweet_id,
        "url": url,
        "author": author,
        "body": text,
        "created_at": created_raw.strip(),
        "created_ts": parse_time(created_raw),
        "media": _media(item.get("media") if item.get("media") is not None else item.get("images") or item.get("photos")),
        "tags": _tags(item.get("tags")),
        "category": str(item.get("category") or "").strip()[:40],
        "kinds": kinds,
        "source_format": source_format,
        "weak_identity": tweet_id.startswith("local_"),
    }


def strip_tags(html: str) -> str:
    text = re.sub(r"(?is)<(script|style)\b.*?>.*?</\1>", " ", html)
    text = re.sub(r"(?is)<br\s*/?>", "\n", text)
    text = re.sub(r"(?is)</(p|div|article|li|h[1-6])>", "\n", text)
    text = re.sub(r"(?is)<[^>]+>", " ", text)
    return re.sub(r"[ \t]+\n", "\n", text)


def parse_html(html: str) -> list[dict]:
    matches = list(STATUS_RE.finditer(html))
    items = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else match.end() + 800
        chunk = strip_tags(html[match.end():end])
        text = re.sub(r"\s+", " ", chunk).strip()[:500]
        items.append({
            "tweet_id": match.group(2),
            "url": canonical_url(match.group(1), match.group(2)),
            "author": match.group(1),
            "text": text,
        })
    return items


def parse_pasted(text: str) -> list[dict]:
    matches = list(STATUS_RE.finditer(text))
    if not matches:
        raise PspError("PSP-E010", "粘贴文本里没有 X 状态链接")
    items = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        chunk = text[match.end():end]
        author = match.group(1)
        created_at = ""
        tags = ""
        body_lines = []
        for line in chunk.splitlines():
            stripped = line.strip()
            lower = stripped.lower()
            if lower.startswith("author:"):
                author = stripped.split(":", 1)[1].strip() or author
            elif lower.startswith("created_at:"):
                created_at = stripped.split(":", 1)[1].strip()
            elif lower.startswith("tags:"):
                tags = stripped.split(":", 1)[1].strip()
            elif stripped:
                body_lines.append(stripped)
        items.append({
            "tweet_id": match.group(2),
            "url": canonical_url(match.group(1), match.group(2)),
            "author": author,
            "text": " ".join(body_lines)[:MAX_TEXT],
            "created_at": created_at,
            "tags": tags,
        })
    return items


def parse_csv(text: str) -> list[dict]:
    try:
        reader = csv.DictReader(io.StringIO(text))
        rows = []
        for row in reader:
            if row is None:
                continue
            lowered = {(key or "").strip().lower(): (value or "") for key, value in row.items()}
            if not any(lowered.values()):
                continue
            rows.append({
                "tweet_id": lowered.get("tweet_id") or lowered.get("id") or "",
                "url": lowered.get("url") or lowered.get("link") or "",
                "author": lowered.get("author") or lowered.get("username") or lowered.get("screen_name") or "",
                "text": lowered.get("text") or lowered.get("content") or "",
                "created_at": lowered.get("created_at") or lowered.get("time") or "",
                "tags": lowered.get("tags") or "",
                "media": lowered.get("media") or "",
            })
        return rows
    except csv.Error as exc:
        raise PspError("PSP-E010", "CSV 无法解析") from exc


def parse_json(text: str) -> list[dict]:
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise PspError("PSP-E010", "JSON 无法解析") from exc
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("bookmarks", "items", "data"):
            if isinstance(payload.get(key), list):
                return payload[key]
    raise PspError("PSP-E010", "JSON 里没有收藏数组")


def parse_payload(text: str, fmt: str) -> tuple[list[dict], str]:
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise PspError("PSP-E011", "导入文本超过体积上限")
    chosen = fmt
    if fmt == "auto":
        stripped = text.lstrip()
        if stripped.startswith("{") or stripped.startswith("["):
            chosen = "json"
        elif "tweet_id" in text.splitlines()[0].lower() or "url," in text.splitlines()[0].lower():
            chosen = "csv"
        elif "<" in text and ">" in text and STATUS_RE.search(text):
            chosen = "html"
        else:
            chosen = "text"
    if chosen == "json":
        return parse_json(text), chosen
    if chosen == "csv":
        return parse_csv(text), chosen
    if chosen == "html":
        return parse_html(text), chosen
    if chosen == "text":
        return parse_pasted(text), chosen
    raise PspError("PSP-E009", "format 只能是 auto、json、csv、html 或 text")


def content_hash(record: dict) -> str:
    raw = json.dumps({
        "url": record["url"],
        "author": record["author"],
        "body": record["body"],
        "created_at": record["created_at"],
        "media": record["media"],
    }, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def detect_kinds(record: dict) -> list[str]:
    text = record["body"]
    kinds = list(record.get("kinds") or [])
    if THREAD_RE.search(text) and "thread" not in kinds:
        kinds.append("thread")
    own = record.get("url") or ""
    for match in LINK_RE.finditer(text):
        if not own or own not in text[max(0, match.start() - 8):match.end() + 8]:
            if "link" not in kinds:
                kinds.append("link")
            break
    if CODE_RE.search(text) and "code" not in kinds:
        kinds.append("code")
    if TUTORIAL_RE.search(text) and "tutorial" not in kinds:
        kinds.append("tutorial")
    return kinds


def default_category(kinds: list[str]) -> str:
    if "tutorial" in kinds:
        return "教程"
    if "code" in kinds:
        return "代码"
    if "link" in kinds:
        return "链接"
    if "thread" in kinds:
        return "线程"
    return "unsorted"


def apply_rules(record: dict, rules: list[dict]) -> dict:
    if not isinstance(rules, list):
        raise PspError("PSP-E009", "rules 必须是数组")
    haystack = f"{record['body']}\n{record['author']}".lower()
    tags = list(record.get("tags") or [])
    category = record.get("category") or ""
    kinds = detect_kinds(record)
    for rule in rules:
        if not isinstance(rule, dict):
            raise PspError("PSP-E009", "每条分类规则必须是对象")
        keywords = rule.get("keywords") or []
        if not isinstance(keywords, list):
            raise PspError("PSP-E009", "keywords 必须是数组")
        matched = False
        for word in keywords:
            if not isinstance(word, str) or not word.strip():
                raise PspError("PSP-E009", "keyword 必须是非空字符串")
            if word.strip().lower() in haystack:
                matched = True
                break
        pattern = rule.get("pattern")
        if pattern:
            if not isinstance(pattern, str):
                raise PspError("PSP-E009", "pattern 必须是字符串")
            try:
                if re.search(pattern, record["body"], re.IGNORECASE):
                    matched = True
            except re.error as exc:
                raise PspError("PSP-E009", f"分类规则的正则无法编译：{exc}") from exc
        if not matched:
            continue
        rule_category = str(rule.get("category") or "").strip()
        if rule_category and not category:
            category = rule_category[:40]
        for tag in _tags(rule.get("tags")):
            if tag not in tags:
                tags.append(tag)
        for kind in rule.get("kinds") or []:
            if kind in {"thread", "link", "code", "tutorial"} and kind not in kinds:
                kinds.append(kind)
    if not category:
        category = default_category(kinds)
    record = dict(record)
    record["tags"] = tags
    record["category"] = category
    record["kinds"] = kinds
    return record


def normalize_rules(rules: list) -> list[dict]:
    if len(rules) > 100:
        raise PspError("PSP-E011", "分类规则超过 100 条")
    cleaned = []
    for rule in rules:
        apply_rules({
            "body": "", "author": "", "url": "", "tags": [], "category": "", "kinds": [],
        }, [rule])
        cleaned.append(rule)
    return cleaned


def render_markdown(record: dict) -> str:
    lines = ["---", f"author: {yaml_quote(record['author'])}", f"url: {yaml_quote(record['url'])}",
             f"created_at: {yaml_quote(record['created_ts'] or record['created_at'])}",
             f"category: {yaml_quote(record['category'])}"]
    if record["tags"]:
        lines.append("tags:")
        lines += [f"  - {yaml_quote(tag)}" for tag in record["tags"]]
    else:
        lines.append("tags: []")
    if record["media"]:
        lines.append("media:")
        lines += [f"  - {yaml_quote(item)}" for item in record["media"]]
    else:
        lines.append("media: []")
    lines += [
        f"tweet_id: {yaml_quote(record['tweet_id'])}",
        "source: x-bookmark",
        f"generator: {GENERATOR}",
        "---",
        "",
        f"# {record['author'] or 'bookmark'} {record['tweet_id']}",
        "",
        record["body"] or "（无正文）",
        "",
    ]
    if record["kinds"]:
        lines += ["", "识别：" + "、".join(record["kinds"]), ""]
    return "\n".join(lines)


def window_for(period: str, anchor: str) -> tuple[datetime, datetime, str]:
    if period not in {"day", "week"}:
        raise PspError("PSP-E009", "period 只能是 day 或 week")
    try:
        day = datetime.strptime(anchor, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise PspError("PSP-E009", "anchor 必须是 YYYY-MM-DD") from exc
    if period == "day":
        return day, day + timedelta(days=1), day.strftime("%Y-%m-%d")
    start = day - timedelta(days=day.weekday())
    iso = start.isocalendar()
    return start, start + timedelta(days=7), f"{iso.year}-W{iso.week:02d}"


class Store:
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.conn = sqlite3.connect(workspace / "bookmarks.sqlite3")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def upsert_many(self, records: list[dict], tick=None) -> dict:
        if len(records) > MAX_ITEMS:
            raise PspError("PSP-E011", f"单次导入超过 {MAX_ITEMS} 条")
        inserted = updated = skipped = 0
        weak = 0
        ids = []
        for index, record in enumerate(records):
            if tick and index % 50 == 0:
                tick()
            digest = content_hash(record)
            row = self.conn.execute("SELECT content_hash FROM bookmarks WHERE tweet_id=?", (record["tweet_id"],)).fetchone()
            if record["weak_identity"]:
                weak += 1
            if row is None:
                self._write(record, digest, None)
                inserted += 1
            elif row["content_hash"] == digest:
                skipped += 1
            else:
                self._write(record, digest, keep_render=True)
                updated += 1
            ids.append(record["tweet_id"])
        return {"inserted": inserted, "updated": updated, "skipped": skipped, "weak_identity": weak, "ids": ids}

    def _write(self, record: dict, digest: str, keep_render: bool = False) -> None:
        previous = None
        if keep_render:
            previous = self.conn.execute(
                "SELECT render_hash, category, tags_json, kinds_json FROM bookmarks WHERE tweet_id=?",
                (record["tweet_id"],),
            ).fetchone()
        category = record["category"] or (previous["category"] if previous else "")
        tags = record["tags"] or (json.loads(previous["tags_json"]) if previous else [])
        kinds = record["kinds"] or (json.loads(previous["kinds_json"]) if previous else [])
        render_hash = previous["render_hash"] if previous else ""
        self.conn.execute(
            """INSERT INTO bookmarks
               (tweet_id, url, author, body, created_at, created_ts, media_json, tags_json, category,
                kinds_json, source_format, content_hash, render_hash, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(tweet_id) DO UPDATE SET
                 url=excluded.url, author=excluded.author, body=excluded.body, created_at=excluded.created_at,
                 created_ts=excluded.created_ts, media_json=excluded.media_json, tags_json=excluded.tags_json,
                 category=excluded.category, kinds_json=excluded.kinds_json, source_format=excluded.source_format,
                 content_hash=excluded.content_hash, render_hash=excluded.render_hash, updated_at=excluded.updated_at""",
            (
                record["tweet_id"], record["url"], record["author"], record["body"], record["created_at"],
                record["created_ts"], json.dumps(record["media"], ensure_ascii=False),
                json.dumps(tags, ensure_ascii=False), category, json.dumps(kinds, ensure_ascii=False),
                record["source_format"], digest, render_hash, now(),
            ),
        )

    def list_ids(self, tweet_ids: list[str] | None = None) -> list[dict]:
        if tweet_ids:
            placeholders = ",".join("?" for _ in tweet_ids)
            rows = self.conn.execute(
                f"SELECT * FROM bookmarks WHERE tweet_id IN ({placeholders}) ORDER BY created_ts, tweet_id",
                tweet_ids,
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM bookmarks ORDER BY created_ts, tweet_id").fetchall()
        return [self._row(row) for row in rows]

    def _row(self, row: sqlite3.Row) -> dict:
        return {
            "tweet_id": row["tweet_id"],
            "url": row["url"],
            "author": row["author"],
            "body": row["body"],
            "created_at": row["created_at"],
            "created_ts": row["created_ts"],
            "media": json.loads(row["media_json"] or "[]"),
            "tags": json.loads(row["tags_json"] or "[]"),
            "category": row["category"] or "",
            "kinds": json.loads(row["kinds_json"] or "[]"),
            "source_format": row["source_format"],
            "content_hash": row["content_hash"],
            "render_hash": row["render_hash"] or "",
            "weak_identity": str(row["tweet_id"]).startswith("local_"),
        }

    def save_classified(self, record: dict) -> None:
        self.conn.execute(
            "UPDATE bookmarks SET tags_json=?, category=?, kinds_json=?, updated_at=? WHERE tweet_id=?",
            (json.dumps(record["tags"], ensure_ascii=False), record["category"],
             json.dumps(record["kinds"], ensure_ascii=False), now(), record["tweet_id"]),
        )

    def save_rules(self, rules: list[dict]) -> None:
        self.conn.execute("DELETE FROM saved_rules")
        self.conn.execute(
            "INSERT INTO saved_rules (id, payload) VALUES (?, ?)",
            ("active", json.dumps(rules, ensure_ascii=False)),
        )

    def load_rules(self) -> list[dict]:
        row = self.conn.execute("SELECT payload FROM saved_rules WHERE id='active'").fetchone()
        if row is None:
            return []
        return json.loads(row["payload"])

    def mark_rendered(self, tweet_id: str, digest: str) -> None:
        self.conn.execute("UPDATE bookmarks SET render_hash=? WHERE tweet_id=?", (digest, tweet_id))

    def in_window(self, start: datetime, end: datetime, category: str) -> list[dict]:
        rows = []
        for record in self.list_ids():
            if category and record["category"] != category:
                continue
            if not record["created_ts"]:
                continue
            stamp = datetime.strptime(record["created_ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if start <= stamp < end:
                rows.append(record)
        return rows

    def category_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for record in self.list_ids():
            key = record["category"] or "unsorted"
            counts[key] = counts.get(key, 0) + 1
        return counts
