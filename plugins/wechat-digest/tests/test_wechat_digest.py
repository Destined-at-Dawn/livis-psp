# -*- coding: utf-8 -*-
"""wechat-digest 的验收用例。不读取数据库，不联网。"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from psp.errors import PspError

PLUGIN = Path(__file__).resolve().parents[1]
ROOT = PLUGIN.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(PLUGIN))

MARKDOWN = """# chat: 项目群

## 2026-12-13

- 09:00 张三: 请周五前交周报 https://example.com/a
- 09:05 李四: 我们决定采用方案 B

# article: 深度文章标题

- author: 作者
- url: https://example.com/p
- published_at: 2026-12-01

正文第一段提到远程办公。
"""


def load():
    spec = importlib.util.spec_from_file_location("wechat_caps", PLUGIN / "capabilities.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WechatDigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "聊天 目录"
        self.workspace.mkdir()
        self.mod = load()
        self.ctx = {"root": Path(self.tmp.name), "cancelled": lambda: False}
        self._message_limit = self.mod.digest.MAX_MESSAGES
        self._text_limit = self.mod.digest.MAX_TEXT

    def tearDown(self) -> None:
        self.mod.digest.MAX_MESSAGES = self._message_limit
        self.mod.digest.MAX_TEXT = self._text_limit
        self.tmp.cleanup()

    def call(self, capability: str, **params):
        params.setdefault("workspace", str(self.workspace))
        return self.mod.handle(capability, params, self.ctx)

    def test_cluster_actions_and_cards(self) -> None:
        ingested = self.call("wechat.ingest-messages", items=[
            {
                "id": "m1",
                "chat": "项目群",
                "sender": "张三",
                "sent_at": "2026-12-13T09:00:00",
                "text": "请周五前交远程办公周报 https://example.com/a",
            },
            {
                "id": "m2",
                "chat": "项目群",
                "sender": "李四",
                "sent_at": "2026-12-13T09:05:00",
                "text": "我们决定采用远程办公方案 B",
            },
            {
                "id": "m3",
                "chat": "项目群",
                "sender": "王五",
                "sent_at": "2026-12-13T09:10:00",
                "text": "远程办公制度要更新，截止 2026-12-20",
            },
            {
                "id": "m4",
                "chat": "项目群",
                "sender": "赵六",
                "sent_at": "2026-12-13T12:00:00",
                "text": "午饭吃什么",
            },
            {
                "id": "m5",
                "chat": "项目群",
                "sender": "钱七",
                "sent_at": "2026-12-13T13:00:00",
                "text": "方案已定",
                "kind": "decision",
            },
        ])
        self.assertEqual(ingested["data"]["inserted"], 5)
        again = self.call("wechat.ingest-messages", items=[{
            "id": "m4",
            "chat": "项目群",
            "sender": "赵六",
            "sent_at": "2026-12-13T12:00:00",
            "text": "午饭吃什么",
        }])
        self.assertEqual(again["data"]["skipped"], 1)
        changed = self.call("wechat.ingest-messages", items=[{
            "id": "m4",
            "chat": "项目群",
            "sender": "赵六",
            "sent_at": "2026-12-13T12:00:00",
            "text": "午饭改吃面",
        }])
        self.assertEqual(changed["data"]["updated"], 1)

        built = self.call("wechat.build-digest")
        remote = [
            set(topic["message_ids"])
            for topic in built["data"]["topics"]
            if {"m1", "m2", "m3"} <= set(topic["message_ids"])
        ]
        self.assertEqual(len(remote), 1, built["data"]["topics"])
        self.assertTrue(any(item["message_id"] == "m1" and item["owner"] == "张三" for item in built["data"]["actions"]))
        self.assertTrue(any("方案 B" in item["text"] for item in built["data"]["decisions"]))
        self.assertTrue(any(item["text"] == "方案已定" or "方案已定" in item["text"] for item in built["data"]["decisions"]))
        self.assertTrue(any(item["due"] == "2026-12-20" for item in built["data"]["deadlines"]))
        self.assertTrue(any(item["due"] == "周五" for item in built["data"]["deadlines"]))
        self.assertEqual(built["data"]["links"][0]["url"], "https://example.com/a")
        self.assertEqual(built["data"]["highlights"][0]["message_id"], "m1")

        exported = self.call("wechat.export-digest", period="day", anchor="2026-12-13")
        self.assertEqual(exported["data"]["cards"]["kind"], "linius.ui.digest-cards")
        self.assertEqual(exported["data"]["messages"], 5)
        self.assertIn("方案 B", exported["data"]["markdown"])
        self.assertIn("https://example.com/a", exported["data"]["markdown"])
        card_types = {card["type"] for card in exported["data"]["cards"]["cards"]}
        self.assertTrue({"highlight", "action", "decision", "deadline", "link", "topic"} <= card_types)
        md_path = self.workspace / "digests" / "day-2026-12-13.md"
        self.assertEqual(md_path.read_text(encoding="utf-8"), exported["data"]["markdown"])
        cards = json.loads((self.workspace / "digests" / "day-2026-12-13.json").read_text(encoding="utf-8"))
        self.assertEqual(cards["stats"]["decisions"], 2)

    def test_markdown_week_window_and_redaction(self) -> None:
        export = Path(self.tmp.name) / "导出 一.md"
        export.write_text(MARKDOWN, encoding="utf-8")
        first = self.call("wechat.ingest-messages", path=str(export))
        self.assertEqual(first["data"]["inserted"], 3)
        self.assertEqual(first["data"]["format"], "markdown")
        second = self.call("wechat.ingest-messages", path=str(export))
        self.assertEqual(second["data"]["skipped"], 3)
        store = json.loads((self.workspace / "store.json").read_text(encoding="utf-8"))
        kinds = {item["kind"] for item in store["messages"]}
        self.assertIn("article", kinds)
        self.assertTrue(any(item["title"] == "深度文章标题" for item in store["messages"]))

        anchor = date(2026, 12, 13)
        self.assertEqual(anchor.weekday(), 6)
        start = anchor - timedelta(days=anchor.weekday())
        outside_before = (start - timedelta(days=1)).isoformat()
        outside_after = (anchor + timedelta(days=1)).isoformat()
        self.call("wechat.ingest-messages", items=[
            {"id": "mon", "chat": "项目群", "sender": "甲", "text": "周一同步远程办公", "sent_at": start.isoformat()},
            {"id": "sun", "chat": "项目群", "sender": "乙", "text": "周日收尾", "sent_at": anchor.isoformat()},
            {"id": "before", "chat": "项目群", "sender": "丙", "text": "上周日", "sent_at": outside_before},
            {"id": "after", "chat": "项目群", "sender": "丁", "text": "下周一", "sent_at": outside_after},
            {"id": "undated", "chat": "项目群", "sender": "戊", "text": "没有日期"},
        ])
        week = self.call("wechat.export-digest", period="week", anchor=anchor.isoformat())
        ids = {item["message_id"] for item in week["data"]["highlights"]}
        self.assertIn("mon", ids)
        self.assertIn("sun", ids)
        self.assertNotIn("before", ids)
        self.assertNotIn("after", ids)
        self.assertNotIn("undated", ids)
        self.assertEqual(week["data"]["window"]["start"], start.isoformat())
        self.assertEqual(week["data"]["window"]["end"], anchor.isoformat())
        day = self.call("wechat.export-digest", period="day", anchor=anchor.isoformat(), chat="没有的群")
        self.assertEqual(day["data"]["messages"], 0)

        private = self.call("wechat.ingest-messages", items=[{
            "id": "pii",
            "sender": "13812345678",
            "text": "请联系 ada@example.com 或 13900001111",
            "sent_at": "2026-12-13T08:00:00",
        }])
        self.assertGreaterEqual(private["data"]["redacted"], 1)
        stored = json.loads((self.workspace / "store.json").read_text(encoding="utf-8"))
        secret = next(item for item in stored["messages"] if item["id"] == "pii")
        blob = json.dumps(secret, ensure_ascii=False)
        self.assertNotIn("13812345678", blob)
        self.assertNotIn("13900001111", blob)
        self.assertNotIn("ada@example.com", blob)
        self.assertIn("<phone>", secret["sender"])
        self.assertIn("<phone>", secret["text"])
        self.assertIn("<email>", secret["text"])

    def test_rejects_database_secrets_and_edges(self) -> None:
        database = self.workspace / "EnMicroMsg.sqlite"
        database.write_text("[]", encoding="utf-8")
        with self.assertRaises(PspError) as sqlite:
            self.call("wechat.ingest-messages", path=str(database))
        self.assertEqual(sqlite.exception.code, "PSP-E010")
        disguised = self.workspace / "notes.md"
        disguised.write_bytes(b"SQLite format 3\x00not really")
        with self.assertRaises(PspError) as header:
            self.call("wechat.ingest-messages", path=str(disguised))
        self.assertEqual(header.exception.code, "PSP-E010")
        with self.assertRaises(PspError) as creds:
            self.call("wechat.ingest-messages", items=[{"text": "hi", "token": "abc"}])
        self.assertEqual(creds.exception.code, "PSP-E009")
        self.assertFalse((self.workspace / "store.json").exists())
        with self.assertRaises(PspError) as both:
            self.call("wechat.ingest-messages", text="[]", items=[])
        self.assertEqual(both.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as bad_json:
            self.call("wechat.ingest-messages", text="{nope", format="json")
        self.assertEqual(bad_json.exception.code, "PSP-E010")
        with self.assertRaises(PspError) as traversal:
            self.call("wechat.ingest-messages", path="../secret.json")
        self.assertEqual(traversal.exception.code, "PSP-E005")
        with self.assertRaises(PspError) as broken:
            bad = self.workspace / "bad.md"
            bad.write_bytes(b"\xff\xfe")
            self.call("wechat.ingest-messages", path=str(bad))
        self.assertEqual(broken.exception.code, "PSP-E010")
        empty = self.call("wechat.ingest-messages", items=[])
        self.assertEqual(empty["data"]["inserted"], 0)
        self.assertTrue(any("没有解析到消息" in item for item in empty["warnings"]))
        blank = self.call("wechat.export-digest", period="day", anchor="2026-12-13")
        self.assertEqual(blank["data"]["messages"], 0)
        self.assertIn("（无）", blank["data"]["markdown"])
        with self.assertRaises(PspError) as missing_store:
            self.call("wechat.build-digest", workspace=str(self.workspace / "empty-box"))
        self.assertEqual(missing_store.exception.code, "PSP-E010")
        with self.assertRaises(PspError) as bad_period:
            self.call("wechat.export-digest", period="month", anchor="2026-12-13")
        self.assertEqual(bad_period.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as bad_anchor:
            self.call("wechat.export-digest", period="day", anchor="13/12/2026")
        self.assertEqual(bad_anchor.exception.code, "PSP-E009")
        planted = self.workspace / "digests"
        planted.mkdir(exist_ok=True)
        target = planted / "day-2026-12-01.md"
        target.write_text("foreign", encoding="utf-8")
        with self.assertRaises(PspError) as owned:
            self.call("wechat.export-digest", period="day", anchor="2026-12-01")
        self.assertEqual(owned.exception.code, "PSP-E009")
        self.assertEqual(target.read_text(encoding="utf-8"), "foreign")

        self.mod.digest.MAX_MESSAGES = 2
        with self.assertRaises(PspError) as limited:
            self.call("wechat.ingest-messages", items=[
                {"id": "a", "text": "一"},
                {"id": "b", "text": "二"},
                {"id": "c", "text": "三"},
            ])
        self.assertEqual(limited.exception.code, "PSP-E011")
        self.mod.digest.MAX_MESSAGES = 2000
        self.mod.digest.MAX_TEXT = 4
        with self.assertRaises(PspError) as long_text:
            self.call("wechat.ingest-messages", items=[{"id": "long", "text": "12345"}])
        self.assertEqual(long_text.exception.code, "PSP-E011")

        with self.assertRaises(PspError) as stopped:
            self.mod.handle(
                "wechat.build-digest",
                {"workspace": str(self.workspace)},
                {"cancelled": lambda: True, "root": Path(self.tmp.name)},
            )
        self.assertEqual(stopped.exception.code, "PSP-E008")
        with self.assertRaises(PspError) as timeout:
            self.mod.handle(
                "wechat.export-digest",
                {"workspace": str(self.workspace), "period": "day", "anchor": "2026-12-13"},
                {"cancelled": lambda: False, "deadline": 0, "root": Path(self.tmp.name)},
            )
        self.assertEqual(timeout.exception.code, "PSP-E007")
        with self.assertRaises(PspError) as unknown:
            self.call("wechat.missing")
        self.assertEqual(unknown.exception.code, "PSP-E015")
        with self.assertRaises(PspError) as bad_params:
            self.mod.handle("wechat.build-digest", [], self.ctx)
        self.assertEqual(bad_params.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as root:
            self.call("wechat.ingest-messages", items=[], workspace="/")
        self.assertEqual(root.exception.code, "PSP-E005")

    def test_manifest_contract(self) -> None:
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "org.linius.wechat-digest")
        self.assertEqual(manifest["author"]["name"], "Linius PSP Contributors")
        self.assertEqual(manifest["source"]["license"], "MIT")
        self.assertEqual(manifest["platform"], ["windows", "macos", "linux"])
        self.assertFalse(manifest["permissions"]["network"])
        self.assertEqual(
            [item["name"] for item in manifest["capabilities"]],
            ["wechat.ingest-messages", "wechat.build-digest", "wechat.export-digest"],
        )


if __name__ == "__main__":
    unittest.main()
