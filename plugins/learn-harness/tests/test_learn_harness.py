# -*- coding: utf-8 -*-
"""learn-harness 的验收用例。直接调用 handle，不经过宿主注册表。"""
from __future__ import annotations

import importlib.util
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
    spec = importlib.util.spec_from_file_location("learn_harness_caps", PLUGIN / "capabilities.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LearnHarnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "工作 区"
        self.workspace.mkdir()
        self.mod = load()
        self.ctx = {"root": Path(self.tmp.name), "cancelled": lambda: False}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def call(self, capability: str, **params):
        params.setdefault("workspace", str(self.workspace))
        return self.mod.handle(capability, params, self.ctx)

    def test_diagnose_chinese_and_english_signals(self) -> None:
        response = self.call(
            "learn.diagnose", topic="二分查找", mastery=40,
            signals=[{"skill": "边界", "score": 0.2}, {"skill": "复杂度", "score": 0.9}],
            goals=["能手写"],
        )
        data = response["data"]
        self.assertEqual(response["engine"], "coach")
        self.assertEqual(data["band"], "developing")
        self.assertTrue(data["dimensions"]["heuristic"])
        self.assertEqual(data["weak_points"][0]["skill"], "边界")
        english = self.call("learn.diagnose", topic="binary search", mastery=0.9)
        self.assertEqual(english["data"]["band"], "advanced")

    def test_plan_default_and_dag_and_cycle(self) -> None:
        diagnosed = self.call("learn.diagnose", topic="动态规划", mastery=0.2)
        planned = self.call("learn.plan", diagnosis_id=diagnosed["data"]["diagnosis_id"])
        self.assertEqual(len(planned["data"]["stages"]), 5)
        self.assertEqual(planned["data"]["source"], "default")
        flat = self.call("learn.plan", topic="并列", prerequisites=["递归", "记忆化"])
        self.assertEqual(len(flat["data"]["stages"]), 1)
        self.assertEqual(len(flat["data"]["stages"][0]["nodes"]), 2)
        staged = self.call("learn.plan", topic="链路", prerequisites=[
            {"id": "rec", "title": "递归", "depends_on": []},
            {"id": "memo", "title": "记忆化", "depends_on": ["rec"]},
        ])
        self.assertEqual(len(staged["data"]["stages"]), 2)
        with self.assertRaises(PspError) as caught:
            self.call("learn.plan", topic="环", prerequisites=[
                {"id": "a", "title": "A", "depends_on": ["b"]},
                {"id": "b", "title": "B", "depends_on": ["a"]},
            ])
        self.assertEqual(caught.exception.code, "PSP-E009")
        self.assertIn("循环", caught.exception.message)

    def test_teach_practice_and_graph(self) -> None:
        plan = self.call("learn.plan", topic="二分查找", prerequisites=[])
        plan_id = plan["data"]["plan_id"]
        recorded = self.call(
            "learn.teach-step", plan_id=plan_id, action="record",
            proposition="有序才能每次丢掉一半",
        )
        self.assertEqual(recorded["data"]["current"]["proposition"], "有序才能每次丢掉一半")
        for _ in range(5):
            self.call("learn.teach-step", plan_id=plan_id, action="advance")
        done = self.call("learn.teach-step", plan_id=plan_id, action="current")
        self.assertEqual(done["data"]["status"], "completed")
        practiced = self.call(
            "learn.practice", topic="二分查找", kind="recall", score=0.9, response="有序折半",
        )
        self.assertIsNone(practiced["data"]["mastery_before"])
        self.assertEqual(practiced["data"]["mastery_after"], 0.9)
        self.assertFalse(practiced["data"]["heuristic"])
        hinted = self.call(
            "learn.practice", topic="二分查找", response="有序才能每次丢掉一半",
            proposition="有序才能每次丢掉一半",
        )
        self.assertTrue(hinted["data"]["heuristic"])
        self.assertGreater(hinted["data"]["score"], 0.5)
        empty = self.call("learn.graph.query", topic="不存在的主题")
        self.assertEqual(empty["data"]["total"], 0)
        graph = self.call("learn.graph.query", topic="二分查找", format="markdown")
        self.assertIn("有序才能每次丢掉一半", graph["data"]["markdown"])
        self.assertTrue(any(edge["relation"] == "supports" for edge in graph["data"]["edges"]))

    def test_notes_import_inference_and_paths(self) -> None:
        note = self.workspace / "笔记 一.md"
        note.write_text("# 二分查找\n\n- 有序数组是前提因此可以每次折半\n", encoding="utf-8")
        imported = self.call("learn.notes.import", topic="二分查找", path=str(note))
        self.assertGreaterEqual(imported["data"]["nodes"], 2)
        graph = self.call("learn.graph.query", topic="二分查找")
        self.assertTrue(any(edge["relation"] == "derived" for edge in graph["data"]["edges"]))
        english = self.call(
            "learn.notes.import", topic="binary search",
            text="- sorted input therefore binary split works.\n",
        )
        self.assertGreaterEqual(english["data"]["edges"], 1)
        with self.assertRaises(PspError) as missing:
            self.call("learn.diagnose", mastery=0.5)
        self.assertEqual(missing.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as bad_type:
            self.call("learn.diagnose", topic="x", mastery=True)
        self.assertEqual(bad_type.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as traversal:
            self.call("learn.notes.import", topic="x", path="../secret.md")
        self.assertEqual(traversal.exception.code, "PSP-E005")
        broken = self.workspace / "broken.bin"
        broken.write_bytes(b"\xff\xfe not text")
        with self.assertRaises(PspError) as invalid:
            self.call("learn.notes.import", topic="x", path=str(broken))
        self.assertEqual(invalid.exception.code, "PSP-E010")

    def test_note_limit_cancel_and_deadline(self) -> None:
        bullets = "\n".join(f"- 知识点{index}" for index in range(501))
        with self.assertRaises(PspError) as limited:
            self.call("learn.notes.import", topic="太多", text=bullets)
        self.assertEqual(limited.exception.code, "PSP-E011")
        cancelled = {"root": Path(self.tmp.name), "cancelled": lambda: True}
        with self.assertRaises(PspError) as stopped:
            self.mod.handle("learn.graph.query", {"workspace": str(self.workspace)}, cancelled)
        self.assertEqual(stopped.exception.code, "PSP-E008")
        expired = {"root": Path(self.tmp.name), "cancelled": lambda: False, "deadline": 0}
        with self.assertRaises(PspError) as timeout:
            self.mod.handle("learn.graph.query", {"workspace": str(self.workspace)}, expired)
        self.assertEqual(timeout.exception.code, "PSP-E007")
        with self.assertRaises(PspError) as unknown:
            self.call("learn.missing", topic="x")
        self.assertEqual(unknown.exception.code, "PSP-E015")

    def test_return_shape_and_permissions_file(self) -> None:
        response = self.call("learn.diagnose", topic="形状", mastery=1)
        self.assertEqual(set(response) & {"data", "engine", "engine_version", "warnings"},
                         {"data", "engine", "engine_version", "warnings"})
        manifest = __import__("json").loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertFalse(manifest["permissions"]["network"])
        self.assertEqual(manifest["provenance"][0]["mode"], "reference-only")


if __name__ == "__main__":
    unittest.main()
