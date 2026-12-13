# -*- coding: utf-8 -*-
"""blueprint-orchestrator 的验收用例。"""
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
    spec = importlib.util.spec_from_file_location("blueprint_caps", PLUGIN / "capabilities.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BlueprintTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "蓝图 目录"
        self.workspace.mkdir()
        self.mod = load()
        self.ctx = {"root": Path(self.tmp.name), "cancelled": lambda: False}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def call(self, capability: str, **params):
        params.setdefault("workspace", str(self.workspace))
        return self.mod.handle(capability, params, self.ctx)

    def test_think_through_review_gate_and_export(self) -> None:
        created = self.call("blueprint.create", goal="把方案想清楚", mode="think-through", title="思考")
        self.assertEqual(created["data"]["status"], "draft")
        self.assertTrue(all(node["kind"] != "execute" for node in created["data"]["nodes"]))
        project = self.workspace / created["data"]["blueprint_id"]
        self.assertTrue((project / "blueprint.json").is_file())
        self.assertTrue((project / "edict.md").is_file())
        inspected = self.call(
            "blueprint.review", blueprint_id=created["data"]["blueprint_id"], decision="inspect",
        )
        self.assertEqual(inspected["data"]["status"], "draft")
        with self.assertRaises(PspError) as blocked:
            self.call(
                "blueprint.node.update", blueprint_id=created["data"]["blueprint_id"],
                node_id="archive", status="running",
            )
        self.assertIn("门下省", blocked.exception.message)
        passed = self.call(
            "blueprint.review", blueprint_id=created["data"]["blueprint_id"],
            decision="pass", comment="规划完整",
        )
        self.assertEqual(passed["data"]["status"], "approved")
        updated = self.call(
            "blueprint.node.update", blueprint_id=created["data"]["blueprint_id"],
            node_id="archive", status="done", output_path="artifacts/结论.md", note="只归档",
        )
        self.assertEqual(updated["data"]["status"], "archived")
        self.assertTrue(any("尚未落盘" in item for item in updated["warnings"]))
        exported = self.call(
            "blueprint.export", blueprint_id=created["data"]["blueprint_id"], format="all", write=True,
        )
        self.assertIn("flowchart TD", exported["data"]["mermaid"])
        self.assertIn("回奏", exported["data"]["report"])
        self.assertTrue((project / "export" / "topology.mmd").is_file())

    def test_veto_and_delegate_dependencies(self) -> None:
        created = self.call("blueprint.create", goal="派给小组", mode="delegate")
        blueprint_id = created["data"]["blueprint_id"]
        with self.assertRaises(PspError) as bare:
            self.call("blueprint.review", blueprint_id=blueprint_id, decision="veto")
        self.assertIn("理由", bare.exception.message)
        vetoed = self.call(
            "blueprint.review", blueprint_id=blueprint_id, decision="veto", comment="范围不清",
        )
        self.assertEqual(vetoed["data"]["status"], "rejected")
        plan = next(node for node in vetoed["data"]["nodes"] if node["id"] == "zhongshu-plan")
        self.assertEqual(plan["status"], "pending")
        again = self.call("blueprint.create", goal="重新派发", mode="delegate")
        other = again["data"]["blueprint_id"]
        self.call("blueprint.review", blueprint_id=other, decision="pass", comment="可派发")
        with self.assertRaises(PspError):
            self.call("blueprint.node.update", blueprint_id=other, node_id="exec-track", status="running")
        self.call("blueprint.node.update", blueprint_id=other, node_id="shangshu-dispatch", status="done", role="总负责")
        self.call("blueprint.node.update", blueprint_id=other, node_id="lead-track", status="done")
        running = self.call("blueprint.node.update", blueprint_id=other, node_id="exec-track", status="running")
        self.assertEqual(running["data"]["node"]["status"], "running")

    def test_invalid_graph_role_and_paths(self) -> None:
        with self.assertRaises(PspError) as cycle:
            self.call("blueprint.create", goal="环", mode="execute", nodes=[
                {"id": "plan", "title": "规划", "kind": "plan", "province": "zhongshu", "role": "总负责"},
                {"id": "review", "title": "审议", "kind": "review", "province": "menxia", "role": "总负责", "depends_on": ["do"]},
                {"id": "do", "title": "做", "kind": "execute", "province": "shangshu", "role": "执行", "depends_on": ["review"]},
            ])
        self.assertIn("循环", cycle.exception.message)
        created = self.call("blueprint.create", goal="角色", mode="execute")
        self.call("blueprint.review", blueprint_id=created["data"]["blueprint_id"], decision="pass", comment="过")
        with self.assertRaises(PspError) as role:
            self.call(
                "blueprint.node.update", blueprint_id=created["data"]["blueprint_id"],
                node_id="shangshu-exec", role="实习生",
            )
        self.assertEqual(role.exception.code, "PSP-E009")
        with self.assertRaises(PspError) as path:
            self.call(
                "blueprint.node.update", blueprint_id=created["data"]["blueprint_id"],
                node_id="shangshu-exec", output_path="../secret.txt",
            )
        self.assertEqual(path.exception.code, "PSP-E005")
        with self.assertRaises(PspError) as review_node:
            self.call(
                "blueprint.node.update", blueprint_id=created["data"]["blueprint_id"],
                node_id="menxia-review", status="done",
            )
        self.assertIn("blueprint.review", review_node.exception.message)
        cancelled = {"root": Path(self.tmp.name), "cancelled": lambda: True}
        with self.assertRaises(PspError) as stopped:
            self.mod.handle("blueprint.export", {"blueprint_id": "bp_0123456789ab"}, cancelled)
        self.assertEqual(stopped.exception.code, "PSP-E008")
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["provenance"][0]["mode"], "reference-only")
        self.assertFalse(manifest["permissions"]["network"])


if __name__ == "__main__":
    unittest.main()
