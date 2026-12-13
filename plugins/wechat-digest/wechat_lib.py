# -*- coding: utf-8 -*-
"""本地聊天与文章摘要。只读已经导出的文本，不打开数据库。"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from psp.errors import PspError

GENERATOR = "org.linius.wechat-digest"
ENGINE = "digest"
VERSION = "psp-wechat/1"
CREDENTIAL_KEY = re.compile(
    r"(?i)^(password|passwd|pwd|secret|token|api[-_]?key|access[-_]?key|private[-_]?key|"
    r"cookie|authorization|credential|session|refresh[-_]?token)$"
)
DB_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".db-wal", ".db-shm"}
KINDS = {"message", "article", "link", "decision", "action"}
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
TIME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})?)?$")
ACTION_RE = re.compile(r"(请|麻烦|需要|待办|TODO|ToDo|跟进|负责|action:)", re.I)
DECISION_RE = re.compile(r"(决定|同意采用|拍板|结论[:：]|agreed|decision[:：]|我们决定)")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2}|\d{1,2}月\d{1,2}日)")
RELATIVE_RE = re.compile(r"(今天|明天|后天|周一|周二|周三|周四|周五|周六|周日|本周|下周|下周一)")
DEADLINE_CUE = re.compile(r"(截止|之前|deadline|due|before|by|前)", re.I)
LINK_RE = re.compile(r"https?://[^\s<>()\[\]\"']+")
PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
ARTICLE_RE = re.compile(r"^#\s+article:\s*(.+)$", re.I)
CHAT_RE = re.compile(r"^#\s+chat:\s*(.+)$", re.I)
META_RE = re.compile(r"^-\s+(author|url|published_at):\s*(.*)$", re.I)
DATE_LINE_RE = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s*$")
BULLET_RE = re.compile(r"^[-*]\s+(?:(\d{1,2}:\d{2})\s+)?([^:：]{1,40})[:：]\s*(.+)$")
STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "you", "are", "was", "were", "from",
    "have", "has", "but", "not", "our", "your", "they", "them", "just", "about",
    "他们", "我们", "这个", "那个", "然后", "所以", "但是", "如果", "因为", "一个",
    "没有", "就是", "还是", "什么", "怎么", "可以", "已经", "不是", "自己", "现在",
}
MAX_MESSAGES = 2_000
MAX_TEXT = 8_000
MAX_FILE_BYTES = 1_000_000
MAX_STATE_BYTES = 8_000_000


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def reject_credentials(value, *, where: str = "params") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if CREDENTIAL_KEY.match(str(key)):
                raise PspError("PSP-E009", f"{where} 含凭据字段，本插件不接受")
            reject_credentials(item, where=f"{where}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            reject_credentials(item, where=f"{where}[{index}]")


def call_tick(tick) -> None:
    if tick is not None:
        tick()


def as_str(value, label: str, *, required: bool = True, limit: int = 4_000) -> str:
    if value is None:
        if required:
            raise PspError("PSP-E009", f"缺少 {label}")
        return ""
    if not isinstance(value, str):
        raise PspError("PSP-E009", f"{label} 必须是字符串")
    text = value.strip()
    if required and not text:
        raise PspError("PSP-E009", f"{label} 不能为空")
    if len(text) > limit:
        raise PspError("PSP-E011", f"{label} 超过长度上限")
    return text


def as_int(value, label: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PspError("PSP-E009", f"{label} 必须是 {lo} 到 {hi} 的整数")
    if value < lo or value > hi:
        raise PspError("PSP-E009", f"{label} 超出范围")
    return value


def redact(text: str) -> tuple[str, int]:
    count = 0

    def phone(_match) -> str:
        nonlocal count
        count += 1
        return "<phone>"

    def email(_match) -> str:
        nonlocal count
        count += 1
        return "<email>"

    text = PHONE_RE.sub(phone, text)
    text = EMAIL_RE.sub(email, text)
    return text, count


def extract_links(text: str) -> list[str]:
    found = []
    for raw in LINK_RE.findall(text):
        url = raw.rstrip(".,);，。、")
        if url and url not in found:
            found.append(url)
    return found


def parse_time(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    match = TIME_RE.match(text)
    if not match:
        raise PspError("PSP-E009", "sent_at 必须是 YYYY-MM-DD 或 ISO-8601")
    try:
        datetime.strptime(match.group(1), "%Y-%m-%d")
    except ValueError as exc:
        raise PspError("PSP-E009", "sent_at 不是有效日期") from exc
    return text


def parse_day(value: str) -> date:
    text = as_str(value, "anchor", limit=40)
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError as exc:
        raise PspError("PSP-E009", "anchor 必须是 YYYY-MM-DD") from exc


def content_tokens(text: str) -> list[str]:
    found = []
    for word in re.findall(r"[A-Za-z][A-Za-z0-9-]{2,}", text.lower()):
        if word not in STOPWORDS:
            found.append(word)
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        pieces = [run] if len(run) == 2 else [run[i:i + 2] for i in range(len(run) - 1)]
        for piece in pieces:
            if piece not in STOPWORDS:
                found.append(piece)
    return found


def is_action(message: dict) -> bool:
    return message["kind"] == "action" or bool(ACTION_RE.search(message["text"]))


def is_decision(message: dict) -> bool:
    return message["kind"] == "decision" or bool(DECISION_RE.search(message["text"]))


def deadline_of(message: dict) -> str:
    dated = DATE_RE.search(message["text"])
    if dated:
        return dated.group(1)
    relative = RELATIVE_RE.search(message["text"])
    if relative and DEADLINE_CUE.search(message["text"]):
        return relative.group(1)
    return ""


def clip(text: str, limit: int = 240) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1] + "…"


def _dump(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _assert_owned(path: Path) -> None:
    if not path.exists():
        return
    if not path.is_file():
        raise PspError("PSP-E009", f"目标已存在且不是文件：{path.name}")
    try:
        old = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise PspError("PSP-E010", f"目标文件不是 UTF-8 文本：{path.name}") from exc
    if GENERATOR not in old:
        raise PspError("PSP-E009", f"目标文件已存在且不是本插件生成的：{path.name}")


def load_store(workspace: Path) -> dict:
    path = workspace / "store.json"
    if not path.exists():
        return {"generator": GENERATOR, "messages": []}
    if path.stat().st_size > MAX_STATE_BYTES:
        raise PspError("PSP-E011", "本地索引超过体积上限")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PspError("PSP-E010", "本地索引损坏") from exc
    if not isinstance(data, dict) or data.get("generator") != GENERATOR or not isinstance(data.get("messages"), list):
        raise PspError("PSP-E010", "本地索引不是本插件生成的")
    return data


def save_store(workspace: Path, store: dict) -> None:
    path = workspace / "store.json"
    _assert_owned(path)
    store["generator"] = GENERATOR
    store["updated_at"] = now()
    _dump(path, store)


def parse_markdown(text: str) -> list[dict]:
    mode = "chat"
    chat = ""
    current_date = ""
    article = {"title": "", "author": "", "url": "", "published_at": "", "body": []}
    saw_article = False
    messages: list[dict] = []

    def flush() -> None:
        nonlocal saw_article
        if not saw_article:
            return
        body = "\n".join(article["body"]).strip()
        title = article["title"].strip()
        if not title and not body:
            saw_article = False
            return
        messages.append({
            "chat": chat or title,
            "sender": article["author"],
            "text": body or title,
            "title": title,
            "sent_at": article["published_at"],
            "url": article["url"],
            "kind": "article",
        })
        saw_article = False

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if mode == "article":
                article["body"].append("")
            continue
        article_match = ARTICLE_RE.match(line)
        if article_match:
            flush()
            mode = "article"
            saw_article = True
            article = {
                "title": article_match.group(1).strip(),
                "author": "",
                "url": "",
                "published_at": "",
                "body": [],
            }
            continue
        chat_match = CHAT_RE.match(line)
        if chat_match:
            flush()
            mode = "chat"
            chat = chat_match.group(1).strip()
            continue
        if mode == "article":
            meta = META_RE.match(line)
            if meta:
                article[meta.group(1).lower()] = meta.group(2).strip()
                continue
            article["body"].append(line)
            continue
        date_match = DATE_LINE_RE.match(line)
        if date_match:
            current_date = date_match.group(1)
            continue
        bullet = BULLET_RE.match(line)
        if not bullet:
            continue
        clock, sender, body = bullet.group(1), bullet.group(2).strip(), bullet.group(3).strip()
        if current_date and clock:
            sent = f"{current_date}T{int(clock.split(':')[0]):02d}:{clock.split(':')[1]}:00"
        else:
            sent = current_date
        messages.append({
            "chat": chat,
            "sender": sender,
            "text": body,
            "sent_at": sent,
            "kind": "message",
        })
    flush()
    return messages


def parse_json_payload(text: str) -> list:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PspError("PSP-E010", "JSON 无法解析") from exc
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("messages", "items", "data"):
            if key in data:
                rows = data[key]
                if not isinstance(rows, list):
                    raise PspError("PSP-E010", f"JSON 的 {key} 必须是数组")
                return rows
    raise PspError("PSP-E010", "JSON 里没有消息数组")


def message_from_item(item) -> tuple[dict, int]:
    if not isinstance(item, dict):
        raise PspError("PSP-E009", "每条消息必须是对象")
    reject_credentials(item, where="message")
    article = item.get("article") if isinstance(item.get("article"), dict) else {}
    reject_credentials(article, where="article")
    title = as_str(item.get("title") or article.get("title"), "title", required=False, limit=300)
    raw_text = item.get("text")
    if raw_text is None:
        raw_text = item.get("content") if item.get("content") is not None else item.get("body")
    if raw_text is None:
        raw_text = article.get("summary") or ""
    if not isinstance(raw_text, str):
        raise PspError("PSP-E009", "消息正文必须是字符串")
    raw_text = raw_text.strip()
    if not raw_text and title:
        raw_text = title
    if not raw_text:
        raise PspError("PSP-E009", "消息缺少正文")
    if len(raw_text) > MAX_TEXT:
        raise PspError("PSP-E011", "单条消息超过长度上限")
    kind = str(item.get("kind") or ("article" if article or title else "message"))
    if kind not in KINDS:
        raise PspError("PSP-E009", "kind 只能是 message、article、link、decision 或 action")
    chat = as_str(item.get("chat") or item.get("room") or item.get("conversation") or "", "chat", required=False, limit=120)
    sender = as_str(
        item.get("sender") or item.get("from") or article.get("author") or "",
        "sender",
        required=False,
        limit=80,
    )
    sent_at = parse_time(item.get("sent_at") or item.get("time") or article.get("published_at"))
    url = as_str(item.get("url") or article.get("url") or "", "url", required=False, limit=2_000)
    links = extract_links(raw_text)
    if url:
        if not url.lower().startswith(("http://", "https://")):
            raise PspError("PSP-E009", "url 只接受 http 或 https")
        if url not in links:
            links.insert(0, url)
    stored, redacted = redact(raw_text)
    title, title_redacted = redact(title)
    sender, sender_redacted = redact(sender)
    explicit = item.get("id")
    if explicit not in (None, ""):
        message_id = as_str(explicit, "id", limit=80)
        if not ID_RE.match(message_id):
            raise PspError("PSP-E009", "消息 id 含有不能作为键的字符")
        weak = False
    else:
        identity = "\n".join([chat, sender, sent_at, stored, kind, url])
        message_id = "m_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
        weak = True
    record = {
        "id": message_id,
        "chat": chat,
        "sender": sender,
        "text": stored,
        "title": title,
        "sent_at": sent_at,
        "kind": kind,
        "url": url,
        "links": links,
        "weak_identity": weak,
    }
    record["content_hash"] = hashlib.sha256(
        json.dumps(
            {key: record[key] for key in ("text", "title", "sender", "chat", "sent_at", "kind", "url", "links")},
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    return record, redacted + title_redacted + sender_redacted


def _read_export(workspace: Path, params: dict) -> tuple[str, str, list]:
    text = params.get("text")
    raw_path = params.get("path")
    items = params.get("items")
    provided = sum(value is not None for value in (text, raw_path, items))
    if provided != 1:
        raise PspError("PSP-E009", "text、path、items 必须且只能提供一个")
    fmt = str(params.get("format") or "auto")
    if fmt not in {"auto", "json", "markdown"}:
        raise PspError("PSP-E009", "format 只能是 auto、json 或 markdown")
    if items is not None:
        if not isinstance(items, list):
            raise PspError("PSP-E009", "items 必须是数组")
        return "", "items", []
    artifacts = []
    if raw_path is not None:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise PspError("PSP-E009", "path 不能为空")
        path = Path(raw_path.strip()).expanduser()
        if ".." in path.parts:
            raise PspError("PSP-E005", "拒绝目录穿越")
        if path.suffix.lower() in DB_SUFFIXES:
            raise PspError("PSP-E010", "本插件不读取聊天数据库，只接受已经导出的 JSON 或 Markdown")
        if not path.is_absolute():
            path = workspace / path
        path = path.resolve()
        if path.suffix.lower() in DB_SUFFIXES:
            raise PspError("PSP-E010", "本插件不读取聊天数据库，只接受已经导出的 JSON 或 Markdown")
        if not path.is_file():
            raise PspError("PSP-E010", "导入文件不存在或不是普通文件")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise PspError("PSP-E011", "导入文件超过体积上限")
        blob = path.read_bytes()
        if blob.startswith(b"SQLite format 3"):
            raise PspError("PSP-E010", "本插件不读取聊天数据库，只接受已经导出的 JSON 或 Markdown")
        try:
            text = blob.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise PspError("PSP-E010", "导入文件不是 UTF-8 文本") from exc
        artifacts.append({"role": "input", "path": str(path)})
        if fmt == "auto":
            fmt = "json" if path.suffix.lower() == ".json" else "markdown"
    if not isinstance(text, str) or not text.strip():
        raise PspError("PSP-E009", "导入内容不能为空")
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise PspError("PSP-E011", "导入文本超过体积上限")
    if text.lstrip().startswith("SQLite format 3"):
        raise PspError("PSP-E010", "本插件不读取聊天数据库，只接受已经导出的 JSON 或 Markdown")
    if fmt == "auto":
        stripped = text.lstrip()
        fmt = "json" if stripped.startswith(("{", "[")) else "markdown"
    return text, fmt, artifacts


def _rows_from_text(text: str, fmt: str) -> list:
    if fmt == "json":
        return parse_json_payload(text)
    if fmt == "markdown":
        return parse_markdown(text)
    raise PspError("PSP-E009", "format 只能是 auto、json 或 markdown")


def ingest_messages(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    text, fmt, artifacts = _read_export(workspace, params)
    if fmt == "items":
        rows = params["items"]
        chosen = "items"
    else:
        rows = _rows_from_text(text, fmt)
        chosen = fmt
    if len(rows) > MAX_MESSAGES:
        raise PspError("PSP-E011", f"单次导入超过 {MAX_MESSAGES} 条")
    store = load_store(workspace)
    index = {item["id"]: item for item in store["messages"]}
    inserted = updated = skipped = weak = redacted = 0
    ids = []
    for row in rows:
        call_tick(tick)
        record, hits = message_from_item(row)
        redacted += hits
        ids.append(record["id"])
        if record["weak_identity"]:
            weak += 1
        current = index.get(record["id"])
        if current is None:
            if len(store["messages"]) >= MAX_MESSAGES:
                raise PspError("PSP-E011", f"本地索引超过 {MAX_MESSAGES} 条")
            store["messages"].append(record)
            index[record["id"]] = record
            inserted += 1
            continue
        if current["content_hash"] == record["content_hash"]:
            skipped += 1
            continue
        current.update(record)
        updated += 1
    save_store(workspace, store)
    warnings = ["只读取调用方已经导出的本地文本，不连接聊天软件，不打开数据库"]
    if not rows:
        warnings.append("没有解析到消息")
    if weak:
        warnings.append(f"{weak} 条没有显式 id，使用了内容哈希作为临时身份")
    if redacted:
        warnings.append(f"已遮蔽 {redacted} 处手机号或邮箱")
    return {
        "data": {
            "inserted": inserted,
            "updated": updated,
            "skipped": skipped,
            "count": len(rows),
            "format": chosen,
            "ids": ids,
            "weak_identity": weak,
            "redacted": redacted,
        },
        "warnings": warnings,
        "artifacts": artifacts,
        "summary": f"inserted={inserted} updated={updated} skipped={skipped}",
    }


def _select(store: dict, params: dict) -> tuple[list[dict], str, str]:
    chat = as_str(params.get("chat"), "chat", required=False, limit=120)
    period = params.get("period")
    anchor = params.get("anchor")
    if period in (None, "") and anchor in (None, ""):
        rows = [item for item in store["messages"] if not chat or item["chat"] == chat]
        return rows, "", ""
    if period in (None, "") or anchor in (None, ""):
        raise PspError("PSP-E009", "period 和 anchor 需要一起提供")
    period = as_str(period, "period", limit=8)
    if period not in {"day", "week"}:
        raise PspError("PSP-E009", "period 只能是 day 或 week")
    start, end = _window(period, as_str(anchor, "anchor", limit=40))
    rows = []
    for item in store["messages"]:
        if chat and item["chat"] != chat:
            continue
        if _in_window(item["sent_at"], start, end):
            rows.append(item)
    return rows, period, start.isoformat()


def _window(period: str, anchor: str) -> tuple[date, date]:
    day = parse_day(anchor)
    if period == "day":
        return day, day
    start = day - timedelta(days=day.weekday())
    return start, start + timedelta(days=6)


def _in_window(sent_at: str, start: date, end: date) -> bool:
    if not sent_at or len(sent_at) < 10:
        return False
    try:
        day = datetime.strptime(sent_at[:10], "%Y-%m-%d").date()
    except ValueError:
        return False
    return start <= day <= end


def _cluster(messages: list[dict]) -> list[dict]:
    clusters: list[dict] = []
    for message in messages:
        toks = content_tokens(message["text"] + " " + message.get("title", ""))
        unique = set(toks)
        best = None
        best_score = 0
        for cluster in clusters:
            score = len(unique & cluster["tokens"])
            if score > best_score:
                best = cluster
                best_score = score
        if best is not None and best_score >= 2:
            best["ids"].append(message["id"])
            best["tokens"].update(unique)
            best["messages"].append(message)
        else:
            clusters.append({
                "ids": [message["id"]],
                "tokens": set(unique),
                "messages": [message],
            })
    topics = []
    for cluster in clusters:
        counts: Counter[str] = Counter()
        for message in cluster["messages"]:
            counts.update(set(content_tokens(message["text"] + " " + message.get("title", ""))))
        if counts:
            label = sorted(counts, key=lambda token: (-counts[token], -len(token), token))[0]
        else:
            label = "未命名话题"
        topics.append({"label": label, "count": len(cluster["ids"]), "message_ids": list(cluster["ids"])})
    return topics


def _score(message: dict, cluster_size: int) -> float:
    score = 0.0
    if is_decision(message):
        score += 5
    if is_action(message):
        score += 4
    if message["links"]:
        score += 3
    if message["kind"] == "article":
        score += 2
    if cluster_size >= 3:
        score += 2
    score += min(len(message["text"]) / 100.0, 1.5)
    return round(score, 4)


def build_view(messages: list[dict], *, highlight_limit: int) -> dict:
    topics = _cluster(messages)
    size_by_id = {}
    for topic in topics:
        for message_id in topic["message_ids"]:
            size_by_id[message_id] = topic["count"]
    actions = []
    decisions = []
    deadlines = []
    links = []
    seen_links = set()
    highlights = []
    for message in messages:
        if is_action(message):
            actions.append({
                "message_id": message["id"],
                "owner": message["sender"],
                "text": clip(message["text"]),
                "due": deadline_of(message),
                "chat": message["chat"],
            })
        if is_decision(message):
            decisions.append({
                "message_id": message["id"],
                "owner": message["sender"],
                "text": clip(message["text"]),
                "chat": message["chat"],
            })
        due = deadline_of(message)
        if due:
            deadlines.append({
                "message_id": message["id"],
                "due": due,
                "text": clip(message["text"]),
                "chat": message["chat"],
            })
        for url in message["links"]:
            if url in seen_links:
                continue
            seen_links.add(url)
            links.append({"url": url, "message_id": message["id"], "chat": message["chat"]})
        highlights.append({
            "message_id": message["id"],
            "chat": message["chat"],
            "sender": message["sender"],
            "text": clip(message["text"]),
            "score": _score(message, size_by_id.get(message["id"], 1)),
            "kind": message["kind"],
        })
    highlights.sort(key=lambda item: (-item["score"], item["message_id"]))
    return {
        "messages": len(messages),
        "topics": topics,
        "actions": actions,
        "decisions": decisions,
        "deadlines": deadlines,
        "links": links,
        "highlights": highlights[:highlight_limit],
    }


def _highlight_limit(params: dict) -> int:
    if params.get("highlight_limit") is None:
        return 8
    return as_int(params.get("highlight_limit"), "highlight_limit", 1, 50)


def build_digest(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    store = load_store(workspace)
    if not store["messages"] and not (workspace / "store.json").exists():
        raise PspError("PSP-E010", "还没有导入消息")
    selected, period, anchor = _select(store, params)
    for _message in selected:
        call_tick(tick)
    view = build_view(selected, highlight_limit=_highlight_limit(params))
    view["period"] = period
    view["anchor"] = anchor
    payload = {"generator": GENERATOR, "built_at": now(), "digest": view}
    path = workspace / "last-digest.json"
    _assert_owned(path)
    _dump(path, payload)
    warnings = ["聚类和抽取使用本地规则，不是模型判断"]
    if not selected:
        warnings.append("当前筛选下没有消息")
    undated = sum(1 for item in store["messages"] if not item["sent_at"])
    if period and undated:
        warnings.append(f"{undated} 条没有日期，未进入日或周窗口")
    return {
        "data": view,
        "warnings": warnings,
        "summary": f"messages={view['messages']} topics={len(view['topics'])} actions={len(view['actions'])}",
    }


def _cards(view: dict, *, title: str, period: str, anchor: str, start: str, end: str) -> dict:
    cards = []
    for item in view["highlights"]:
        cards.append({
            "type": "highlight",
            "title": "要点 / Highlight",
            "body": item["text"],
            "score": item["score"],
            "message_id": item["message_id"],
            "chat": item["chat"],
        })
    for item in view["actions"]:
        cards.append({
            "type": "action",
            "title": "待办 / Action",
            "body": item["text"],
            "owner": item["owner"],
            "due": item["due"],
            "message_id": item["message_id"],
        })
    for item in view["decisions"]:
        cards.append({
            "type": "decision",
            "title": "决定 / Decision",
            "body": item["text"],
            "owner": item["owner"],
            "message_id": item["message_id"],
        })
    for item in view["deadlines"]:
        cards.append({
            "type": "deadline",
            "title": "截止 / Deadline",
            "body": item["text"],
            "due": item["due"],
            "message_id": item["message_id"],
        })
    for item in view["links"]:
        cards.append({
            "type": "link",
            "title": "链接 / Link",
            "url": item["url"],
            "message_id": item["message_id"],
        })
    for item in view["topics"][:6]:
        cards.append({
            "type": "topic",
            "title": item["label"],
            "body": f"{item['count']} 条",
            "count": item["count"],
            "message_ids": item["message_ids"],
        })
    return {
        "kind": "linius.ui.digest-cards",
        "generator": GENERATOR,
        "schema": "psp.wechat.cards/1",
        "period": period,
        "anchor": anchor,
        "title": title,
        "window": {"start": start, "end": end},
        "stats": {
            "messages": view["messages"],
            "topics": len(view["topics"]),
            "actions": len(view["actions"]),
            "decisions": len(view["decisions"]),
            "links": len(view["links"]),
        },
        "cards": cards,
    }


def _markdown(view: dict, cards: dict) -> str:
    lines = [
        f"<!-- generator: {GENERATOR} -->",
        "",
        f"# {cards['title']}",
        "",
        f"- period: {cards['period']}",
        f"- anchor: {cards['anchor']}",
        f"- window: {cards['window']['start']} .. {cards['window']['end']}",
        f"- messages: {view['messages']}",
        "",
        "## 要点 / Highlights",
        "",
    ]
    if view["highlights"]:
        lines.extend(f"- ({item['score']}) {item['text']}" for item in view["highlights"])
    else:
        lines.append("- （无）")
    lines.extend(["", "## 决定 / Decisions", ""])
    if view["decisions"]:
        lines.extend(f"- {item['text']}" for item in view["decisions"])
    else:
        lines.append("- （无）")
    lines.extend(["", "## 待办 / Actions", ""])
    if view["actions"]:
        for item in view["actions"]:
            due = f" （{item['due']}）" if item["due"] else ""
            owner = item["owner"] or "未署名"
            lines.append(f"- {owner}: {item['text']}{due}")
    else:
        lines.append("- （无）")
    lines.extend(["", "## 截止日期 / Deadlines", ""])
    if view["deadlines"]:
        lines.extend(f"- {item['due']}: {item['text']}" for item in view["deadlines"])
    else:
        lines.append("- （无）")
    lines.extend(["", "## 链接 / Links", ""])
    if view["links"]:
        lines.extend(f"- {item['url']}" for item in view["links"])
    else:
        lines.append("- （无）")
    lines.extend(["", "## 话题 / Topics", ""])
    if view["topics"]:
        lines.extend(f"- {item['label']} ({item['count']})" for item in view["topics"])
    else:
        lines.append("- （无）")
    lines.append("")
    return "\n".join(lines)


def export_digest(workspace: Path, params: dict, tick=None) -> dict:
    call_tick(tick)
    store = load_store(workspace)
    if not (workspace / "store.json").exists():
        raise PspError("PSP-E010", "还没有导入消息")
    period = as_str(params.get("period") or "day", "period", limit=8)
    if period not in {"day", "week"}:
        raise PspError("PSP-E009", "period 只能是 day 或 week")
    chat = as_str(params.get("chat"), "chat", required=False, limit=120)
    pool = [item for item in store["messages"] if not chat or item["chat"] == chat]
    anchor = params.get("anchor")
    if anchor in (None, ""):
        dated = sorted({item["sent_at"][:10] for item in pool if _in_window(item["sent_at"], date.min, date.max)})
        anchor = dated[-1] if dated else datetime.now(timezone.utc).strftime("%Y-%m-%d")
    else:
        anchor = as_str(anchor, "anchor", limit=40)
    start, end = _window(period, anchor)
    selected = [item for item in pool if _in_window(item["sent_at"], start, end)]
    for _message in selected:
        call_tick(tick)
    view = build_view(selected, highlight_limit=_highlight_limit(params))
    title_period = "日报 / Daily digest" if period == "day" else "周报 / Weekly digest"
    title = f"{anchor} {title_period}"
    cards = _cards(view, title=title, period=period, anchor=anchor, start=start.isoformat(), end=end.isoformat())
    markdown = _markdown(view, cards)
    slug = f"{period}-{anchor}"
    if chat:
        slug += "-" + hashlib.sha256(chat.encode("utf-8")).hexdigest()[:8]
    folder = workspace / "digests"
    folder.mkdir(parents=True, exist_ok=True)
    md_path = folder / f"{slug}.md"
    json_path = folder / f"{slug}.json"
    _assert_owned(md_path)
    _assert_owned(json_path)
    md_path.write_text(markdown, encoding="utf-8")
    _dump(json_path, cards)
    warnings = ["摘要来自本地导出，插件没有访问聊天服务器"]
    if not selected:
        warnings.append("这个窗口里没有消息")
    undated = sum(1 for item in pool if not item["sent_at"])
    if undated:
        warnings.append(f"{undated} 条没有日期，未进入窗口")
    return {
        "data": {
            "period": period,
            "anchor": anchor,
            "window": {"start": start.isoformat(), "end": end.isoformat()},
            "files": [f"digests/{slug}.md", f"digests/{slug}.json"],
            "markdown": markdown,
            "cards": cards,
            "messages": view["messages"],
            "topics": view["topics"],
            "actions": view["actions"],
            "decisions": view["decisions"],
            "deadlines": view["deadlines"],
            "links": view["links"],
            "highlights": view["highlights"],
        },
        "warnings": warnings,
        "summary": f"period={period} anchor={anchor} messages={view['messages']}",
    }
