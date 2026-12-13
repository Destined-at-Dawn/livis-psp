# -*- coding: utf-8 -*-
"""research-engine 的验收用例。不抓取 URL。"""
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
    spec = importlib.util.spec_from_file_location("research_caps", PLUGIN / "capabilities.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ResearchEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "研究 目录"
        self.workspace.mkdir()
        self.mod = load()
        self.ctx = {"root": Path(self.tmp.name), "cancelled": lambda: False}
        self._evidence_limit = self.mod.ledger.MAX_EVIDENCE
        self._state_limit = self.mod.ledger.MAX_STATE_BYTES

    def tearDown(self) -> None:
        self.mod.ledger.MAX_EVIDENCE = self._evidence_limit
        self.mod.ledger.MAX_STATE_BYTES = self._state_limit
        self.tmp.cleanup()

    def call(self, capability: str, **params):
        params.setdefault("workspace", str(self.workspace))
        return self.mod.handle(capability, params, self.ctx)

    def _brief(self, **extra):
        payload = {
            "research_question": "远程办公是否提升产出？",
            "scope": {
                "summary": "只看有对照的团队研究",
                "in_scope": ["样本外地区"],
                "out_of_scope": ["个人博客"],
            },
            "sub_questions": ["产出是否提升", "成本是否下降"],
            "title": "远程办公",
        }
        payload.update(extra)
        return self.call("research.create-brief", **payload)

    def test_brief_evidence_contradiction_and_report(self) -> None:
        created = self._brief()
        brief_id = created["data"]["brief_id"]
        self.assertEqual(created["data"]["sub_questions"][0]["id"], "SQ-1")
        self.assertEqual(created["data"]["evidence_count"], 0)
        folder = self.workspace / brief_id
        stored = json.loads((folder / "brief.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["research_question"], "远程办公是否提升产出？")
        self.assertIn("org.linius.research-engine", (folder / "ledger.md").read_text(encoding="utf-8"))

        first = self.call(
            "research.add-evidence",
            brief_id=brief_id,
            claim="远程办公提升产出",
            source="https://example.com/a",
            confidence="high",
            tags=["remote", "output"],
            sub_questions=["SQ-1"],
            stance="supports",
            polarity="affirm",
            subject="output",
            value=12,
            unit="percent",
            quote="对照实验里产出更高",
        )
        self.assertEqual(first["data"]["id"], "E-1")
        self.assertFalse(first["data"]["duplicate"])
        second = self.call(
            "research.add-evidence",
            brief_id=brief_id,
            claim="远程办公没有提升产出",
            source="https://example.com/b",
            confidence="high",
            tags=["remote"],
            sub_questions=["SQ-1"],
            stance="contradicts",
            polarity="deny",
            subject="output",
            value=1,
            unit="percent",
        )
        self.assertEqual(second["data"]["id"], "E-2")
        duplicate = self.call(
            "research.add-evidence",
            brief_id=brief_id,
            claim="  远程办公提升产出  ",
            source="https://example.com/a",
            confidence="medium",
        )
        self.assertTrue(duplicate["data"]["duplicate"])
        self.assertEqual(duplicate["data"]["evidence_count"], 2)

        found = self.call("research.detect-contradictions", brief_id=brief_id)
        self.assertGreaterEqual(len(found["data"]["contradictions"]), 1)
        clash = found["data"]["contradictions"][0]
        self.assertEqual(clash["evidence_ids"], ["E-1", "E-2"])
        self.assertIn("polarity", clash["reasons"])
        self.assertIn("numeric", clash["reasons"])
        self.assertEqual(clash["severity"], "high")
        kinds = {item["kind"] for item in found["data"]["gaps"]}
        self.assertIn("uncovered", kinds)
        self.assertIn("scope_unaddressed", kinds)
        coverage = {item["sub_question_id"]: item for item in found["data"]["coverage"]}
        self.assertEqual(coverage["SQ-1"]["sources"], 2)
        self.assertEqual(coverage["SQ-2"]["evidence"], 0)

        exported = self.call("research.export-report", brief_id=brief_id)
        self.assertEqual(exported["data"]["summary"]["kind"], "linius.knowledge.research-report")
        self.assertIn("[E-1](https://example.com/a)", exported["data"]["markdown"])
        self.assertIn("成本是否下降", exported["data"]["markdown"])
        self.assertIn("矛盾", exported["data"]["markdown"])
        self.assertTrue((folder / "report.md").is_file())
        self.assertTrue((folder / "report.json").is_file())
        again = self.call("research.export-report", brief_id=brief_id)
        self.assertIn("E-2", again["data"]["markdown"])

    def test_empty_brief_and_explicit_conflict(self) -> None:
        created = self.call(
            "research.create-brief",
            research_question="只有问题",
            scope="一个还没有证据的范围",
        )
        self.assertTrue(any("子问题" in item for item in created["warnings"]))
        brief_id = created["data"]["brief_id"]
        detected = self.call("research.detect-contradictions", brief_id=brief_id)
        self.assertEqual(detected["data"]["contradictions"], [])
        left = self.call(
            "research.add-evidence",
            brief_id=brief_id,
            claim="甲说法",
            source="notes/a.md",
            confidence="low",
            polarity="neutral",
        )
        right = self.call(
            "research.add-evidence",
            brief_id=brief_id,
            claim="完全不同的句子",
            source="notes/b.md",
            confidence="low",
            polarity="neutral",
            conflicts_with=[left["data"]["id"]],
        )
        found = self.call("research.detect-contradictions", brief_id=brief_id)
        self.assertEqual(found["data"]["contradictions"][0]["reasons"], ["explicit"])
        self.assertEqual(right["data"]["source_kind"], "path")
        self.assertIn("unassigned", {item["kind"] for item in found["data"]["gaps"]})

    def test_error_paths_limits_and_cancel(self) -> None:
        with self.assertRaises(PspError) as missing:
            self.call("research.create-brief", scope="有范围")
        self.assertEqual(missing.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as empty_scope:
            self.call("research.create-brief", research_question="问题", scope="  ")
        self.assertEqual(empty_scope.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as dup_sq:
            self.call(
                "research.create-brief",
                research_question="问题",
                scope="范围",
                sub_questions=["同一个", "同一个"],
            )
        self.assertEqual(dup_sq.exception.code, "PSP-E009")
        created = self._brief()
        brief_id = created["data"]["brief_id"]
        with self.assertRaises(PspError) as bad_confidence:
            self.call(
                "research.add-evidence",
                brief_id=brief_id,
                claim="主张",
                source="https://example.com/c",
                confidence="sure",
            )
        self.assertEqual(bad_confidence.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as script:
            self.call(
                "research.add-evidence",
                brief_id=brief_id,
                claim="主张",
                source="javascript:alert(1)",
                confidence="low",
            )
        self.assertEqual(script.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as userinfo:
            self.call(
                "research.add-evidence",
                brief_id=brief_id,
                claim="主张",
                source="https://user:pass@example.com/a",
                confidence="low",
            )
        self.assertEqual(userinfo.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as traversal:
            self.call(
                "research.add-evidence",
                brief_id=brief_id,
                claim="主张",
                source="../secret.md",
                confidence="low",
            )
        self.assertEqual(traversal.exception.code, "PSP-E005")
        with self.assertRaises(PspError) as unknown_sq:
            self.call(
                "research.add-evidence",
                brief_id=brief_id,
                claim="主张",
                source="https://example.com/d",
                confidence="low",
                sub_questions=["SQ-9"],
            )
        self.assertEqual(unknown_sq.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as missing_brief:
            self.call("research.detect-contradictions", brief_id="rb_0123456789ab")
        self.assertEqual(missing_brief.exception.code, "PSP-E010")
        with self.assertRaises(PspError) as bad_overlap:
            self.call("research.detect-contradictions", brief_id=brief_id, overlap=2)
        self.assertEqual(bad_overlap.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as creds:
            self.call("research.create-brief", research_question="问题", scope="范围", token="secret")
        self.assertEqual(creds.exception.code, "PSP-E009")
        report = self.workspace / brief_id / "report.md"
        report.write_text("foreign", encoding="utf-8")
        with self.assertRaises(PspError) as owned:
            self.call("research.export-report", brief_id=brief_id)
        self.assertEqual(owned.exception.code, "PSP-E009")
        self.assertEqual(report.read_text(encoding="utf-8"), "foreign")

        self.mod.ledger.MAX_EVIDENCE = 1
        self.call(
            "research.add-evidence",
            brief_id=brief_id,
            claim="第一条",
            source="https://example.com/e",
            confidence="unverified",
        )
        with self.assertRaises(PspError) as limited:
            self.call(
                "research.add-evidence",
                brief_id=brief_id,
                claim="第二条",
                source="https://example.com/f",
                confidence="unverified",
            )
        self.assertEqual(limited.exception.code, "PSP-E011")
        self.mod.ledger.MAX_EVIDENCE = 400
        self.mod.ledger.MAX_STATE_BYTES = 20
        with self.assertRaises(PspError) as heavy:
            self.call("research.detect-contradictions", brief_id=brief_id)
        self.assertEqual(heavy.exception.code, "PSP-E011")

        with self.assertRaises(PspError) as stopped:
            self.mod.handle(
                "research.detect-contradictions",
                {"workspace": str(self.workspace), "brief_id": brief_id},
                {"root": Path(self.tmp.name), "cancelled": lambda: True},
            )
        self.assertEqual(stopped.exception.code, "PSP-E008")
        with self.assertRaises(PspError) as timeout:
            self.mod.handle(
                "research.detect-contradictions",
                {"workspace": str(self.workspace), "brief_id": brief_id},
                {"root": Path(self.tmp.name), "cancelled": lambda: False, "deadline": 0},
            )
        self.assertEqual(timeout.exception.code, "PSP-E007")
        with self.assertRaises(PspError) as unknown:
            self.call("research.missing")
        self.assertEqual(unknown.exception.code, "PSP-E015")
        with self.assertRaises(PspError) as bad_params:
            self.mod.handle("research.create-brief", [], self.ctx)
        self.assertEqual(bad_params.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as bad_ctx:
            self.mod.handle("research.create-brief", {"research_question": "问题", "scope": "范围"}, [])
        self.assertEqual(bad_ctx.exception.code, "PSP-E009")
        blob = self.workspace / "not-a-dir"
        blob.write_text("x", encoding="utf-8")
        with self.assertRaises(PspError) as workspace_file:
            self.call("research.create-brief", research_question="问题", scope="范围", workspace=str(blob))
        self.assertEqual(workspace_file.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as root:
            self.call("research.create-brief", research_question="问题", scope="范围", workspace="/")
        self.assertEqual(root.exception.code, "PSP-E005")
        with self.assertRaises(PspError) as parent:
            self.call(
                "research.create-brief",
                research_question="问题",
                scope="范围",
                workspace=str(self.workspace / "missing" / "child"),
            )
        self.assertEqual(parent.exception.code, "PSP-E009")

    def test_manifest_contract(self) -> None:
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["source"]["license"], "MIT")
        self.assertEqual(manifest["author"]["name"], "Linius PSP Contributors")
        self.assertEqual(manifest["platform"], ["windows", "macos", "linux"])
        self.assertFalse(manifest["permissions"]["network"])
        names = [item["name"] for item in manifest["capabilities"]]
        self.assertEqual(names, [
            "research.create-brief",
            "research.add-evidence",
            "research.detect-contradictions",
            "research.export-report",
        ])
        response = self._brief()
        self.assertEqual(
            set(response) & {"data", "engine", "engine_version", "warnings"},
            {"data", "engine", "engine_version", "warnings"},
        )


if __name__ == "__main__":
    unittest.main()
