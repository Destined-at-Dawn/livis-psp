# -*- coding: utf-8 -*-
"""x-bookmark-notes 的验收用例。不连接 X，不使用凭据。"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

from psp.errors import PspError

PLUGIN = Path(__file__).resolve().parents[1]
ROOT = PLUGIN.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(PLUGIN))


def load():
    spec = importlib.util.spec_from_file_location("xbookmark_caps", PLUGIN / "capabilities.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class XBookmarkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "收藏 目录"
        self.notes = self.workspace / "笔记 目录"
        self.workspace.mkdir()
        self.mod = load()
        self.ctx = {"root": Path(self.tmp.name), "cancelled": lambda: False}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def call(self, capability: str, **params):
        params.setdefault("workspace", str(self.workspace))
        return self.mod.handle(capability, params, self.ctx)

    def test_ingest_json_csv_html_text_and_dedup(self) -> None:
        first = self.call("xbookmarks.ingest", items=[{
            "tweet_id": "1001",
            "author": "ada",
            "url": "https://twitter.com/ada/status/1001",
            "text": "今天读了 Rust 编译器",
            "created_at": "2026-12-01T00:00:00Z",
            "media": ["https://cdn.example.com/a.png"],
        }])
        self.assertEqual(first["data"]["inserted"], 1)
        second = self.call("xbookmarks.ingest", items=[{
            "id": "1001",
            "author": "ada",
            "text": "今天读了 Rust 编译器",
            "created_at": "2026-12-01T00:00:00Z",
            "media": ["https://cdn.example.com/a.png"],
            "url": "https://x.com/ada/status/1001",
        }])
        self.assertEqual(second["data"]["skipped"], 1)
        changed = self.call("xbookmarks.ingest", items=[{
            "tweet_id": "1001",
            "author": "ada",
            "text": "今天读了 Rust 编译器和所有权",
            "created_at": "2026-12-01T00:00:00Z",
        }])
        self.assertEqual(changed["data"]["updated"], 1)
        csv_text = 'tweet_id,url,author,text,created_at,tags,media\n7,https://x.com/ann/status/7,ann,"hello, world",2026-12-02T00:00:00Z,news,https://cdn.example.com/b.png\n'
        csv_file = self.workspace / "导出.csv"
        csv_file.write_text(csv_text, encoding="utf-8")
        csv_result = self.call("xbookmarks.ingest", path=str(csv_file), format="csv")
        self.assertEqual(csv_result["data"]["inserted"], 1)
        html = (
            '<article><a href="https://x.com/lin/status/42">post</a>'
            "<p>这是一条关于教程的笔记，how to 入门。</p></article>"
        )
        html_result = self.call("xbookmarks.ingest", text=html, format="html")
        self.assertEqual(html_result["data"]["inserted"], 1)
        pasted = self.call("xbookmarks.ingest", text=(
            "https://x.com/bo/status/9\nauthor: bo\n一条中文收藏\n"
        ), format="text")
        self.assertEqual(pasted["data"]["inserted"], 1)
        empty = self.call("xbookmarks.ingest", items=[])
        self.assertEqual(empty["data"]["count"], 0)
        self.assertTrue(any("没有解析" in item for item in empty["warnings"]))

    def test_classify_render_and_digest(self) -> None:
        self.call("xbookmarks.ingest", items=[
            {"tweet_id": "1001", "author": "ada", "text": "今天读了 Rust 编译器 ```code```",
             "created_at": "2026-12-01T00:00:00Z", "url": "https://x.com/ada/status/1001"},
            {"tweet_id": "42", "author": "lin", "text": "这是一条关于教程的笔记，how to 入门。",
             "created_at": "2026-12-01T03:00:00Z", "url": "https://x.com/lin/status/42"},
            {"tweet_id": "8", "author": "bo", "text": "see https://example.com/spec",
             "created_at": "2026-12-03T00:00:00Z", "url": "https://x.com/bo/status/8"},
            {"tweet_id": "3", "author": "cy", "text": "1/ 这是一个线程",
             "created_at": "2026-12-01T08:00:00Z", "url": "https://x.com/cy/status/3"},
        ])
        classified = self.call("xbookmarks.classify", save_rules=True, rules=[
            {"category": "编译器", "keywords": ["rust", "编译"], "tags": ["lang"]},
        ])
        by_id = {item["tweet_id"]: item for item in classified["data"]["items"]}
        self.assertEqual(by_id["1001"]["category"], "编译器")
        self.assertIn("lang", by_id["1001"]["tags"])
        self.assertIn("code", by_id["1001"]["kinds"])
        self.assertEqual(by_id["42"]["category"], "教程")
        self.assertIn("tutorial", by_id["42"]["kinds"])
        self.assertIn("link", by_id["8"]["kinds"])
        self.assertIn("thread", by_id["3"]["kinds"])
        self.call("xbookmarks.ingest", items=[{
            "tweet_id": "2002", "author": "ed", "text": "plain rust note",
            "created_at": "2026-12-08T00:00:00Z", "url": "https://x.com/ed/status/2002",
        }])
        remembered = self.call("xbookmarks.classify", tweet_ids=["2002"])
        self.assertEqual(remembered["data"]["items"][0]["category"], "编译器")
        rendered = self.call("xbookmarks.note.render", notes_dir=str(self.notes), tweet_ids=["1001"])
        self.assertEqual(rendered["data"]["written"], 1)
        note = (self.notes / "1001.md").read_text(encoding="utf-8")
        for key in ("author:", "url:", "created_at:", "tags:", "category:", "media:"):
            self.assertIn(key, note)
        self.assertIn("org.linius.x-bookmark-notes", note)
        again = self.call("xbookmarks.note.render", notes_dir=str(self.notes), tweet_ids=["1001"])
        self.assertEqual(again["data"]["skipped"], 1)
        self.call("xbookmarks.ingest", items=[{
            "tweet_id": "1001", "author": "ada", "text": "更新后的 Rust 笔记 ```code```",
            "created_at": "2026-12-01T00:00:00Z", "url": "https://x.com/ada/status/1001",
        }])
        self.call("xbookmarks.classify", tweet_ids=["1001"])
        updated = self.call("xbookmarks.note.render", notes_dir=str(self.notes), tweet_ids=["1001"])
        self.assertEqual(updated["data"]["updated"], 1)
        foreign = self.notes / "5.md"
        foreign.write_text("用户自己的笔记\n", encoding="utf-8")
        self.call("xbookmarks.ingest", items=[{
            "tweet_id": "5", "author": "me", "text": "不要覆盖",
            "url": "https://x.com/me/status/5", "created_at": "2026-12-01T00:00:00Z",
        }])
        with self.assertRaises(PspError) as clash:
            self.call("xbookmarks.note.render", notes_dir=str(self.notes), tweet_ids=["5"])
        self.assertEqual(clash.exception.code, "PSP-E009")
        self.assertIn("用户自己的笔记", foreign.read_text(encoding="utf-8"))
        digest = self.call(
            "xbookmarks.digest", period="day", anchor="2026-12-01", notes_dir=str(self.notes),
        )
        self.assertGreaterEqual(digest["data"]["count"], 1)
        self.assertTrue((self.notes / "digests" / "2026-12-01.md").is_file())
        self.assertTrue((self.notes / "moc.md").is_file())
        self.assertIn("编译器", (self.notes / "moc.md").read_text(encoding="utf-8"))
        again_digest = self.call(
            "xbookmarks.digest", period="day", anchor="2026-12-01", notes_dir=str(self.notes),
        )
        self.assertEqual(again_digest["data"]["digest_state"], "skipped")
        empty_window = self.call(
            "xbookmarks.digest", period="day", anchor="2020-01-01", notes_dir=str(self.notes),
        )
        self.assertEqual(empty_window["data"]["count"], 0)

    def test_errors_and_boundaries(self) -> None:
        with self.assertRaises(PspError) as bad_json:
            self.call("xbookmarks.ingest", text="{not json", format="json")
        self.assertEqual(bad_json.exception.code, "PSP-E010")
        with self.assertRaises(PspError) as creds:
            self.call("xbookmarks.ingest", items=[], token="nope")
        self.assertEqual(creds.exception.code, "PSP-E009")
        self.assertIn("凭据", creds.exception.message)
        with self.assertRaises(PspError) as traversal:
            self.call("xbookmarks.ingest", path="../secret.json")
        self.assertEqual(traversal.exception.code, "PSP-E005")
        with self.assertRaises(PspError) as regex:
            self.call("xbookmarks.classify", rules=[{"category": "坏", "pattern": "["}])
        self.assertEqual(regex.exception.code, "PSP-E009")
        cancelled = {"root": Path(self.tmp.name), "cancelled": lambda: True}
        with self.assertRaises(PspError) as stopped:
            self.mod.handle("xbookmarks.classify", {"workspace": str(self.workspace)}, cancelled)
        self.assertEqual(stopped.exception.code, "PSP-E008")
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertFalse(manifest["permissions"]["network"])
        self.assertTrue(all(row["mode"] == "reference-only" for row in manifest["provenance"]))
        self.assertEqual(len(manifest["provenance"]), 3)


if __name__ == "__main__":
    unittest.main()
